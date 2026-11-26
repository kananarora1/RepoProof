"""Build a blocking Kaggle batch run with a durable ZIP, including partial failures."""

import json
from pathlib import Path

import build_accuracy_notebook as accuracy

HERE = Path(__file__).parent
ROOT_NAME = "repoproof_simple_v4_saved_20261125"


def notebook():
    base = accuracy.builder()
    restore = "".join(accuracy.notebook()["cells"][1]["source"])
    restore = restore.replace(accuracy.ROOT_NAME, ROOT_NAME)
    _, development = accuracy.experiment_plan("simplified")
    _, heldout = accuracy.experiment_plan("simplified_heldout")
    plain = {"BENCHMARK_THINK": "0", "BENCHMARK_CASES": ""}
    # The historical v2 control already has a 16/16 T4 regression run. Refresh its
    # public development and reserved outputs alongside the three frozen candidates.
    control = [("original", "qwen2.5-coder:7b", "v2_7b_development", True, plain)]
    plan = [(*row, "development") for row in control + development]
    plan += [(*row, "heldout") for row in heldout]
    run = """import json, os, signal, subprocess, sys, time, traceback, venv, zipfile

VENV = Path('/kaggle/temp/repoproof-benchmark-venv')
results = ROOT/'results'
results.mkdir(exist_ok=True)
status = {'complete': False, 'completed_experiments': [], 'error': None}
started = time.monotonic()
batch_deadline = started + 7200
experiments = __PLAN__
archive = ROOT.parent/'repoproof_simple_v4_results.zip'

def remaining(limit):
    seconds = batch_deadline - time.monotonic()
    if seconds <= 0:
        raise TimeoutError('The two-hour batch budget was exhausted')
    return min(limit, seconds)

try:
    if not (VENV/'bin/python').exists():
        venv.create(VENV, with_pip=False)
    python = str(VENV/'bin/python')
    environment = {key:value for key,value in os.environ.items()
                   if key not in {'PYTHONPATH','PYTHONHOME'}}
    environment['PYTHONUNBUFFERED'] = '1'
    subprocess.run([sys.executable,'-m','pip','--python',python,'install','-q',
                    'httpx==0.28.1','pydantic==2.14.4','pydantic-settings==2.16.3',
                    'pytest==9.2.0','zstandard==0.25.0'],env=environment,
                   check=True,timeout=remaining(300))
    for variant,model,label,only_public,profile,split in experiments:
        source = ROOT/variant
        destination = results/label
        destination.mkdir(exist_ok=True)
        if (destination/'summary.json').exists():
            raise RuntimeError('This experiment already has results; use a fresh saved run')
        configuration = {**environment,'BENCHMARK_MODEL':model,
                         'BENCHMARK_PUBLIC_SPLIT':split,
                         'BENCHMARK_ONLY_PUBLIC':'1' if only_public else '0',
                         'BENCHMARK_RESULTS_DIR':str(destination),**profile}
        print('Starting', label, flush=True)
        with (destination/'execution.log').open('w') as log:
            for script,limit in [('setup_runtime.py',2400),('run_benchmark.py',10800)]:
                subprocess.run([python,str(source/'benchmark'/script)],cwd=source,
                               env=configuration,stdout=log,stderr=subprocess.STDOUT,
                               check=True,timeout=remaining(limit))
        summary = json.loads((destination/'summary.json').read_text())
        print(label,{key:summary[key] for key in
                     ('passed','total','public_checks_passed','public_checks_total')},flush=True)
        status['completed_experiments'].append(label)
        (results/'run_status.json').write_text(json.dumps(status,indent=2))
    status['complete'] = True
except Exception:
    status['error'] = traceback.format_exc()
    print('INCOMPLETE: inspect run_status.json and execution.log in the archive.',flush=True)
finally:
    pid_file = Path('/kaggle/temp/repoproof-ollama/server.pid')
    if pid_file.exists():
        try: os.kill(int(pid_file.read_text()),signal.SIGTERM)
        except ProcessLookupError: pass
    status['elapsed_seconds'] = round(time.monotonic()-started,3)
    (results/'run_status.json').write_text(json.dumps(status,indent=2))
    with zipfile.ZipFile(archive,'w',compression=zipfile.ZIP_DEFLATED) as output:
        for path in sorted(ROOT.rglob('*')):
            if path.is_file() and '__pycache__' not in path.parts:
                output.write(path,path.relative_to(ROOT))
    print('COMPLETE' if status['complete'] else 'INCOMPLETE',
          '- saved',archive.name,'with source snapshots, raw generations and checks.',flush=True)
    print('Download the ZIP from the Output tab of the saved version.',flush=True)
""".replace("__PLAN__", repr(plan))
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
            base.cell(
                "markdown",
                """# RepoProof: frozen concise prompt baseline

Keep this notebook PRIVATE. Enable Internet and T4 x2 (inference uses GPU 0).
Choose **Save Version → Save & Run All**, then **Save**. Do not use an interactive run
for the long benchmark. The saved batch runs independently and retains its outputs.

The frozen v4 prompt has 241 initial / 190 review words and no worked examples.
All 16 original assertions remain unchanged. Three candidates (7B greedy, 8B greedy,
8B thinking) run the 16 cases and four public development excerpts. Frozen v2/7B
also runs the development excerpts. All four profiles then run four reserved excerpts.
There is no prompt revision or training between development and reserved measurements.
These are small, selected excerpts; their score is not population accuracy.

Greedy: temperature 0, seed 0, 4096 output tokens. Qwen3 thinking: temperature .6,
top_p .95, top_k 20, min_p 0, seed 0, 8192 output tokens. Each extraction retains its
600-second shared deadline. A two-hour batch budget bounds the whole notebook.

When the saved version finishes, download **repoproof_simple_v4_results.zip** from
its **Output** files and return that ZIP. It includes a completion/error status and
partial evidence on handled failures. An external interruption can still prevent output
collection; do not interpret a successful notebook status alone as extraction accuracy.
No credentials, user repository data, model deployment or SFT are included.
""",
            ),
            base.cell("code", restore),
            base.cell("code", run),
        ],
    }


if __name__ == "__main__":
    path = HERE / "repoproof_simple_v4_saved_run.ipynb"
    path.write_text(json.dumps(notebook(), indent=2))
    print(path)
