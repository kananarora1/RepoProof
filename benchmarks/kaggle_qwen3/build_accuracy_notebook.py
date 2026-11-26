"""Compare frozen v2 with a candidate on development data, then locked held-out data."""

import base64
import gzip
import hashlib
import importlib.util
import json
import os
from pathlib import Path

HERE = Path(__file__).parent
STAGE = os.environ.get("BENCHMARK_STAGE", "development")
ROOT_NAME = os.environ.get("BENCHMARK_RUN_NAME", f"repoproof_accuracy_v3_{STAGE}_20261125")
if not ROOT_NAME.isidentifier():
    raise ValueError("Experiment folder must be a simple identifier")


def experiment_plan(stage, final_model="qwen2.5-coder:7b", final_thinking=False):
    if final_model not in {"qwen2.5-coder:7b", "qwen3:8b"}:
        raise ValueError("Unknown final model")
    if final_thinking and final_model != "qwen3:8b":
        raise ValueError("Thinking requires the thinking-capable model")
    plain = {"BENCHMARK_THINK": "0", "BENCHMARK_CASES": ""}
    thinking = {"BENCHMARK_THINK": "1", "BENCHMARK_CASES": ""}
    difficult = "independent_and,overlapping"
    if stage == "simplified":
        return "development", [
            ("candidate", "qwen2.5-coder:7b", "v4_7b_development", False, plain),
            ("candidate", "qwen3:8b", "v4_8b_greedy_development", False, plain),
            ("candidate", "qwen3:8b", "v4_8b_thinking_development", False, thinking),
        ]
    if stage == "simplified_heldout":
        # Measure the frozen SFT starting point, even when it fails the adoption gate.
        return "heldout", [
            ("original", "qwen2.5-coder:7b", "v2_7b_heldout", True, plain),
            ("candidate", "qwen2.5-coder:7b", "v4_7b_heldout", True, plain),
            ("candidate", "qwen3:8b", "v4_8b_greedy_heldout", True, plain),
            ("candidate", "qwen3:8b", "v4_8b_thinking_heldout", True, thinking),
        ]
    if stage == "accuracy_screen":
        return "development", [
            ("candidate", "qwen2.5-coder:7b", "v3_7b_development", False, plain),
            (
                "candidate",
                "qwen3:8b",
                "v3_8b_greedy_screen",
                False,
                {**plain, "BENCHMARK_CASES": difficult},
            ),
            (
                "candidate",
                "qwen3:8b",
                "v3_8b_thinking_preflight",
                False,
                {**thinking, "BENCHMARK_CASES": difficult},
            ),
        ]
    if stage == "development":
        return "development", [
            ("candidate", "qwen3:8b", "v3_8b_development", False, plain),
            ("candidate", "qwen2.5-coder:7b", "v3_7b_development", False, plain),
        ]
    if stage == "final_development":
        return "development", [
            ("candidate", "qwen2.5-coder:7b", "v3_7b_development", False, plain),
            ("candidate", "qwen3:8b", "v3_8b_thinking_full", False, thinking),
        ]
    if stage == "grouping_screen":
        return "development", [
            (
                "candidate",
                "qwen2.5-coder:7b",
                "v3_7b_grouping",
                False,
                {**plain, "BENCHMARK_CASES": difficult},
            ),
            (
                "candidate",
                "qwen3:8b",
                "v3_8b_thinking_grouping",
                False,
                {**thinking, "BENCHMARK_CASES": difficult},
            ),
        ]
    if stage in {"thinking_preflight", "thinking_full"}:
        if stage == "thinking_preflight":
            thinking["BENCHMARK_CASES"] = difficult
        return "development", [("candidate", "qwen3:8b", "v3_8b_" + stage, False, thinking)]
    if stage == "heldout":
        return "heldout", [
            ("original", "qwen2.5-coder:7b", "v2_7b_heldout", True, plain),
            (
                "candidate",
                final_model,
                "candidate_selected_heldout",
                True,
                thinking if final_thinking else plain,
            ),
        ]
    raise ValueError("Unknown experiment stage")


