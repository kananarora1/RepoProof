import ast
import importlib.util
import json
import subprocess
import zipfile
from pathlib import Path

import pytest

HERE = Path(__file__).parent


@pytest.mark.parametrize("failure", [None, "dependency", "benchmark"])
def test_saved_batch_retains_truthful_status_and_available_evidence(
    tmp_path, monkeypatch, failure
):
    monkeypatch.syspath_prepend(str(HERE))
    spec = importlib.util.spec_from_file_location(
        "saved_baseline", HERE / "build_saved_baseline_notebook.py"
    )
    builder = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(builder)
    notebook = builder.notebook()
    for cell in notebook["cells"]:
        if cell["cell_type"] == "code":
            ast.parse("".join(cell["source"]))
    root = tmp_path / "experiment"
    root.mkdir()
    (root / "source_manifest.json").write_text('{"fixture":"preserved"}')
    environment = tmp_path / "venv"
    (environment / "bin").mkdir(parents=True)
    (environment / "bin/python").touch()
    calls = []

    def run(command, **kwargs):
        calls.append(command)
        is_dependency = "pip" in command
        is_benchmark = command[-1].endswith("run_benchmark.py")
        if (failure == "dependency" and is_dependency) or (
            failure == "benchmark" and is_benchmark
        ):
            raise RuntimeError("simulated failure")
        if is_benchmark:
            destination = Path(kwargs["env"]["BENCHMARK_RESULTS_DIR"])
            summary = {
                "passed": 0,
                "total": 4,
                "public_checks_passed": 0,
                "public_checks_total": 100,
            }
            (destination / "summary.json").write_text(json.dumps(summary))
            (destination / "raw.generations.json").write_text("[]")

    monkeypatch.setattr(subprocess, "run", run)
    source = "".join(notebook["cells"][-1]["source"])
    source = source.replace(
        "Path('/kaggle/temp/repoproof-benchmark-venv')", f"Path({str(environment)!r})"
    )
    # Execute only our generated cell, with downloads mocked and a temporary filesystem.
    exec(compile(source, "saved_batch", "exec"), {"ROOT": root, "Path": Path})  # noqa: S102
    status = json.loads((root / "results/run_status.json").read_text())
    assert status["complete"] is (failure is None)
    assert bool(status["error"]) is (failure is not None)
    assert len(status["completed_experiments"]) == (8 if failure is None else 0)
    with zipfile.ZipFile(tmp_path / "repoproof_simple_v4_results.zip") as archive:
        assert json.loads(archive.read("results/run_status.json")) == status
        assert archive.read("source_manifest.json") == b'{"fixture":"preserved"}'
        if failure is None:
            assert (
                sum(
                    name.endswith("raw.generations.json") for name in archive.namelist()
                )
                == 8
            )
    # One install and eight setup/benchmark pairs, without model calls or downloads in tests.
    if failure is None:
        assert len(calls) == 17
