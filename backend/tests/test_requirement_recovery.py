import json

import pytest

from app.core.config import Settings
from app.schemas.requirements import CandidateExtraction
from app.services.requirements.prompt import parse_review_response
from app.services.requirements.provider import GenerationError, GenerationResult
from app.services.requirements.recovery import restore_whole_line_text, review_targets
from app.services.requirements.service import extract_requirements
from tests.test_requirement_validation import candidate


class SequenceProvider:
    def __init__(self, outputs):
        self.outputs = outputs
        self.calls = []

    def generate(self, system, user, schema, *, deadline=None):
        output = self.outputs[len(self.calls)]
        self.calls.append((json.loads(user), schema, deadline))
        if isinstance(output, Exception):
            raise output
        if isinstance(output, GenerationResult):
            return output
        return GenerationResult(json.dumps(output), {"model_digest": "a" * 64, "eval_count": 10})


@pytest.mark.parametrize(
    ("text", "fragment"),
    [
        ("Must build services without cloud dependencies.", "build services"),
        ("No more than 18 months of employment, excluding internships.", "18 months"),
        ("Déployer sans dépendances externes.", "Déployer"),
    ],
)
def test_lone_grounded_fragment_restores_constraints_without_a_second_model_call(text, fragment):
    first = {
        "requirements": [candidate(fragment, quote=text, priority="required")],
        "ignored": [],
    }
    provider = SequenceProvider([first])
    result = extract_requirements(text, Settings(_env_file=None), provider)
    assert result.requirements[0].text == text
    assert result.coverage.coverage_complete
    assert result.requirements[0].priority == "required"
    assert result.model_metadata["source_text_restored_lines"] == [1]
    assert result.warnings == []
    assert len(provider.calls) == 1


def test_genuine_independent_fragments_are_retained_without_an_extra_model_call():
    text = "Must implement REST APIs and write unit tests."
    original = CandidateExtraction.model_validate(
        {
            "requirements": [
                candidate("implement REST APIs", quote=text),
                candidate("write unit tests", quote=text),
            ],
            "ignored": [],
        }
    )
    normalized, restored = restore_whole_line_text(text, original)
    assert restored == []
    assert normalized == original
    preserved, targets = review_targets(text, normalized)
    assert targets == set()
    assert len(preserved.requirements) == 2


@pytest.mark.parametrize("merged", [False, True])
def test_repeated_or_merged_fragments_restore_text_and_keep_citations_and_labels(merged):
    text = "Must build services without cloud dependencies."
    item = candidate("build services", quote=text)
    items = [item, candidate("BUILD SERVICES", quote=text)]
    if merged:
        text += "\nMust build services without cloud dependencies."
        item["sources"].append({"line": 2, "quote": text.splitlines()[1]})
        items = [item]
    original = CandidateExtraction.model_validate({"requirements": items, "ignored": []})
    normalized, restored = restore_whole_line_text(text, original)
    assert restored == [1]
    assert all(row.text is None for row in normalized.requirements)
    assert normalized.requirements[0].sources == original.requirements[0].sources
    assert normalized.requirements[0].priority == original.requirements[0].priority
    preserved, targets = review_targets(text, normalized)
    assert targets == set()
    assert preserved.requirements == normalized.requirements


@pytest.mark.parametrize("corruption", ["text", "source"])
def test_source_restoration_never_launders_invented_text_or_invalid_references(corruption):
    item = candidate("Invented secret", quote="Must write reports.")
    if corruption == "source":
        item = candidate("write reports", quote="Not in the source")
    original = CandidateExtraction.model_validate({"requirements": [item], "ignored": []})
    normalized, restored = restore_whole_line_text("Must write reports.", original)
    assert restored == []
    assert normalized == original
    _, targets = review_targets("Must write reports.", normalized)
    assert targets == {1}


def test_source_restoration_does_not_replace_text_grounded_only_in_a_later_citation():
    text = "Maintain incident logs.\nMust deploy without external dependencies."
    item = candidate("deploy", quote=text.splitlines()[0])
    item["sources"].append({"line": 2, "quote": text.splitlines()[1]})
    original = CandidateExtraction.model_validate({"requirements": [item], "ignored": []})
    normalized, restored = restore_whole_line_text(text, original)
    assert restored == []
    assert normalized == original


def test_targeted_review_replaces_bad_references_and_extracts_omissions_with_one_deadline():
    text = "Required:\nPython\nWrite tests.\nPreferred:\nSQL\nTools you may work with\nDocker"
    first = {
        "requirements": [
            candidate("Python", line=2),
            {
                "s": [6],
                "c": "technical",
                "p": "unspecified",
                "v": "potentially_verifiable",
                "k": ["Docker"],
            },
        ],
        "ignored": [{"s": n, "r": "context"} for n in [1, 4, 6]],
    }
    second = {
        "requirements": [
            candidate("Write tests.", line=3, category="responsibility"),
            candidate("SQL", line=5, priority="preferred"),
            candidate("Docker", line=7),
        ],
        "ignored": [{"s": 6, "r": "context"}],
    }
    provider = SequenceProvider([first, second])
    result = extract_requirements(text, Settings(_env_file=None), provider)
    assert result.status == "completed_with_limitations"
    assert result.coverage.coverage_complete
    assert [item.text for item in result.requirements] == [
        "Python",
        "Write tests.",
        "SQL",
        "Docker",
    ]
    assert result.requirements[2].priority == "preferred"
    assert result.warnings == ["source_review_performed"]
    assert len(provider.calls) == 2
    review, schema, deadline = provider.calls[1]
    assert {line["line"] for line in review["source_lines"]} == {3, 5, 6, 7}
    assert {line["line"] for line in review["context_lines"]} == {1, 4}
    assert schema["required"] == [
        "3: Write tests.",
        "5: SQL",
        "6: Tools you may work with",
        "7: Docker",
    ]
    assert set(schema["properties"]["3: Write tests."]["properties"]) == {"c", "p", "v", "k"}
    assert deadline == provider.calls[0][2]
    assert result.model_metadata["generation_requests"] == 2
    assert result.model_metadata["eval_count"] == 20