def builder():
    spec = importlib.util.spec_from_file_location("notebook_builder", HERE / "build_notebook.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def historical_files():
    payload = (HERE / "frozen_v2_sources.json.gz").read_bytes()
    if hashlib.sha256(payload).hexdigest() != (
        "fc05785a6687deeb92114cca07b8ae67b30c8b8c22a0db433fc38b70cddf88e7"
    ):
        raise ValueError("Frozen original source changed")
    return json.loads(gzip.decompress(payload))


def paired_files():
    current, _, _ = builder().bundle()
    previous = historical_files()
    original = {
        name: previous[name] if name.startswith(("app/", "tests/")) else content
        for name, content in current.items()
        if name != "source_manifest.json"
    }
    output = {}
    for label, files in [("original", original), ("candidate", current)]:
        hashes = {
            name: hashlib.sha256(content.encode()).hexdigest()
            for name, content in files.items()
            if name != "source_manifest.json"
        }
        output.update(
            {
                label + "/" + name: content
                for name, content in files.items()
                if name != "source_manifest.json"
            }
        )
        output[label + "/source_manifest.json"] = json.dumps(hashes, indent=2)
    return output


def notebook():
    base = builder()
    split, experiments = experiment_plan(
        STAGE,
        os.environ.get("BENCHMARK_FINAL_MODEL", "qwen2.5-coder:7b"),
        os.environ.get("BENCHMARK_FINAL_THINK", "0") == "1",
    )
    files = paired_files()
    payload = gzip.compress(json.dumps(files).encode(), mtime=0)
    encoded = base64.b64encode(payload).decode()
    digest = hashlib.sha256(payload).hexdigest()
    restore = f"""import base64, gzip, hashlib, json
from pathlib import Path
ROOT = Path('/kaggle/working/{ROOT_NAME}')
ROOT.mkdir(parents=True, exist_ok=True)
payload = base64.b64decode({encoded!r})
assert hashlib.sha256(payload).hexdigest() == {digest!r}
for name, content in json.loads(gzip.decompress(payload)).items():
    relative = Path(name)
    if relative.is_absolute() or '..' in relative.parts:
        raise RuntimeError('Unsafe source path')
    destination = ROOT / relative
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(content)
print('Restored frozen v2 and candidate with identical tests and public audit rules.')
"""
    job = """import json,os,signal,subprocess,sys,traceback
from pathlib import Path
root=Path(__file__).resolve().parent
results=root/'results'
experiments=__EXPERIMENTS__
completed=[]
try:
    for variant,model,label,only_public,profile in experiments:
        source=root/variant
        environment={**os.environ,'BENCHMARK_MODEL':model,
                     'BENCHMARK_PUBLIC_SPLIT':__SPLIT__,
                     'BENCHMARK_ONLY_PUBLIC':'1' if only_public else '0',
                     'BENCHMARK_RESULTS_DIR':str(results/label),**profile}
        print('EXPERIMENT',label,flush=True)
        subprocess.run([sys.executable,str(source/'benchmark/setup_runtime.py')],
                       cwd=source,env=environment,check=True,timeout=2400)
        subprocess.run([sys.executable,str(source/'benchmark/run_benchmark.py')],
                       cwd=source,env=environment,check=True,timeout=10800)
        completed.append(label)
        (results/'completed.json').write_text(json.dumps(completed))
except Exception:
    traceback.print_exc()
    (results/'job_error.txt').write_text(traceback.format_exc())
finally:
    pid_file=Path('/kaggle/temp/repoproof-ollama/server.pid')
    if pid_file.exists():
        try: os.kill(int(pid_file.read_text()),signal.SIGTERM)
        except ProcessLookupError: pass
    (results/'job_finished.txt').write_text('finished')
"""
    job = job.replace("__EXPERIMENTS__", repr(experiments)).replace("__SPLIT__", repr(split))
    launch = f"""import os, subprocess, sys, venv
VENV = Path('/kaggle/temp/repoproof-benchmark-venv')
if not (VENV / 'bin/python').exists():
    venv.create(VENV, with_pip=False)
python = str(VENV / 'bin/python')
environment = {{key:value for key,value in os.environ.items()
               if key not in {{'PYTHONPATH','PYTHONHOME'}}}}
environment['PYTHONUNBUFFERED']='1'
subprocess.run([sys.executable,'-m','pip','--python',python,'install','-q',
               'httpx==0.28.1','pydantic==2.14.4','pydantic-settings==2.16.3',
               'pytest==9.2.0','zstandard==0.25.0'],env=environment,check=True,timeout=300)
results=ROOT/'results'
results.mkdir(exist_ok=True)
if (results/'job.pid').exists():
    raise RuntimeError('This immutable experiment already started. Inspect it; do not overwrite.')
(ROOT/'run_experiments.py').write_text({job!r})
with (results/'job.log').open('w') as log:
    process=subprocess.Popen([python,str(ROOT/'run_experiments.py')],cwd=ROOT,
                             env=environment,stdout=log,stderr=subprocess.STDOUT)
(results/'job.pid').write_text(str(process.pid))
print('Started controlled experiments:',process.pid)
"""
    progress = """import json
results=ROOT/'results'
print((results/'job.log').read_text(errors='replace')[-6000:])
for path in sorted(results.glob('*/summary.json')):
    summary=json.loads(path.read_text())
    print(path.parent.name, {key:summary[key] for key in
          ('passed','total','public_checks_passed','public_checks_total')})
print('Finished:',(results/'job_finished.txt').exists())
"""
    export = """import base64,shutil
from IPython.display import HTML,display
if not (results/'job_finished.txt').exists():
    raise RuntimeError('Wait for experiment completion before exporting.')
archive=shutil.make_archive(str(ROOT)+'_results','zip',ROOT)
encoded=base64.b64encode(Path(archive).read_bytes()).decode('ascii')
display(HTML('<pre id="repoproof-accuracy-export">'+encoded+'</pre>'))
"""
    return {
        "nbformat": 4,
        "nbformat_minor": 5,
        "metadata": {
            "kernelspec": {"display_name": "Python 3", "language": "python", "name": "python3"}
        },
        "cells": [
            base.cell(
                "markdown",
                f"""# RepoProof accuracy experiments: {STAGE}

GPU T4 x2 allocated; GPU 0 used. Frozen v2 and candidate sources are retained separately.
The original 16 tests are unchanged. Eight public JD excerpts have source URLs and frozen labels;
this stage uses the four {split} excerpts. Held-out outputs must not guide prompt tuning.
Greedy runs use temperature 0. The separate Qwen3 reasoning candidate uses thinking enabled,
temperature .6, top_p .95, top_k 20, min_p 0, 8192 output tokens, and the same 600-second deadline.
Seed 0 throughout. The thinking preflight is explicitly a subset, not the full regression suite.
No credentials or user repositories included.
Original prompts/recovery and candidate prompts/recovery are stored separately and hashed.
Do not run the export cell until all experiments finish. Stop the session after results are saved.
""",
            ),
            base.cell("code", restore),
            base.cell("code", launch),
            base.cell("code", progress),
            base.cell("code", export),
        ],
    }


if __name__ == "__main__":
    destination = HERE / (
        "repoproof_accuracy_v3.ipynb"
        if STAGE == "development"
        else f"repoproof_accuracy_{STAGE}.ipynb"
    )
    destination.write_text(json.dumps(notebook(), indent=2))
    print(destination)
