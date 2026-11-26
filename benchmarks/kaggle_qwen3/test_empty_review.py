import ast
import gzip
import hashlib
import importlib.util
import json
import subprocess
import zipfile
from pathlib import Path

import pytest

HERE = Path(__file__).parent


def builder(monkeypatch):
    monkeypatch.syspath_prepend(str(HERE))
    spec = importlib.util.spec_from_file_location(
        "empty_review", HERE / "build_empty_review_notebook.py"
    )
    loaded = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(loaded)
    return loaded


def test_only_review_policy_changes_while_prompts_and_original_assertions_remain(
    monkeypatch,
):
    module = builder(monkeypatch)
    files = module.bundle()
    accepted = json.loads(
        gzip.decompress((HERE / "frozen_v2_sources.json.gz").read_bytes())
    )
    for name in module.base.SOURCES:
        assert files["control/" + name] == accepted[name]
        if name != module.RECOVERY:
            assert files["candidate/" + name] == accepted[name]
    original = ast.parse(accepted[module.RECOVERY])
    patched = ast.parse(files["candidate/" + module.RECOVERY])
    function = next(
        n
        for n in patched.body
        if isinstance(n, ast.FunctionDef) and n.name == "review_targets"
    )
    addition = next(
        n
        for n in function.body
        if isinstance(n, ast.If) and ast.unparse(n.test) == "not requirements"
    )
    function.body.remove(addition)
    assert ast.dump(patched) == ast.dump(original)
    frozen = json.loads((HERE / "empty_review_v1.freeze.json").read_text())
    assert all(
        hashlib.sha256(files[name].encode()).hexdigest() == digest
        for name, digest in frozen["source_hashes"].items()
    )
    hashes = json.loads(files["source_manifest.json"])
    assert all(
        hashlib.sha256(files[name].encode()).hexdigest() == digest
        for name, digest in hashes.items()
    )
    assert not any(
        part.startswith(".env") or part == ".git"
        for name in files
        for part in Path(name).parts
    )


def test_seen_labels_are_unchanged_and_new_validation_sources_are_disjoint(monkeypatch):
    module = builder(monkeypatch)
    files = module.bundle()
    corpus = json.loads(files["control/benchmark/public_jds.json"])["cases"]
    assert (
        files["control/benchmark/public_jds.json"]
        == files["candidate/benchmark/public_jds.json"]
    )
    seen = json.loads((HERE / "corpus/public_jds.json").read_text())["cases"]
    prior_full = json.loads((HERE / "corpus/fresh_full_jds_10.json").read_text())[
        "cases"
    ]
    seen += prior_full
    assert len(corpus) == 23
    by_id = {case["id"]: case for case in corpus}
    for case in seen:
        assert {k: v for k, v in by_id[case["id"]].items() if k != "split"} == {
            k: v for k, v in case.items() if k != "split"
        }
    validation = [case for case in corpus if case["split"] == "heldout"]
    assert len(validation) == len({case["company_id"] for case in validation}) == 5
    assert not {case["company_id"] for case in validation} & {
        case["company_id"] for case in prior_full
    }
    assert not {case["sha256"] for case in validation} & {
        case["sha256"] for case in seen
    }
    for case in corpus:
        assert hashlib.sha256(case["text"].encode()).hexdigest() == case["sha256"]
        for label in case["labels"]:
            line = case["text"].splitlines()[label["line"] - 1]
            assert all(
                s in line for s in label.get("facts", []) + label.get("terms", [])
            )


@pytest.mark.parametrize("fail", [False, True])
def test_saved_batch_exports_compact_scores_or_truthful_failure_without_downloads(
    tmp_path, monkeypatch, fail
):
    module = builder(monkeypatch)
    notebook = module.notebook()
    for cell in notebook["cells"]:
        if cell["cell_type"] == "code":
            ast.parse("".join(cell["source"]))
    root = tmp_path / "experiment"
    root.mkdir()
    (root / "source_manifest.json").write_text('{"fixture":"preserved"}')
    environment = tmp_path / "venv"
    (environment / "bin").mkdir(parents=True)
    (environment / "bin/python").touch()

    def run(command, **kwargs):
        if command[-1].endswith("run_benchmark.py"):
            if fail:
                raise RuntimeError("simulated benchmark interruption")
            destination = Path(kwargs["env"]["BENCHMARK_RESULTS_DIR"])
            summary = {
                "passed": 1,
                "total": 2,
                "public_checks_passed": 2,
                "public_checks_total": 3,
                "median_seconds": 1.0,
                "cases": [
                    {"case": "backend", "passed": True},
                    {"case": "public_example", "passed": False, "requirements": 1},
                ],
                "public_audits": [
                    {
                        "case": "example",
                        "passed_checks": 2,
                        "total_checks": 3,
                        "failures": [{"rule": "priority", "line": 1}],
                    }
                ],
            }
            (destination / "summary.json").write_text(json.dumps(summary))

    monkeypatch.setattr(subprocess, "run", run)
    source = "".join(notebook["cells"][2]["source"]).replace(
        "Path('/kaggle/temp/repoproof-benchmark-venv')", f"Path({str(environment)!r})"
    )
    exec(compile(source, "saved_empty_review", "exec"), {"ROOT": root, "Path": Path})  # noqa: S102
    status = json.loads((root / "results/run_status.json").read_text())
    assert status["complete"] is (not fail)
    assert bool(status["error"]) is fail
    with zipfile.ZipFile(tmp_path / module.ARCHIVE_NAME) as archive:
        assert json.loads(archive.read("results/run_status.json")) == status
        if not fail:
            scores = json.loads(archive.read("results/comparison.json"))
            assert set(scores) == {
                f"{variant}_{split}"
                for variant in ("control", "candidate")
                for split in ("development", "heldout")
            }
            assert all(r["failure_rules"] == {"priority": 1} for r in scores.values())