def test_review_closure_preserves_all_sources_of_a_merged_requirement():
    text = "Python and Java\nSQL\nPython"
    item = candidate("Python", line=1)
    item["sources"].append({"line": 3, "quote": "Python"})
    original = CandidateExtraction.model_validate(
        {"requirements": [item, candidate("SQL", line=2)], "ignored": []}
    )
    preserved, targets = review_targets(text, original)
    assert targets == {1, 3}
    assert [item.text for item in preserved.requirements] == ["SQL"]


@pytest.mark.parametrize("failure", ["outside_target", "invented_quote", "timeout"])
def test_failed_review_never_returns_partially_trusted_output(failure):
    first = {"requirements": [candidate("Python", line=1)], "ignored": []}
    if failure == "timeout":
        second = GenerationError("llm_timeout", "Source review exceeded its time budget.")
    else:
        item = candidate("SQL", line=2)
        if failure == "outside_target":
            item = candidate("Python", line=1)
        else:
            item["sources"][0]["quote"] = "PRIVATE"
        second = {"requirements": [item], "ignored": []}
    provider = SequenceProvider([first, second])
    result = extract_requirements("Python\nSQL", Settings(_env_file=None), provider)
    assert result.status == "failed"
    assert result.requirements == []
    assert result.error["code"] == ("llm_timeout" if failure == "timeout" else "invalid_extraction")
    assert "PRIVATE" not in result.model_dump_json()
    assert len(provider.calls) == 2


def test_review_does_not_loop_when_model_still_omits_source():
    provider = SequenceProvider(
        [
            {"requirements": [candidate("Python", line=1)], "ignored": []},
            {"requirements": [], "ignored": []},
        ]
    )
    result = extract_requirements("Python\nSQL", Settings(_env_file=None), provider)
    assert result.status == "completed_with_limitations"
    assert not result.coverage.coverage_complete
    assert result.coverage.unassigned[0].quote == "SQL"
    assert len(provider.calls) == 2


def test_model_change_between_passes_invalidates_entire_extraction():
    provider = SequenceProvider(
        [
            GenerationResult(
                json.dumps({"requirements": [candidate("Python", line=1)], "ignored": []}),
                {"model_digest": "a" * 64},
            ),
            GenerationResult(
                json.dumps({"requirements": [candidate("SQL", line=2)], "ignored": []}),
                {"model_digest": "b" * 64},
            ),
        ]
    )
    result = extract_requirements("Python\nSQL", Settings(_env_file=None), provider)
    assert result.status == "failed"
    assert result.error["code"] == "llm_model_changed"
    assert result.requirements == []
    assert result.model_metadata["generation_requests"] == 2


def test_review_discards_ungrounded_keywords_without_accepting_invented_facts():
    provider = SequenceProvider(
        [
            {"requirements": [], "ignored": []},
            {"requirements": [candidate("Python", terms=["Python", "Rust"])], "ignored": []},
        ]
    )
    result = extract_requirements("Python", Settings(_env_file=None), provider)
    assert result.status == "completed_with_limitations"
    assert result.requirements[0].text == "Python"
    assert result.requirements[0].technical_concepts == ["python"]
    assert "unsupported_review_terms_removed" in result.warnings
    assert result.model_metadata["review_terms_removed"] == 1
    assert "Rust" not in result.model_dump_json()


def test_fixed_review_decisions_ground_whole_sources_without_generated_references():
    text = "Required:\r\nWrite tests."
    content = {
        "1: Required:": {"c": "context", "p": "unspecified", "v": "uncertain", "k": []},
        "2: Write tests.": {
            "c": "responsibility",
            "p": "required",
            "v": "potentially_verifiable",
            "k": ["tests"],
        },
    }
    result = parse_review_response(json.dumps(content), text, {1, 2})
    assert len(result.requirements) == 1
    assert result.requirements[0].sources[0].line == 2
    assert result.requirements[0].text is None
    assert result.ignored[0].reason == "context"


@pytest.mark.parametrize(
    "content",
    [
        {},
        {"1: Python": []},
        {"1: Python": {"c": []}},
        {
            "2: Python": {
                "c": "technical",
                "p": "unspecified",
                "v": "potentially_verifiable",
                "k": [],
            }
        },
        {
            "1: Python": {
                "c": "technical",
                "p": "unspecified",
                "v": "potentially_verifiable",
                "k": [],
                "s": [2],
            }
        },
        {"1: Python": {"c": "context", "p": True, "v": "uncertain", "k": []}},
    ],
)
def test_fixed_review_rejects_gaps_invalid_types_and_injected_fields(content):
    with pytest.raises(ValueError):
        parse_review_response(json.dumps(content), "Python", {1})
