"""Freeze a context-aware review experiment against the accepted v2 application."""

import ast
import base64
import gzip
import hashlib
import json
from pathlib import Path

import build_empty_review_notebook as previous

HERE = Path(__file__).parent
ROOT_NAME = "repoproof_context_review_v2_20261126"
ARCHIVE_NAME = "repoproof_context_review_v2_results.zip"
PROMPT = "app/services/requirements/prompt.py"


def replace_constant(source, name, value):
    node = next(
        n
        for n in ast.parse(source).body
        if isinstance(n, ast.Assign)
        and any(isinstance(t, ast.Name) and t.id == name for t in n.targets)
    )
    lines = source.splitlines(keepends=True)
    return (
        "".join(lines[: node.lineno - 1])
        + f"{name} = {value!r}\n"
        + "".join(lines[node.end_lineno :])
    )


def bundle():
    files = previous.bundle()
    specification = json.loads((HERE / "context_review_v2.json").read_text())
    original = files["control/" + PROMPT]
    review = next(
        ast.literal_eval(n.value)
        for n in ast.parse(original).body
        if isinstance(n, ast.Assign)
        and any(isinstance(t, ast.Name) and t.id == "REVIEW_INSTRUCTION" for t in n.targets)
    )
    candidate = replace_constant(
        original, "REVIEW_INSTRUCTION", specification["review_prefix"] + "\n" + review
    )
    files["candidate/" + PROMPT] = replace_constant(
        candidate, "PROMPT_VERSION", specification["version"]
    )
    seen = json.loads(files["control/benchmark/public_jds.json"])["cases"]
    fresh = json.loads((HERE / "corpus/context_review_validation5.json").read_text())["cases"]
    corpus = {
        "version": "context-review-v2",
        "cases": [
            *[{**c, "split": "development"} for c in seen],
            *fresh,
        ],
    }
    for variant in ("control", "candidate"):
        files[variant + "/benchmark/public_jds.json"] = json.dumps(
            corpus, ensure_ascii=False, indent=2
        )
    files["experiment.json"] = json.dumps(
        {
            "policy": "context-review-v2",
            "selected_baseline": json.loads((HERE / "selected_baseline.json").read_text()),
            "changes": [
                "Empty-result review policy from the isolated v1 experiment",
                specification,
            ],
            "development": "23 observed sources, unchanged labels; 839 selected checks",
            "validation": "Five additional complete postings from five additional companies",
            "gate": {
                "originals": "Both variants pass all 16 original assertions",
                "development": "Higher aggregate checks and fewer missing requirement lines",
                "validation": "Higher aggregate checks and fewer missing requirement lines",
                "precision": "Context false positives must not increase in either split",
                "priority": "Priority failures must not increase in either split",
            },
            "limits": "Same initial prompt, model, schema, sampling, shared deadline, maximum two passes",
            "annotation_limit": "Partial agent-authored checks, not exhaustive expert gold or population accuracy",
            "deployment": "No automatic adoption or production deployment",
        },
        indent=2,
    )
    files.pop("source_manifest.json")
    files["source_manifest.json"] = json.dumps(
        {name: hashlib.sha256(content.encode()).hexdigest() for name, content in files.items()},
        indent=2,
    )
    return files


def notebook():
    payload = gzip.compress(json.dumps(bundle()).encode(), mtime=0)
    result = previous.notebook()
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
print('Restored accepted v2 control and isolated context-review v2 candidate.')
"""
    run = "".join(result["cells"][2]["source"]).replace(previous.ARCHIVE_NAME, ARCHIVE_NAME)
    # Keep failure locations visible in saved logs without depending on ZIP downloads.
    run = run.replace(
        "'missing_lines':[f['line'] for f in a['failures'] if f['rule']=='requirement_present'],",
        """'missing_lines':[f['line'] for f in a['failures'] if f['rule']=='requirement_present'],
                'context_false_positive_lines':[f['line'] for f in a['failures']
                    if f['rule']=='context_not_requirement'],
                'priority_error_lines':[f['line'] for f in a['failures'] if f['rule']=='priority'],""",
    )
    # The dependency is needed by Kaggle's preinstalled sitecustomize, outside app logic.
    run = run.replace("'zstandard==0.25.0'", "'zstandard==0.25.0', 'wrapt==1.17.3'")
    result["cells"] = [
        previous.base.cell(
            "markdown",
            """# RepoProof: context-aware recovery review

PRIVATE. T4 x2, GPU 0 only, Internet enabled. Save Version → Save & Run All.
Compare accepted v2 with empty-result review plus one generic review eligibility rule.
Initial extraction prompt, original 16 assertions, model, schema and two-pass limit stay fixed.
23 observed sources are development data; five additional complete postings are validation.
The gate requires better recall/check counts without increased context or priority failures
in either split, and all original checks passing. No labels or prompts change during the run.
Checks are partial agent-authored annotations, not exhaustive expert gold. Reserve all input
texts/IDs from training. No training, deployment or automatic promotion occurs.
The output ZIP retains raw generations, manifests, audits and source hashes.
COMPARISON_JSON in saved Logs also exposes metrics and error line IDs without ZIP downloads.
""",
        ),
        previous.base.cell("code", restore),
        previous.base.cell("code", run),
    ]
    return result


if __name__ == "__main__":
    output = HERE / "repoproof_context_review_v2.ipynb"
    output.write_text(json.dumps(notebook(), indent=1) + "\n")
    print(output)
