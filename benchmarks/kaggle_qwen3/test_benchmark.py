import ast
import base64
import gzip
import hashlib
import importlib.util
import json
from pathlib import Path

import httpx
import pytest

HERE = Path(__file__).parent


def module(name):
    spec = importlib.util.spec_from_file_location(name, HERE / f"{name}.py")
    loaded = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(loaded)
    return loaded


def test_transport_disables_thinking_without_changing_schema_sampling_or_deadline():
    benchmark = module("run_benchmark")
    captured = []

    def respond(request):
        captured.append(request)
        return httpx.Response(200, json={"ok": True})

    schema = {"type": "object", "properties": {"c": {"enum": ["technical"]}}}
    payload = {
        "model": "qwen3:8b",
        "format": schema,
        "options": {"temperature": 0, "seed": 0, "num_ctx": 16384},
        "stream": False,
    }
    transport = benchmark.BenchmarkTransport(httpx.MockTransport(respond))
    with httpx.Client(transport=transport, base_url="http://localhost:11434") as client:
        client.post("/api/chat", json=payload, timeout=7)
        client.get("/api/version")
    modified = json.loads(captured[0].content)
    assert modified == {**payload, "think": False}
    assert int(captured[0].headers["content-length"]) == len(captured[0].content)
    assert captured[0].extensions["timeout"]["read"] == 7
    assert captured[1].method == "GET"
    assert not captured[1].content


def test_thinking_profile_changes_only_explicit_sampling_and_preserves_budget_and_schema():
    benchmark = module("run_benchmark")
    captured = []

    def respond(request):
        captured.append(request)
        return httpx.Response(200, json={"ok": True})

    schema = {"type": "object", "properties": {"priority": {"enum": ["required"]}}}
    sampling = {"temperature": 0.6, "top_p": 0.95, "top_k": 20, "min_p": 0}
    transport = benchmark.BenchmarkTransport(
        httpx.MockTransport(respond), thinking=True, sampling=sampling
    )
    with httpx.Client(transport=transport, base_url="http://localhost:11434") as client:
        client.post(
            "/api/chat",
            json={
                "format": schema,
                "options": {"seed": 0, "num_predict": 8192, "num_ctx": 24576, "temperature": 0},
            },
            timeout=13,
        )
    payload = json.loads(captured[0].content)
    assert payload["think"] is True
    assert payload["format"] == schema
    assert payload["options"] == {"seed": 0, "num_predict": 8192, "num_ctx": 24576, **sampling}
    assert captured[0].extensions["timeout"]["read"] == 13


def test_bundle_is_allowlisted_and_preserves_original_assertions_and_source_hashes():
    builder = module("build_notebook")
    files, encoded, digest = builder.bundle()
    payload = base64.b64decode(encoded)
    assert hashlib.sha256(payload).hexdigest() == digest
    assert json.loads(gzip.decompress(payload)) == files
    assert set(files) == set(builder.SOURCES) | {
        "benchmark/setup_runtime.py",
        "benchmark/run_benchmark.py",
        "benchmark/evaluate_public.py",
        "benchmark/public_jds.json",
        "source_manifest.json",
    }
    assert not any(
        part.startswith(".env") or part == ".git" for name in files for part in Path(name).parts
    )
    original = builder.PROJECT / "backend/tests/test_real_ollama.py"
    assert files["tests/test_real_ollama.py"] == original.read_text()
    hashes = json.loads(files["source_manifest.json"])
    assert all(
        hashlib.sha256(files[name].encode()).hexdigest() == value for name, value in hashes.items()
    )


def test_notebook_and_bundled_python_compile_without_running_downloads():
    builder = module("build_notebook")
    notebook = builder.notebook()
    assert notebook["nbformat"] == 4
    for cell in notebook["cells"]:
        if cell["cell_type"] == "code":
            ast.parse("".join(cell["source"]))
    files, _, _ = builder.bundle()
    for name, content in files.items():
        if name.endswith(".py"):
            ast.parse(content, filename=name)


def test_parameter_enumeration_uses_existing_pytest_case_definitions():
    benchmark = module("run_benchmark")

    @pytest.mark.parametrize("scenario", ["one", "two"])
    def function(scenario):
        pass

    assert benchmark.parameters(function, "scenario") == ["one", "two"]


def test_frozen_public_corpus_has_source_grounded_labels_and_separate_holdout():
    corpus = json.loads((HERE / "corpus/public_jds.json").read_text())
    assert len(corpus["cases"]) == 8
    assert {row["split"] for row in corpus["cases"]} == {"development", "heldout"}
    for case in corpus["cases"]:
        assert hashlib.sha256(case["text"].encode()).hexdigest() == case["sha256"]
        lines = case["text"].splitlines()
        assert [label["line"] for label in case["labels"]] == list(range(1, len(lines) + 1))
        assert case["source_url"].startswith("https://")
        for label in case["labels"]:
            source = lines[label["line"] - 1]
            assert all(term in source for term in label.get("terms", []))
            assert all(fact in source for fact in label.get("facts", []))
            for term, alternatives in label.get("concept_groups", {}).items():
                assert term in label["terms"]
                assert alternatives and all(group for group in alternatives)
                assert all(part in source for group in alternatives for part in group)


