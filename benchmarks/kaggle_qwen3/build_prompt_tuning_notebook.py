"""Freeze a prompt-only 7B comparison using the existing saved-run harness."""

import argparse
import ast
import base64
import gzip
import hashlib
import json
import re
from pathlib import Path

import build_notebook as base
import build_saved_baseline_notebook as saved
import concise_prompt_v5 as candidate

HERE = Path(__file__).parent
ROOT_NAME = "repoproof_prompt_v5_20261126"
ARCHIVE_NAME = "repoproof_prompt_v5_results.zip"
FROZEN_SHA = "fc05785a6687deeb92114cca07b8ae67b30c8b8c22a0db433fc38b70cddf88e7"


def control_instructions():
    payload = (HERE / "frozen_v2_sources.json.gz").read_bytes()
    if hashlib.sha256(payload).hexdigest() != FROZEN_SHA:
        raise ValueError("Frozen v2 source checksum mismatch")
    source = json.loads(gzip.decompress(payload))["app/services/requirements/prompt.py"]
    constants = {}
    for node in ast.parse(source).body:
        if isinstance(node, ast.Assign) and isinstance(
            node.value, (ast.Constant, ast.Dict)
        ):
            for target in node.targets:
                if isinstance(target, ast.Name):
                    constants[target.id] = ast.literal_eval(node.value)
    # Reproduce the snapshot's one substitution without executing its Python code.
    system = constants["SYSTEM_PROMPT"].replace(
        "__WORKED_OUTPUT__", json.dumps(constants["_EXAMPLE"], separators=(",", ":"))
    )
    return {
        "SYSTEM_PROMPT": system,
        "REVIEW_INSTRUCTION": constants["REVIEW_INSTRUCTION"],
    }


def bundle():
    common = {
        name: (base.PROJECT / "backend" / name).read_text() for name in base.SOURCES
    }
    for name in ("setup_runtime.py", "run_benchmark.py", "evaluate_public.py"):
        common["benchmark/" + name] = (HERE / name).read_text()
    common["benchmark/public_jds.json"] = (HERE / "corpus/public_jds.json").read_text()
    control = control_instructions()
    tuned = {key: getattr(candidate, key) for key in control}
    files, prompts = {}, {}
    for variant, instructions in (("control", control), ("candidate", tuned)):
        for name, content in common.items():
            if name == "app/services/requirements/prompt.py":
                content += "\n# Frozen benchmark-only instruction overrides.\n"
                content += (
                    f"PROMPT_VERSION = 'jd-requirements-{variant}-v5-comparison'\n"
                )
                content += "\n".join(
                    f"{key} = {value!r}" for key, value in instructions.items()
                )
                content += "\n"
            files[variant + "/" + name] = content
        prompts[variant] = {
            key: {
                "text": value,
                "words": len(value.split()),
                "sha256": hashlib.sha256(value.encode()).hexdigest(),
            }
            for key, value in instructions.items()
        }
    files["frozen_prompts.json"] = json.dumps(prompts, ensure_ascii=False, indent=2)
    files["source_manifest.json"] = json.dumps(
        {
            name: hashlib.sha256(text.encode()).hexdigest()
            for name, text in files.items()
        },
        indent=2,
    )
    return files


def fresh_bundle():
    payload = (HERE / "frozen_v2_sources.json.gz").read_bytes()
    if hashlib.sha256(payload).hexdigest() != FROZEN_SHA:
        raise ValueError("Frozen v2 source checksum mismatch")
    accepted = json.loads(gzip.decompress(payload))
    files = {"control/" + name: accepted[name] for name in base.SOURCES}
    for name in ("setup_runtime.py", "run_benchmark.py", "evaluate_public.py"):
        files["control/benchmark/" + name] = (HERE / name).read_text()
    files["control/benchmark/public_jds.json"] = (
        HERE / "corpus/fresh_full_jds_10.json"
    ).read_text()
    files["source_manifest.json"] = json.dumps(
        {
            name: hashlib.sha256(text.encode()).hexdigest()
            for name, text in files.items()
        },
        indent=2,
    )
    return files


