"""Package only the SFT pilot, frozen extraction code, and reserved evaluation fixtures."""

import ast
import base64
import gzip
import hashlib
import importlib.util
import json
from pathlib import Path

HERE = Path(__file__).parent
PROJECT = HERE.parents[1]
PACKAGES = [
    "transformers==4.57.3",
    "peft==0.18.0",
    "accelerate==1.11.0",
    "bitsandbytes==0.48.2",
    "huggingface-hub==0.36.0",
    "tokenizers==0.22.1",
    "safetensors==0.6.2",
]
BASE_PACKAGES = [
    "pydantic==2.14.4",
    "pydantic-settings==2.16.3",
    "httpx==0.28.1",
    "pytest==9.2.0",
    "wrapt==1.17.3",
]


def bundle():
    path = HERE.parent / "kaggle_qwen3/build_notebook.py"
    spec = importlib.util.spec_from_file_location("extraction_bundle", path)
    builder = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(builder)
    files, _, _ = builder.bundle()
    files.pop("source_manifest.json")
    for name in ("data.py", "evaluate.py", "train.py"):
        files[name] = (HERE / name).read_text()
    corpus = json.loads(files["benchmark/public_jds.json"])
    reserved = [case["text"] for case in corpus["cases"]]
    for name in ("fresh_full_jds_10.json", "empty_review_validation5.json", "context_review_validation5.json"):
        additional = json.loads((HERE.parent / "kaggle_qwen3/corpus" / name).read_text())
        reserved += [case["text"] for case in additional["cases"]]
    fixtures = json.loads(files["tests/fixtures/job_descriptions.json"])
    reserved += [
        "\n".join(item["text"] for item in case["requirements"]) for case in fixtures
    ]
    tree = ast.parse(files["tests/test_real_ollama.py"])
    function = next(
        node
        for node in tree.body
        if isinstance(node, ast.FunctionDef)
        and node.name == "test_real_model_preserves_extraction_edge_cases"
    )
    texts = next(
        node.value
        for node in function.body
        if isinstance(node, ast.Assign)
        and any(
            isinstance(target, ast.Name) and target.id == "texts"
            for target in node.targets
        )
    )
    reserved += list(ast.literal_eval(texts).values())
    reserved.append(files["tests/fixtures/long_platform_jd.txt"])
    files["reserved_texts.json"] = json.dumps(reserved, ensure_ascii=False)
    files["frozen_prompt.json"] = (
        HERE.parent / "kaggle_qwen3/simple_prompt_v4.json"
    ).read_text()
    files["source_manifest.json"] = json.dumps(
        {
            name: hashlib.sha256(value.encode()).hexdigest()
            for name, value in files.items()
        },
        indent=2,
    )
    return files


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
    files = bundle()
    payload = gzip.compress(json.dumps(files).encode(), mtime=0)
    encoded, checksum = (
        base64.b64encode(payload).decode(),
        hashlib.sha256(payload).hexdigest(),
    )
    config = """# First use check_data with reviewed.jsonl attached. No GPU needed for that step.
MODE = "check_data"  # Change to "train" only after DATA_OK.
REVIEWED_DATA = "/kaggle/input/repoproof-sft-labels/reviewed.jsonl"  # Copy your actual input path.
MAX_LENGTH = 2048  # Complete prompt + JD + target; no truncation. T4 memory is limited.
"""
    restore = f"""import base64, gzip, hashlib, json
from pathlib import Path
ROOT = Path('/kaggle/working/repoproof_sft_qwen3')
ROOT.mkdir(parents=True, exist_ok=True)
payload = base64.b64decode({encoded!r})
assert hashlib.sha256(payload).hexdigest() == {checksum!r}
for name, content in json.loads(gzip.decompress(payload)).items():
    relative = Path(name)
    if relative.is_absolute() or '..' in relative.parts:
        raise ValueError('Unsafe bundled path')
    path = ROOT/relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding='utf-8')
print('Restored allowlisted SFT code and frozen evaluation fixtures; no credentials included.')
"""
    run = """import json, os, shutil, subprocess, sys, traceback, venv, zipfile
OUTPUT = ROOT/'artifacts'
OUTPUT.mkdir(exist_ok=True)
status = {'complete':False,'mode':MODE,'error':None}
try:
    if MODE not in {'check_data','train'}:
        raise ValueError('MODE must be check_data or train')
    data = Path(REVIEWED_DATA)
    if not data.is_file():
        raise ValueError('Attach reviewed.jsonl as private Kaggle input and set REVIEWED_DATA to its actual path')
    if MODE == 'train' and (OUTPUT/'comparison.json').exists():
        raise ValueError('This run already completed; use a fresh saved version instead of overwriting results')
    VENV = Path('/kaggle/temp/repoproof-sft-venv')
    if not (VENV/'bin/python').exists():
        venv.create(VENV, with_pip=False)
    python = str(VENV/'bin/python')
    environment = {key:value for key,value in os.environ.items()
                   if key not in {'PYTHONPATH','PYTHONHOME','PIP_INDEX_URL','PIP_EXTRA_INDEX_URL',
                                  'HF_TOKEN','HUGGING_FACE_HUB_TOKEN'}}
    environment.update(CUDA_VISIBLE_DEVICES='0', PYTHONNOUSERSITE='1',
                       PYTHONUNBUFFERED='1', HF_HOME='/kaggle/temp/repoproof-sft-hf',
                       TOKENIZERS_PARALLELISM='false', USE_TF='0', USE_FLAX='0',
                       HF_HUB_DISABLE_IMPLICIT_TOKEN='1',
                       OLLAMA_TIMEOUT_SECONDS='600', OLLAMA_OUTPUT_TOKENS='4096')
    pip = [sys.executable,'-m','pip','--python',python,'install','--no-cache-dir','-q']
    with (OUTPUT/'execution.log').open('w') as log:
        subprocess.run(pip+__BASE__,env=environment,check=True,stdout=log,stderr=subprocess.STDOUT,timeout=600)
        command = [python,str(ROOT/'train.py'),'--data',str(data),'--output',str(OUTPUT),
                   '--max-length',str(MAX_LENGTH)]
        # Review/schema/split validation occurs before the large training dependencies or weights.
        subprocess.run(command+['--mode','check_data'],cwd=ROOT,env=environment,check=True,
                       stdout=log,stderr=subprocess.STDOUT,timeout=180)
        print('DATA_OK: see artifacts/data_manifest.json for the group split.',flush=True)
        if MODE == 'train':
            if shutil.disk_usage('/kaggle/temp').free < 30*1024**3:
                raise RuntimeError('Need 30 GiB free temporary disk for pinned dependencies and model weights')
            print('Installing pinned GPU dependencies, then starting Qwen3-8B QLoRA and paired greedy evaluation.',flush=True)
            subprocess.run(pip+['torch==2.8.0','--index-url','https://download.pytorch.org/whl/cu126'],
                           env=environment,check=True,stdout=log,stderr=subprocess.STDOUT,timeout=1800)
            subprocess.run(pip+__PACKAGES__,env=environment,check=True,stdout=log,
                           stderr=subprocess.STDOUT,timeout=900)
            subprocess.run(command+['--mode','train'],cwd=ROOT,env=environment,check=True,
                           stdout=log,stderr=subprocess.STDOUT,timeout=14400)
    status['complete'] = True
except Exception:
    status['error'] = traceback.format_exc()
    print('INCOMPLETE. Return the results ZIP; execution.log contains the detailed failure.',flush=True)
finally:
    (OUTPUT/'run_status.json').write_text(json.dumps(status,indent=2))
    result_zip = ROOT.parent/'repoproof_sft_results.zip'
    with zipfile.ZipFile(result_zip,'w',zipfile.ZIP_DEFLATED) as archive:
        for path in sorted(ROOT.rglob('*')):
            if path.is_file() and not {'adapter','checkpoints','__pycache__'} & set(path.relative_to(ROOT).parts):
                archive.write(path,path.relative_to(ROOT))
    if (OUTPUT/'adapter').is_dir():
        shutil.make_archive(str(ROOT.parent/'repoproof_qwen3_adapter'),'zip',OUTPUT/'adapter')
    print('COMPLETE' if status['complete'] else 'INCOMPLETE', '- mode:',MODE,flush=True)
    print('Download repoproof_sft_results.zip from the saved version Output tab. No inline download link.')
    if MODE == 'train': print('Keep repoproof_qwen3_adapter.zip too, if present. Do not deploy it yet.')
""".replace("__BASE__", repr(BASE_PACKAGES)).replace("__PACKAGES__", repr(PACKAGES))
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
                """# RepoProof — Qwen3-8B QLoRA pilot

Manual setup: keep this notebook and uploaded labels PRIVATE; Internet on.
Attach reviewed.jsonl, copy its Kaggle input path into the configuration cell.
First choose MODE=check_data (CPU is enough). Only after DATA_OK, set MODE=train,
choose T4 x2, then **Save Version → Save & Run All → Save**.
One GPU is used. Two 16 GB T4s are not one 32 GB device.

Raw JDs, SkillSpan spans, and unchecked model answers are not full extraction gold.
The checker requires reviewed targets, exact grounding and a group split. It does not
prove label semantics or find every near-duplicate template. Group those manually.

Training uses the pinned official Qwen3-8B base, NF4 + LoRA adapters, FP16, batch 1,
gradient accumulation 8, rank 16, two epochs, learning rate 1e-4. Only completion tokens
contribute to loss. Complete examples exceeding MAX_LENGTH are rejected, never truncated.
This is a small setup pilot, not a claim that those hyperparameters are optimal.

Before and after training: same frozen instructions, schema in a JSON input wrapper,
thinking disabled, greedy decoding, same deterministic validation and 16 original
assertions + eight public excerpts. NF4/HF without JSON grammar differs from the earlier
Ollama Q4_K_M run; compare the paired HF base and adapter, not their scores across runtimes.
The pilot supervises initial extraction only; the existing targeted review still runs
during evaluation. Future review training would need separately reviewed examples.

Download repoproof_sft_results.zip from the saved version's Output tab, and retain the
separate repoproof_qwen3_adapter.zip. A handled failure still writes the results ZIP.
External termination can interrupt final export. No public upload, tracking service,
automatic deployment, benchmark-label training or paid endpoint is used.
""",
            ),
            cell("code", config),
            cell("code", restore),
            cell("code", run),
        ],
    }


if __name__ == "__main__":
    path = HERE / "repoproof_qwen3_8b_sft.ipynb"
    path.write_text(json.dumps(notebook(), indent=2))
    print(path)
