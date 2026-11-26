import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.api.jd_input import decode_jd_body
from app.core.config import Settings
from app.core.errors import IngestionError
from app.core.http import MAX_REQUEST_BYTES
from app.core.source_text import source_lines
from app.main import create_app
from app.schemas.requirements import CandidateExtraction
from app.services.requirements.prompt import build_prompt
from app.services.requirements.validation import validate_extraction
from tests.test_requirement_validation import candidate

PLAIN_JD = (
    'Required:\r\n\tUse C++ / C# and ".NET" at C:\\tools\\new\\test.\u2028'
    "• Collaborate clearly — café 日本語 العربية 😀.\r"
    "Preferred:\nSQL & HTML entities such as &amp; stay literal."
)


def raw_json(text: str) -> bytes:
    """Introduce only raw layout characters, preserving other JSON escapes."""
    value = "".join(
        char if char in "\r\n\t" else json.dumps(char, ensure_ascii=False)[1:-1] for char in text
    )
    return ('{"job_description":"' + value + '"}').encode()


@pytest.mark.parametrize("format", ["json", "raw_json", "plain"])
def test_common_input_formats_preserve_all_original_characters(format):
    if format == "json":
        body = json.dumps({"job_description": PLAIN_JD}, ensure_ascii=False).encode()
        content_type = "application/json"
    elif format == "raw_json":
        body, content_type = raw_json(PLAIN_JD), "application/json"
    else:
        body, content_type = PLAIN_JD.encode(), "text/plain"
    result = decode_jd_body(body, content_type)
    assert result.job_description == PLAIN_JD
    assert (
        decode_jd_body(result.model_dump_json().encode(), "application/json").job_description
        == PLAIN_JD
    )


@pytest.mark.parametrize(
    "content_type",
    [
        None,
        "application/json",
        'APPLICATION/JSON; charset="UTF-8"',
        "application/vnd.repoproof+json",
        "application/json; charset=utf8",
    ],
)
def test_json_content_types_and_utf8_bom(content_type):
    result = decode_jd_body(b'\xef\xbb\xbf{"job_description":"Python"}', content_type)
    assert result.job_description == "Python"


def test_plain_text_bom_and_json_looking_text_are_not_reinterpreted():
    text = '{"a quote": "literal JD text"}'
    result = decode_jd_body(b"\xef\xbb\xbf" + text.encode(), "text/plain; charset=utf-8")
    assert result.job_description == text


def test_escaping_is_decoded_exactly_once():
    text = r"Use C:\new\test with regex \n, \t and \u2028, not rewritten paths."
    encoded = json.dumps({"job_description": text}).encode()
    assert decode_jd_body(encoded, "application/json").job_description == text
    assert decode_jd_body(text.encode(), "text/plain").job_description == text


@pytest.mark.parametrize(
    "separator",
    [
        "\n",
        "\r\n",
        "\r",
        "\v",
        "\f",
        "\x1c",
        "\x1d",
        "\x1e",
        "\x85",
        "\u2028",
        "\u2029",
    ],
)
def test_line_separators_keep_original_offsets_and_enforce_line_budget(separator):
    text = f"{separator}  C++ 日本語{separator}C# 😀{separator}"
    lines = source_lines(text)
    assert [line.number for line in lines] == [2, 3]
    assert [line.text for line in lines] == ["  C++ 日本語", "C# 😀"]
    for line in lines:
        assert text[line.start_char : line.start_char + len(line.text)] == line.text
    result = validate_extraction(
        text,
        CandidateExtraction(
            requirements=[
                candidate_model("C++ 日本語", line=2, quote="  C++ 日本語", terms=["C++"]),
                candidate_model("C# 😀", line=3, terms=["C#"]),
            ],
            ignored=[],
        ),
    )
    assert result.coverage.coverage_complete
    for requirement in result.requirements:
        for source in requirement.sources:
            assert text[source.start_char : source.end_char] == source.quote
    with pytest.raises(IngestionError) as exc:
        decode_jd_body(separator.join(["Python"] * 129).encode(), "text/plain")
    assert exc.value.code == "invalid_job_description"


def candidate_model(text, **kwargs):
    # Validate nested DTOs rather than bypassing the strict model boundary.
    from app.schemas.requirements import CandidateRequirement

    return CandidateRequirement.model_validate(candidate(text, **kwargs))


def test_mixed_layout_characters_have_consistent_prompt_lines():
    text = "\r\nA\rB\u2028\u2029C\fD\x85E\n"
    _, user, _ = build_prompt(text)
    assert json.loads(user)["source_lines"] == [
        {"line": 2, "text": "A"},
        {"line": 3, "text": "B"},
        {"line": 5, "text": "C"},
        {"line": 6, "text": "D"},
        {"line": 7, "text": "E"},
    ]