def notebook(*, fresh=False):
    files = fresh_bundle() if fresh else bundle()
    root_name = ROOT_NAME + "_fresh10" if fresh else ROOT_NAME
    archive_name = "repoproof_7b_fresh10_results.zip" if fresh else ARCHIVE_NAME
    payload = gzip.compress(json.dumps(files).encode(), mtime=0)
    restore = f"""import base64, gzip, hashlib, json
from pathlib import Path
ROOT = Path('/kaggle/working/{root_name}')
if ROOT.exists():
    raise RuntimeError('Use a fresh session: this frozen run must not overwrite evidence')
payload = base64.b64decode({base64.b64encode(payload).decode()!r})
assert hashlib.sha256(payload).hexdigest() == {hashlib.sha256(payload).hexdigest()!r}
for name, content in json.loads(gzip.decompress(payload)).items():
    relative = Path(name)
    if relative.is_absolute() or '..' in relative.parts:
        raise RuntimeError('Unsafe source path')
    target = ROOT/relative
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content)
print('Restored frozen instructions and identical extraction code/tests for both variants.')
"""
    plan = [
        (
            variant,
            "qwen2.5-coder:7b",
            variant + "_" + split,
            split == "heldout",
            {"BENCHMARK_THINK": "0", "BENCHMARK_CASES": ""},
            split,
        )
        for split in ("development", "heldout")
        for variant in ("control", "candidate")
    ]
    if fresh:
        plan = [
            (
                "control",
                "qwen2.5-coder:7b",
                "accepted_v2_fresh10",
                True,
                {"BENCHMARK_THINK": "0", "BENCHMARK_CASES": ""},
                "development",
            )
        ]
    run = "".join(saved.notebook()["cells"][2]["source"])
    run, count = re.subn(
        r"^experiments = .*?$",
        lambda _: "experiments = " + repr(plan),
        run,
        flags=re.MULTILINE,
    )
    if count != 1:
        raise ValueError("Saved batch template changed")
    run = run.replace("repoproof_simple_v4_results.zip", archive_name)
    if fresh:
        # Surface case progress in Kaggle's saved logs; per-case raw evidence is
        # still written by run_benchmark.py into the downloadable archive.
        run = run.replace(
            "stdout=log,stderr=subprocess.STDOUT",
            "stdout=None,stderr=subprocess.STDOUT",
        )
    result = {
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
                """# RepoProof: prompt-only 7B comparison

Keep PRIVATE. Use T4 x2 (GPU 0 only), Internet enabled, Save Version → Save & Run All.
Both variants use the identical current extraction code, recovery, schema and tests.
Control imports the accepted v2 instruction strings; candidate uses one frozen concise v5.
Each runs all original 16 assertions and all eight previously evaluated public excerpts.
The latter are seen regression data, NOT an unseen holdout or population accuracy estimate.
Temperature 0, seed 0, Q4_K_M, 4096 output tokens, 600 seconds shared extraction deadline.
No prompt revisions occur during the run. Passing all 16 originals is required for adoption.
Raw responses, source hashes, exact instruction strings and partial failures are archived.
This benchmark does not deploy a prompt, train a model or send private repository data.
""",
            ),
            base.cell("code", restore),
            base.cell("code", run),
        ],
    }
    if fresh:
        result["cells"][0] = base.cell(
            "markdown",
            """# RepoProof: accepted local 7B on ten new full postings

Keep PRIVATE. T4 x2, Internet enabled, Save Version → Save & Run All.
This uses the exact accepted v2 application snapshot, model digest and instruction strings.
Ten additional complete postings across ten companies retain their original source text.
Selected critical checks were authored before inspecting model outputs. They are not
exhaustive or human-reviewed gold, and this deliberately chosen set is not representative.
Includes packed paragraphs, Unicode punctuation, benefits, employment/education alternatives,
explicit preferences, employment years and repository-independent qualifications.
All ten sources must remain reserved from future SFT. No prompt tuning during this run.
Greedy temperature 0, seed 0, 4096 output tokens, 600-second shared deadline per posting.
Raw responses, source snapshots, model metadata and independent audits are archived.
""",
        )
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--fresh-baseline", action="store_true")
    args = parser.parse_args()
    output = HERE / (
        "repoproof_7b_fresh10.ipynb"
        if args.fresh_baseline
        else "repoproof_prompt_v5.ipynb"
    )
    output.write_text(json.dumps(notebook(fresh=args.fresh_baseline), indent=1) + "\n")
    print(output)
    if not args.fresh_baseline:
        frozen = json.loads(bundle()["frozen_prompts.json"])
        (HERE / "concise_prompt_v5.json").write_text(
            json.dumps(frozen, indent=2) + "\n"
        )
        print(
            {
                variant: {key: value["words"] for key, value in rows.items()}
                for variant, rows in frozen.items()
            }
        )
