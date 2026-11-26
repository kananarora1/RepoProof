import ast
import gzip
import hashlib
import importlib.util
import json
from pathlib import Path

HERE = Path(__file__).parent


def load_builder(monkeypatch):
    monkeypatch.syspath_prepend(str(HERE))
    spec = importlib.util.spec_from_file_location(
        "prompt_tuning", HERE / "build_prompt_tuning_notebook.py"
    )
    builder = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(builder)
    return builder


def test_prompt_only_comparison_preserves_every_other_file_and_freezes_instructions(
    monkeypatch,
):
    builder = load_builder(monkeypatch)
    files = builder.bundle()
    hashes = json.loads(files["source_manifest.json"])
    assert all(
        hashlib.sha256(files[name].encode()).hexdigest() == digest
        for name, digest in hashes.items()
    )
    names = {
        name.removeprefix("control/") for name in files if name.startswith("control/")
    }
    assert names == {
        name.removeprefix("candidate/")
        for name in files
        if name.startswith("candidate/")
    }
    for name in names - {"app/services/requirements/prompt.py"}:
        assert files["control/" + name] == files["candidate/" + name]
    assert (
        files["control/tests/test_real_ollama.py"]
        == (builder.base.PROJECT / "backend/tests/test_real_ollama.py").read_text()
    )
    for variant in ("control", "candidate"):
        source = files[variant + "/app/services/requirements/prompt.py"]
        # The entire production module remains byte-for-byte before overrides.
        assert source.startswith(
            (
                builder.base.PROJECT / "backend/app/services/requirements/prompt.py"
            ).read_text()
        )
    assert not any(
        part.startswith(".env") or part == ".git"
        for name in files
        for part in Path(name).parts
    )
    prompts = json.loads(files["frozen_prompts.json"])
    for variant, rows in prompts.items():
        for key, value in rows.items():
            assert value["sha256"] == hashlib.sha256(value["text"].encode()).hexdigest()
            assert value["words"] == len(value["text"].split())
            if variant == "control":
                assert value["text"] == builder.control_instructions()[key]


def test_both_profiles_run_full_regressions_and_all_seen_public_cases(monkeypatch):
    builder = load_builder(monkeypatch)
    notebook = builder.notebook()
    for cell in notebook["cells"]:
        if cell["cell_type"] == "code":
            ast.parse("".join(cell["source"]))
    run = "".join(notebook["cells"][2]["source"])
    tree = ast.parse(run)
    plan = next(
        ast.literal_eval(node.value)
        for node in tree.body
        if isinstance(node, ast.Assign)
        and any(isinstance(t, ast.Name) and t.id == "experiments" for t in node.targets)
    )
    assert len(plan) == 4
    for variant in ("control", "candidate"):
        rows = [row for row in plan if row[0] == variant]
        assert {row[-1] for row in rows} == {"development", "heldout"}
        assert [row[3] for row in rows] == [False, True]
        assert all(
            row[1] == "qwen2.5-coder:7b" and row[4]["BENCHMARK_CASES"] == ""
            for row in rows
        )
    assert builder.ARCHIVE_NAME in run
    assert "NOT an unseen holdout" in "".join(notebook["cells"][0]["source"])


def test_fresh_baseline_uses_exact_accepted_application_and_grounded_frozen_checks(
    monkeypatch,
):
    builder = load_builder(monkeypatch)
    files = builder.fresh_bundle()
    accepted = json.loads(
        gzip.decompress((HERE / "frozen_v2_sources.json.gz").read_bytes())
    )
    for name in builder.base.SOURCES:
        assert files["control/" + name] == accepted[name]
    corpus = json.loads(files["control/benchmark/public_jds.json"])
    assert len(corpus["cases"]) == len({c["company_id"] for c in corpus["cases"]}) == 10
    for case in corpus["cases"]:
        assert hashlib.sha256(case["text"].encode()).hexdigest() == case["sha256"]
        assert (
            case["annotation_status"]
            == "agent_authored_critical_checks_not_human_reviewed_gold"
        )
        for label in case["labels"]:
            line = case["text"].splitlines()[label["line"] - 1]
            assert line.strip()
            assert all(
                x in line for x in label.get("facts", []) + label.get("terms", [])
            )
    notebook = builder.notebook(fresh=True)
    for cell in notebook["cells"]:
        if cell["cell_type"] == "code":
            ast.parse("".join(cell["source"]))
    run = "".join(notebook["cells"][2]["source"])
    plan = next(
        ast.literal_eval(n.value)
        for n in ast.parse(run).body
        if isinstance(n, ast.Assign)
        and any(isinstance(t, ast.Name) and t.id == "experiments" for t in n.targets)
    )
    assert len(plan) == 1 and plan[0][3] is True
    assert plan[0][-1] == "development"
    assert "repoproof_7b_fresh10_results.zip" in run
