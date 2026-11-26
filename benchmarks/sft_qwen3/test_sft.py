import ast
import hashlib
import importlib.util
import json
import subprocess
import sys
import types
import zipfile
from pathlib import Path

import pytest

HERE = Path(__file__).parent


def module(name):
    spec = importlib.util.spec_from_file_location(name, HERE / (name + ".py"))
    loaded = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(loaded)
    return loaded


def example(index=0):
    text = f"Company overview {index}.\nCreate reporting widgets in Svelte.\nA diploma is preferred."
    return {
        "id": str(index),
        "group_id": "company:" + str(index // 2),
        "source_url": "https://example.test/source",
        "license": "test fixture",
        "reviewed": True,
        "reviewer": "fixture-reviewer",
        "job_description": text,
        "text_sha256": hashlib.sha256(text.encode()).hexdigest(),
        "target": {
            "requirements": [
                {
                    "s": [2],
                    "c": "technical",
                    "p": "unspecified",
                    "v": "potentially_verifiable",
                    "k": ["Svelte"],
                },
                {
                    "s": [3],
                    "c": "education",
                    "p": "preferred",
                    "v": "not_reliably_verifiable",
                    "k": [],
                },
            ],
            "ignored": [{"s": 1, "r": "context"}],
        },
    }


@pytest.mark.parametrize(
    "problem",
    [
        "unreviewed",
        "invented",
        "missing_line",
        "wrong_degree",
        "reserved",
        "not_object",
    ],
)
def test_bad_training_labels_are_rejected(problem):
    data = module("data")
    row, reserved = example(), []
    if problem == "unreviewed":
        row["reviewed"] = False
    if problem == "invented":
        row["target"]["requirements"][0]["k"] = ["an invented skill"]
    if problem == "missing_line":
        row["target"]["ignored"] = []
    if problem == "wrong_degree":
        row["target"]["requirements"][1]["v"] = "potentially_verifiable"
    if problem == "reserved":
        reserved = [row["job_description"]]
    if problem == "not_object":
        row = []
    with pytest.raises((ValueError, TypeError)):
        data.validate_row(row, reserved)


def test_split_keeps_company_groups_together_and_rejects_duplicates(tmp_path):
    data = module("data")
    rows = [example(index) for index in range(10)]
    path = tmp_path / "reviewed.jsonl"
    path.write_text("".join(json.dumps(row) + "\n" for row in rows))
    train, validation = data.load_split(path, [])
    assert len(train) + len(validation) == 10
    assert not {row["group_id"] for row in train} & {
        row["group_id"] for row in validation
    }
    assert data.load_split(path, []) == (train, validation)
    path.write_text(path.read_text() + json.dumps(rows[0]) + "\n")
    with pytest.raises(ValueError, match="Duplicate"):
        data.load_split(path, [])


def test_ambiguous_duplicate_json_keys_are_not_training_gold(tmp_path):
    path = tmp_path / "bad.jsonl"
    path.write_text('{"reviewed":true,"reviewed":false}')
    with pytest.raises(ValueError, match="Duplicate"):
        module("data").load_split(path, [])


def test_only_completion_tokens_contribute_to_loss_and_oversize_is_not_truncated():
    class Tokenizer:
        eos_token_id = 9

        def apply_chat_template(self, messages, **options):
            assert (
                options["enable_thinking"] is False
                and options["add_generation_prompt"] is True
            )
            assert "output_schema" in json.loads(messages[1]["content"])
            return [1, 2, 3]

        def encode(self, text, **options):
            assert options["add_special_tokens"] is False
            return [4, 5]

    data = module("data")
    encoded = data.encode_example(example(), Tokenizer(), 6)
    assert encoded["labels"] == [-100, -100, -100, 4, 5, 9]
    assert encoded["attention_mask"] == [1] * 6
    with pytest.raises(ValueError, match="never truncate"):
        data.encode_example(example(), Tokenizer(), 5)


def test_notebook_bundle_is_bounded_and_keeps_every_original_assertion():
    builder = module("build_notebook")
    files = builder.bundle()
    hashes = json.loads(files["source_manifest.json"])
    assert all(
        hashlib.sha256(files[name].encode()).hexdigest() == value
        for name, value in hashes.items()
    )
    reserved = json.loads(files["reserved_texts.json"])
    assert len(reserved) == 44
    for name in ("fresh_full_jds_10.json", "empty_review_validation5.json", "context_review_validation5.json"):
        corpus = json.loads((builder.HERE.parent / "kaggle_qwen3/corpus" / name).read_text())
        assert all(case["text"] in reserved for case in corpus["cases"])
    assert (
        files["tests/test_real_ollama.py"]
        == (builder.PROJECT / "backend/tests/test_real_ollama.py").read_text()
    )
    assert not any(".env" in name or "linkedin_unlabeled" in name for name in files)
    for cell in builder.notebook()["cells"]:
        if cell["cell_type"] == "code":
            ast.parse("".join(cell["source"]))


def test_failed_data_check_archives_errors_without_installing_torch(
    tmp_path, monkeypatch
):
    builder = module("build_notebook")
    source = "".join(builder.notebook()["cells"][-1]["source"])
    root = tmp_path / "source"
    root.mkdir()
    data = tmp_path / "reviewed.jsonl"
    data.write_text("{}")
    venv = tmp_path / "venv"
    (venv / "bin").mkdir(parents=True)
    (venv / "bin/python").touch()
    source = source.replace(
        "Path('/kaggle/temp/repoproof-sft-venv')", f"Path({str(venv)!r})"
    )
    calls = []

    def run(command, **kwargs):
        calls.append(command)
        if "check_data" in command:
            raise subprocess.CalledProcessError(1, command)

    monkeypatch.setattr(subprocess, "run", run)
    exec(  # noqa: S102 -- Our generated code, with subprocess mocked.
        compile(source, "sft_notebook", "exec"),
        {
            "ROOT": root,
            "Path": Path,
            "MODE": "train",
            "REVIEWED_DATA": str(data),
            "MAX_LENGTH": 2048,
        },
    )
    assert len(calls) == 2 and not any("torch==2.8.0" in call for call in calls)
    with zipfile.ZipFile(tmp_path / "repoproof_sft_results.zip") as archive:
        status = json.loads(archive.read("artifacts/run_status.json"))
        assert status["complete"] is False and "CalledProcessError" in status["error"]


def test_browser_annotation_export_requires_explicit_labels_and_keeps_original_text(tmp_path):
    builder = module("build_annotation_notebook")
    notebook = builder.notebook()
    for cell in notebook["cells"]:
        if cell["cell_type"] == "code":
            ast.parse("".join(cell["source"]))
    source = "".join(notebook["cells"][-1]["source"])
    output = tmp_path / "reviewed.jsonl"
    source = source.replace("Path('/kaggle/working/reviewed.jsonl')", f"Path({str(output)!r})")
    original = example()
    original.update(reviewed=False, reviewer="", target=None)
    namespace = {"tasks": [original], "ANNOTATIONS": {}, "GROUP_OVERRIDES": {}, "Path": Path, "json": json}
    with pytest.raises(AssertionError, match="No labels yet"):
        exec(compile(source, "annotation_export", "exec"), namespace)  # noqa: S102 -- Generated export only.
    assert not output.exists()
    namespace["ANNOTATIONS"] = {original["id"]: {"reviewer": "test reviewer", "target": example()["target"]}}
    exec(compile(source, "annotation_export", "exec"), namespace)  # noqa: S102 -- Generated export only.
    exported = json.loads(output.read_text())
    assert exported["job_description"] == original["job_description"] and exported["reviewed"] is True
    module("data").validate_row(exported, [])


def test_evaluation_records_bad_json_as_failures_and_continues_all_24_cases(tmp_path, monkeypatch):
    files = module("build_notebook").bundle()
    root = tmp_path / "bundle"
    for name, text in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    monkeypatch.syspath_prepend(str(root))
    fake_torch = types.ModuleType("torch")
    fake_torch.manual_seed = lambda seed: None
    monkeypatch.setitem(sys.modules, "torch", fake_torch)
    evaluator = module("evaluate")
    from app.services.requirements.provider import GenerationResult

    def malformed(self, system, user, schema, *, deadline=None):
        self.content = "not JSON"
        self.generations.append({"content": self.content})
        return GenerationResult(self.content)

    monkeypatch.setattr(evaluator.HFProvider, "generate", malformed)
    result = evaluator.run_suite(None, None, root, tmp_path / "evaluation")
    assert len(result["cases"]) == 24 and result["regression_passed"] == 0
    assert len(list((tmp_path / "evaluation").glob("*.generations.json"))) == 24
