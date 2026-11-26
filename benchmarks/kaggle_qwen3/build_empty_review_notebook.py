"""Compare one recovery change with the pinned v2 application and unchanged prompts."""

import ast
import base64
import gzip
import hashlib
import json
import re
from pathlib import Path

import build_notebook as base
import build_prompt_tuning_notebook as previous

HERE = Path(__file__).parent
ROOT_NAME = "repoproof_empty_review_v1_20261126"
ARCHIVE_NAME = "repoproof_empty_review_v1_results.zip"
RECOVERY = "app/services/requirements/recovery.py"


def function_source(source):
    node = next(
        n
        for n in ast.parse(source).body
        if isinstance(n, ast.FunctionDef) and n.name == "review_targets"
    )
    return node, ast.get_source_segment(source, node)


def bundle():
    selected = json.loads((HERE / "selected_baseline.json").read_text())
    payload = (HERE / selected["application_snapshot"]).read_bytes()
    if hashlib.sha256(payload).hexdigest() != selected["application_snapshot_sha256"]:
        raise ValueError("Accepted source snapshot checksum mismatch")
    accepted = json.loads(gzip.decompress(payload))
    original = accepted[RECOVERY]
    node, _ = function_source(original)
    _, replacement = function_source((HERE / "empty_review_candidate.py").read_text())
    lines = original.splitlines(keepends=True)
    patched = (
        "".join(lines[: node.lineno - 1])
        + replacement
        + "\n"
        + "".join(lines[node.end_lineno :])
    )
    if patched == original:
        raise ValueError("Candidate must contain the reviewed recovery change")
    development = json.loads((HERE / "corpus/public_jds.json").read_text())["cases"]
    development += json.loads((HERE / "corpus/fresh_full_jds_10.json").read_text())[
        "cases"
    ]
    validation = json.loads(
        (HERE / "corpus/empty_review_validation5.json").read_text()
    )["cases"]
    corpus = {
        "version": "empty-review-v1",
        "cases": [
            *[{**case, "split": "development"} for case in development],
            *[{**case, "split": "heldout"} for case in validation],
        ],
    }
    files = {}
    for variant in ("control", "candidate"):
        for name in base.SOURCES:
            files[f"{variant}/{name}"] = (
                patched
                if variant == "candidate" and name == RECOVERY
                else accepted[name]
            )
        for name in ("setup_runtime.py", "run_benchmark.py", "evaluate_public.py"):
            files[f"{variant}/benchmark/{name}"] = (HERE / name).read_text()
        files[f"{variant}/benchmark/public_jds.json"] = json.dumps(
            corpus, ensure_ascii=False, indent=2
        )
    files["experiment.json"] = json.dumps(
        {
            "policy": "empty-result-review-v1",
            "selected_baseline": selected,
            "only_application_change": RECOVERY + ":review_targets",
            "development": "18 previously evaluated sources; original annotations retained",
            "validation": "5 additional complete postings, source/checks frozen before inference",
            "limits": "Same v2 prompts, model, schema, shared deadline and maximum two passes",
            "gate": "All 16 originals pass, development checks improve, validation does not regress",
            "annotation_limit": "Selected agent-authored critical checks, not exhaustive expert gold",
        },
        indent=2,
    )
    files["source_manifest.json"] = json.dumps(
        {
            name: hashlib.sha256(content.encode()).hexdigest()
            for name, content in files.items()
        },
        indent=2,
    )
    return files


def notebook():
    files = bundle()
    payload = gzip.compress(json.dumps(files).encode(), mtime=0)
    restore = f"""import base64, gzip, hashlib, json
from pathlib import Path
ROOT = Path('/kaggle/working/{ROOT_NAME}')
if ROOT.exists():
    raise RuntimeError('Use a fresh session; existing evidence must not be overwritten')
payload = base64.b64decode({base64.b64encode(payload).decode()!r})
assert hashlib.sha256(payload).hexdigest() == {hashlib.sha256(payload).hexdigest()!r}
for name, content in json.loads(gzip.decompress(payload)).items():
    relative = Path(name)
    if relative.is_absolute() or '..' in relative.parts:
        raise ValueError('Unsafe source path')
    target = ROOT/relative
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content)
print('Restored pinned v2 control and one recovery-policy change. Prompts/tests unchanged.')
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
    run = "".join(previous.notebook(fresh=True)["cells"][2]["source"])
    run, count = re.subn(
        r"^experiments = .*?$",
        lambda _: "experiments = " + repr(plan),
        run,
        flags=re.MULTILINE,
    )
    if count != 1:
        raise ValueError("Saved batch template changed")
    run = run.replace("repoproof_7b_fresh10_results.zip", ARCHIVE_NAME)
    summarize = """
    from collections import Counter
    comparison = {}
    for _, _, label, _, _, _ in experiments:
        summary = json.loads((results/label/'summary.json').read_text())
        originals = [r for r in summary['cases'] if not r['case'].startswith('public_')]
        by_case = {r['case']:r for r in summary['cases']}
        comparison[label] = {
            'original_passed': sum(r['passed'] for r in originals),
            'original_total': len(originals),
            'original_failed': [r['case'] for r in originals if not r['passed']],
            'critical_passed': summary['public_checks_passed'],
            'critical_total': summary['public_checks_total'],
            'median_seconds': summary['median_seconds'],
            'failure_rules': dict(Counter(f['rule'] for a in summary['public_audits'] for f in a['failures'])),
            'public_cases': [{
                'id':a['case'], 'passed':a['passed_checks'], 'total':a['total_checks'],
                'requirements':by_case['public_'+a['case']]['requirements'],
                'missing_lines':[f['line'] for f in a['failures'] if f['rule']=='requirement_present'],
            } for a in summary['public_audits']],
        }
    (results/'comparison.json').write_text(json.dumps(comparison, indent=2))
    print('COMPARISON_JSON '+json.dumps(comparison,separators=(',',':')),flush=True)
"""
    run = run.replace(
        "    status['complete'] = True", summarize + "    status['complete'] = True"
    )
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
                """# RepoProof: bounded review of empty extractions

PRIVATE. T4 x2 (GPU 0 only), Internet enabled. Save Version → Save & Run All.
Compare the exact accepted v2 app with one recovery change. Initial/review prompts,
model digest, schema, original 16 assertions, sampling and two-pass limit are identical.
When no grounded requirements survive, the candidate rechecks context/uncertain lines
in the existing review pass. Instructions remain excluded; genuine context may stay empty.
18 seen sources are development/regression data. Five additional full postings are
validation inputs with checks frozen before inference; labels are selected agent-authored
critical checks, not exhaustive expert gold. No prompt or label edits during this run.
All benchmark texts must remain outside SFT. No production deployment or training occurs.
The ZIP retains raw generations, final manifests, audits and source hashes. Compact
comparison JSON is also printed in saved Logs so archive-download problems cannot hide scores.
""",
            ),
            base.cell("code", restore),
            base.cell("code", run),
        ],
    }


if __name__ == "__main__":
    output = HERE / "repoproof_empty_review_v1.ipynb"
    output.write_text(json.dumps(notebook(), indent=1) + "\n")
    print(output)
