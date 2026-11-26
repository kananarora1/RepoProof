"""Bundle only extraction code and public test fixtures into a private Kaggle benchmark."""

import base64
import gzip
import hashlib
import json
import os
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[2]
MODEL = os.environ.get("BENCHMARK_MODEL", "qwen3:8b")
RUN_NAME = "repoproof_qwen25_baseline" if MODEL == "qwen2.5-coder:7b" else "repoproof_qwen3"
DESTINATION = Path(__file__).with_name(RUN_NAME + ".ipynb")
SOURCES = [
    "app/__init__.py",
    "app/core/__init__.py",
    "app/core/config.py",
    "app/core/source_text.py",
    "app/schemas/__init__.py",
    "app/schemas/requirements.py",
    "app/services/__init__.py",
    "app/services/requirements/__init__.py",
    "app/services/requirements/provider.py",
    "app/services/requirements/prompt.py",
    "app/services/requirements/recovery.py",
    "app/services/requirements/validation.py",
    "app/services/requirements/service.py",
    "tests/test_real_ollama.py",
    "tests/fixtures/job_descriptions.json",
    "tests/fixtures/long_platform_jd.txt",
]


def bundle():
    files = {name: (PROJECT / "backend" / name).read_text() for name in SOURCES}
    for name in ("setup_runtime.py", "run_benchmark.py", "evaluate_public.py"):
        files["benchmark/" + name] = Path(__file__).with_name(name).read_text()
    files["benchmark/public_jds.json"] = (
        Path(__file__).with_name("corpus").joinpath("public_jds.json").read_text()
    )
    manifest = {
        name: hashlib.sha256(content.encode()).hexdigest() for name, content in files.items()
    }
    files["source_manifest.json"] = json.dumps(manifest, indent=2)
    payload = gzip.compress(json.dumps(files).encode(), mtime=0)
    return (
        files,
        base64.b64encode(payload).decode(),
        hashlib.sha256(payload).hexdigest(),
    )


def cell(kind, source):
    result = {
        "cell_type": kind,
        "metadata": {},
        "source": source.splitlines(keepends=True),
    }
    if kind == "code":
        result.update(execution_count=None, outputs=[])
    return result


def notebook():
    _, encoded, digest = bundle()
    restore = f"""import base64, gzip, hashlib, json
from pathlib import Path
ROOT = Path("/kaggle/working/{RUN_NAME}")
ROOT.mkdir(parents=True, exist_ok=True)
payload = base64.b64decode({encoded!r})
assert hashlib.sha256(payload).hexdigest() == {digest!r}, "Bundle checksum mismatch"
files = json.loads(gzip.decompress(payload))
for name, content in files.items():
    relative = Path(name)
    if relative.is_absolute() or ".." in relative.parts:
        raise RuntimeError("Unsafe bundle path")
    target = ROOT / relative
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content)
print("Restored", len(files), "allowlisted files. No credentials or database files included.")
"""
    launch = '''import os, subprocess, sys, venv
VENV = Path("/kaggle/temp/repoproof-benchmark-venv")
if not (VENV / "bin/python").exists():
    # Kaggle's Debian Python omits ensurepip; host pip can install into this venv.
    venv.create(VENV, with_pip=False)
python = str(VENV / "bin/python")
environment = {key: value for key, value in os.environ.items()
               if key not in {"PYTHONPATH", "PYTHONHOME"}}
environment["PYTHONUNBUFFERED"] = "1"
subprocess.run([sys.executable, "-m", "pip", "--python", python, "install",
               "--disable-pip-version-check", "-q",
               "httpx==0.28.1", "pydantic==2.14.4", "pydantic-settings==2.16.3",
               "pytest==9.2.0", "zstandard==0.25.0"], check=True, timeout=300,
               env=environment)
results = ROOT / "results"
results.mkdir(exist_ok=True)
job_source = """import os,signal,subprocess,sys,traceback
from pathlib import Path
root=Path(__file__).resolve().parent
try:
    subprocess.run([sys.executable,str(root/'benchmark/setup_runtime.py')],check=True,timeout=2400)
    subprocess.run([sys.executable,str(root/'benchmark/run_benchmark.py')],check=True,timeout=10800)
except Exception:
    traceback.print_exc()
    (root/'results/job_error.txt').write_text(traceback.format_exc())
finally:
    pid_file=Path('/kaggle/temp/repoproof-ollama/server.pid')
    if pid_file.exists():
        try: os.kill(int(pid_file.read_text()),signal.SIGTERM)
        except ProcessLookupError: pass
    (root/'results/job_finished.txt').write_text('finished')
"""
(ROOT / "execute_benchmark.py").write_text(job_source)
if (results / "job.pid").exists() and not (results / "job_finished.txt").exists():
    raise RuntimeError("An earlier benchmark may still be running. Inspect its log first.")
for marker in ("job_finished.txt", "job_error.txt"):
    (results / marker).unlink(missing_ok=True)
with (results / "job.log").open("w") as log:
    job = subprocess.Popen([python, str(ROOT / "execute_benchmark.py")], cwd=ROOT,
                           env=environment, stdout=log, stderr=subprocess.STDOUT)
(results / "job.pid").write_text(str(job.pid))
print("Benchmark started. PID:", job.pid)
print("Run the next cell to see progress. Downloads are excluded from inference timing.")
'''
    launch = launch.replace(
        'environment["PYTHONUNBUFFERED"] = "1"',
        'environment["PYTHONUNBUFFERED"] = "1"\n' + f'environment["BENCHMARK_MODEL"] = {MODEL!r}',
    )
    progress = """import json
results = ROOT / "results"
log = results / "job.log"
if log.exists():
    print("\\n".join(log.read_text(errors="replace").splitlines()[-12:]))
summary_file = results / "summary.json"
if summary_file.exists():
    summary = json.loads(summary_file.read_text())
    print("\\nRESULT:", {key: summary[key] for key in
          ("passed", "total", "median_seconds", "max_seconds", "preload_seconds")})
    print("Cases:", summary["cases"])
elif (results / "job_error.txt").exists():
    print((results / "job_error.txt").read_text())
else:
    print("Still running; rerun this progress cell later.")
"""
    return {
        "nbformat": 4,
        "nbformat_minor": 5,
        "metadata": {
            "kernelspec": {
                "display_name": "Python 3",
                "language": "python",
                "name": "python3",
            }
        },
        "cells": [
            cell(
                "markdown",
                f"""# RepoProof extraction benchmark: {MODEL}

GPU T4 x2 is allocated; inference uses GPU 0. Existing 16 assertions are unchanged.
Pinned Ollama 0.40.14 and Q4_K_M model digest; temperature 0; seed 0.
Qwen3 uses think=false; the coder baseline has no thinking mode.
Downloads and model preload are outside extraction timing. One run per test case.
Only extraction modules and public fixtures are bundled; no credentials, database,
Git history, or user repositories. No public endpoint. Results: ROOT/results.
""",
            ),
            cell("code", restore),
            cell("code", launch),
            cell("code", progress),
        ],
    }


if __name__ == "__main__":
    DESTINATION.write_text(json.dumps(notebook(), indent=2))
    print(DESTINATION)