@pytest.mark.parametrize(
    ("concepts", "passed"),
    [
        (["etl/elt data pipelines"], True),
        (["etl", "elt"], True),
        (["etl"], False),
        (["elt"], False),
        (["delta"], False),
    ],
)
def test_compound_concept_alternatives_require_both_components(concepts, passed):
    audit = module("evaluate_public")
    corpus = json.loads((HERE / "corpus/public_jds.json").read_text())
    case = next(case for case in corpus["cases"] if case["id"] == "pge_data")
    label = next(label for label in case["labels"] if label["line"] == 2)
    case = {**case, "labels": [{**label, "terms": ["ETL/ELT"]}]}
    row = {
        "text": case["text"].splitlines()[1],
        "technical_concepts": concepts,
        "category": label["categories"][0],
        "priority": label["priorities"][0],
        "sources": [{"line": 2, "start_char": 0, "end_char": 0, "quote": ""}],
    }
    report = audit.evaluate(
        case,
        {
            "requirements": [row],
            "status": "completed",
            "coverage": {"coverage_complete": True},
        },
    )
    assert (not report["failures"]) is passed
    assert report["total_checks"] == 7


def test_public_audit_detects_lost_negation_even_when_full_quote_is_present():
    audit = module("evaluate_public")
    text = "Must build services without cloud dependencies."
    case = {
        "id": "negation",
        "split": "development",
        "source_url": "https://example.test",
        "sha256": hashlib.sha256(text.encode()).hexdigest(),
        "text": text,
        "labels": [{"line": 1, "kind": "requirement", "facts": ["without cloud dependencies"]}],
    }
    row = {
        "text": "build services",
        "technical_concepts": [],
        "sources": [{"line": 1, "start_char": 0, "end_char": len(text), "quote": text}],
    }
    manifest = {
        "requirements": [row],
        "status": "completed",
        "coverage": {"coverage_complete": True},
    }
    report = audit.evaluate(case, manifest)
    assert [failure["rule"] for failure in report["failures"]] == ["retained_fact"]
    manifest["requirements"].append(dict(row))
    duplicate_report = audit.evaluate(case, manifest)
    assert duplicate_report["total_checks"] == report["total_checks"]
    assert duplicate_report["passed_checks"] == report["passed_checks"]
    manifest["requirements"].pop()
    row["text"] = text
    assert audit.evaluate(case, manifest)["failures"] == []


def test_accuracy_experiment_keeps_original_prompt_and_identical_assertions():
    experiment = module("build_accuracy_notebook")
    files = experiment.paired_files()
    prompt = "app/services/requirements/prompt.py"
    assert 'PROMPT_VERSION = "jd-requirements-v2"' in files["original/" + prompt]
    assert 'PROMPT_VERSION = "jd-requirements-v4"' in files["candidate/" + prompt]
    for name in [
        "tests/test_real_ollama.py",
        "benchmark/public_jds.json",
        "benchmark/evaluate_public.py",
        "benchmark/run_benchmark.py",
    ]:
        assert files["original/" + name] == files["candidate/" + name]
    for cell in experiment.notebook()["cells"]:
        if cell["cell_type"] == "code":
            ast.parse("".join(cell["source"]))


def test_thinking_screen_never_uses_heldout_data_and_final_baseline_is_not_reconfigured():
    experiment = module("build_accuracy_notebook")
    split, plan = experiment.experiment_plan("thinking_preflight")
    assert split == "development"
    assert plan[0][4]["BENCHMARK_THINK"] == "1"
    assert "independent_and" in plan[0][4]["BENCHMARK_CASES"]
    split, plan = experiment.experiment_plan("heldout", "qwen3:8b", True)
    assert split == "heldout"
    assert plan[0][0] == "original" and plan[0][4]["BENCHMARK_THINK"] == "0"
    assert plan[1][0] == "candidate" and plan[1][4]["BENCHMARK_THINK"] == "1"
    assert all(row[3] is True for row in plan)
    with pytest.raises(ValueError):
        experiment.experiment_plan("heldout", "qwen2.5-coder:7b", True)


def test_simple_prompt_baseline_covers_all_profiles_with_separate_reserved_inputs():
    experiment = module("build_accuracy_notebook")
    split, development = experiment.experiment_plan("simplified")
    assert split == "development"
    assert all(not row[3] and row[4]["BENCHMARK_CASES"] == "" for row in development)
    split, heldout = experiment.experiment_plan("simplified_heldout")
    assert split == "heldout"
    assert all(row[3] and row[4]["BENCHMARK_CASES"] == "" for row in heldout)
    assert [(row[1], row[4]["BENCHMARK_THINK"]) for row in heldout[1:]] == [
        (row[1], row[4]["BENCHMARK_THINK"]) for row in development
    ]
    assert heldout[0][0] == "original" and heldout[0][4]["BENCHMARK_THINK"] == "0"