@pytest.mark.parametrize("text", ["\x00", "\x08", "\x1b", "\x7f", "\x86", "\u200b\u200d\ufeff"])
def test_unsupported_controls_and_invisible_only_input_fail_clearly(text):
    with pytest.raises(IngestionError) as exc:
        decode_jd_body(text.encode(), "text/plain")
    assert exc.value.code == "invalid_job_description"


def test_meaningful_unicode_formatting_and_nonbreaking_spaces_are_preserved():
    text = "Café\u00a0日本語\u200dالعربية 👩‍💻 — “quotes” & <tags> **Markdown**"
    assert decode_jd_body(text.encode(), "text/plain").job_description == text


@pytest.mark.parametrize(
    "body,content_type,code,status",
    [
        (b"\xff\xfe", "text/plain", "invalid_encoding", 422),
        (b"Python", "text/plain; charset=latin-1", "unsupported_encoding", 415),
        (b"Python", "text/plain; charset=not-a-codec", "unsupported_encoding", 415),
        (b"Python", "application/octet-stream", "unsupported_media_type", 415),
        (b"<p>Python</p>", "text/html", "unsupported_media_type", 415),
        (
            b'{"job_description":"first","job_description":"second"}',
            "application/json",
            "invalid_json",
            422,
        ),
        (
            b'{"job_description":"PRIVATE "unescaped" text"}',
            "application/json",
            "invalid_json",
            422,
        ),
        (b'{"job_description":"PRIVATE\\q"}', "application/json", "invalid_json", 422),
        (b'{"job_description":"PRIVATE",}', "application/json", "invalid_json", 422),
        (b'{"job_description":NaN}', "application/json", "invalid_json", 422),
        (b'{"job_description":Infinity}', "application/json", "invalid_json", 422),
        (b"[" * 1500 + b"]" * 1500, "application/json", "invalid_json", 422),
        (b'{"job_description":123}', "application/json", "invalid_job_description", 422),
        (b'{"job_description":null}', "application/json", "invalid_job_description", 422),
        (
            b'{"job_description":"PRIVATE","model":"other"}',
            "application/json",
            "invalid_job_description",
            422,
        ),
        (b'"PRIVATE"', "application/json", "invalid_json", 422),
        (b"[]", "application/json", "invalid_json", 422),
        (b"", "text/plain", "invalid_job_description", 422),
        (b" " * 20, "text/plain", "invalid_job_description", 422),
        (b"x" * 8001, "text/plain", "invalid_job_description", 422),
        ("😀".encode() * 6001, "text/plain", "invalid_job_description", 422),
        (b"x" * (MAX_REQUEST_BYTES + 1), "text/plain", "request_too_large", 413),
    ],
)
def test_bad_inputs_are_controlled_and_do_not_echo_input(body, content_type, code, status):
    with pytest.raises(IngestionError) as exc:
        decode_jd_body(body, content_type)
    assert exc.value.code == code
    assert exc.value.http_status == status
    assert "PRIVATE" not in exc.value.message


def test_original_pasted_jd_regression():
    text = (Path(__file__).parent / "fixtures/backend_intern_jd.txt").read_text()
    malformed = b'{"job_description":"' + text.encode() + b'"}'
    assert decode_jd_body(malformed, "application/json").job_description == text
    assert decode_jd_body(text.encode(), "text/plain").job_description == text


def test_http_validation_precedes_database_and_model_and_remains_scoped(caplog):
    app = create_app(Settings(_env_file=None, database_url="sqlite://"))

    def unexpected_database_call():
        pytest.fail("Invalid input must not reach storage")

    app.state.session_factory = unexpected_database_call
    with TestClient(app) as client:
        response = client.post(
            "/api/v1/requirement-extractions",
            content=b'{"job_description":"PRIVATE "x""}',
            headers={"Content-Type": "application/json"},
        )
        assert response.status_code == 422
        assert response.json()["error"]["code"] == "invalid_json"
        assert "X-Request-ID" in response.headers
        assert "PRIVATE" not in response.text
        assert "PRIVATE" not in caplog.text
        oversized = client.post(
            "/api/v1/requirement-extractions",
            content=b"x" * (MAX_REQUEST_BYTES + 1),
            headers={"Content-Type": "text/plain"},
        )
        assert oversized.status_code == 413
        other = client.post(
            "/api/v1/repository-snapshots",
            content=b'{"repository_url":"https://github.com/o/\nr"}',
            headers={"Content-Type": "application/json"},
        )
        assert other.status_code == 422
        schema = client.get("/openapi.json").json()
        formats = schema["paths"]["/api/v1/requirement-extractions"]["post"]["requestBody"][
            "content"
        ]
        assert list(formats) == ["text/plain", "application/json"]
        assert "job_description" in formats["application/json"]["schema"]["properties"]
