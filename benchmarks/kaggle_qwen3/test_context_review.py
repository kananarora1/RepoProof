import ast
import gzip
import hashlib
import importlib.util
import json
from pathlib import Path

import pytest

HERE = Path(__file__).parent


def builder(monkeypatch):
    monkeypatch.syspath_prepend(str(HERE))
    spec = importlib.util.spec_from_file_location(
        "context_review", HERE / "build_context_review_notebook.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_only_review_prompt_and_isolated_recovery_differ_from_accepted_v2(monkeypatch):
    module = builder(monkeypatch)
    files = module.bundle()
    accepted = json.loads(gzip.decompress((HERE / "frozen_v2_sources.json.gz").read_bytes()))
    for name in module.previous.base.SOURCES:
        assert files["control/" + name] == accepted[name]
        if name not in (module.PROMPT, module.previous.RECOVERY):
            assert files["candidate/" + name] == accepted[name]
    assert (
        files["candidate/" + module.previous.RECOVERY]
        == module.previous.bundle()["candidate/" + module.previous.RECOVERY]
    )
    trees = [ast.parse(files[v + "/" + module.PROMPT]) for v in ("control", "candidate")]
    changed = {"PROMPT_VERSION", "REVIEW_INSTRUCTION"}
    for tree in trees:
        tree.body = [
            n
            for n in tree.body
            if not (
                isinstance(n, ast.Assign)
                and any(isinstance(t, ast.Name) and t.id in changed for t in n.targets)
            )
        ]
    assert ast.dump(trees[0]) == ast.dump(trees[1])
    frozen = json.loads((HERE / "context_review_v2.json").read_text())
    assert len(frozen["review_prefix"].split()) < 80
    hashes = json.loads(files["source_manifest.json"])
    assert all(
        hashlib.sha256(files[n].encode()).hexdigest() == digest for n, digest in hashes.items()
    )
    # Candidate remains outside the backend; running it cannot silently adopt the experiment.
    backend = (module.previous.base.PROJECT / "backend" / module.previous.RECOVERY).read_text()
    assert "if not requirements:" not in backend


def test_validation_sources_and_annotations_are_fixed_and_disjoint(monkeypatch):
    module = builder(monkeypatch)
    files = module.bundle()
    cases = json.loads(files["control/benchmark/public_jds.json"])["cases"]
    assert len(cases) == len({c["id"] for c in cases}) == 28
    seen = json.loads(module.previous.bundle()["control/benchmark/public_jds.json"])["cases"]
    actual = {c["id"]: c for c in cases}
    for c in seen:
        assert actual[c["id"]] == {**c, "split": "development"}
    validation = [c for c in cases if c["split"] == "heldout"]
    assert len(validation) == len({c["company_id"] for c in validation}) == 5
    assert not {c["company_id"] for c in validation} & {c.get("company_id") for c in seen}
    assert not {c["sha256"] for c in validation} & {c["sha256"] for c in seen}
    for c in validation:
        assert hashlib.sha256(c["text"].encode()).hexdigest() == c["sha256"]
        for label in c["labels"]:
            line = c["text"].splitlines()[label["line"] - 1]
            assert line.strip()
            assert all(fact in line for fact in label.get("facts", []) + label.get("terms", []))


@pytest.mark.parametrize("fail", [False, True])
def test_saved_run_preserves_archives_and_compact_metrics(tmp_path, monkeypatch, fail):
    import test_empty_review as contracts

    module = builder(monkeypatch)
    monkeypatch.setattr(contracts, "builder", lambda _: module)
    contracts.test_saved_batch_exports_compact_scores_or_truthful_failure_without_downloads(
        tmp_path, monkeypatch, fail
    )
