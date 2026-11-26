"""Rescore saved public outputs with one audit version, preserving original evidence."""

import argparse
import hashlib
import json
from pathlib import Path

from evaluate_public import AUDIT_VERSION, evaluate

HERE = Path(__file__).parent


def summarize(directory, corpus):
    summary = json.loads((directory / "summary.json").read_text())
    regression = [case for case in summary["cases"] if not case["case"].startswith("public_")]
    audits = []
    for case in corpus["cases"]:
        path = directory / f"public_{case['id']}.json"
        if not path.exists():
            continue
        manifest = json.loads(path.read_text())
        if (
            manifest["job_description"] != case["text"]
            or hashlib.sha256(case["text"].encode()).hexdigest() != case["sha256"]
        ):
            raise ValueError(f"Source changed for {case['id']}: cannot compare this output")
        audits.append(evaluate(case, manifest))
    return {
        "directory": str(directory),
        "model": summary["model"]["name"],
        "thinking": summary.get("thinking", False),
        "regression_passed": sum(case["passed"] for case in regression),
        "regression_total": len(regression),
        "regression_failures": [case["case"] for case in regression if not case["passed"]],
        "public_passed": sum(not audit["failures"] for audit in audits),
        "public_total": len(audits),
        "public_checks_passed": sum(audit["passed_checks"] for audit in audits),
        "public_checks_total": sum(audit["total_checks"] for audit in audits),
        "public_audits": audits,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("roots", nargs="+", type=Path)
    args = parser.parse_args()
    corpus_path = HERE / "corpus/public_jds.json"
    corpus = json.loads(corpus_path.read_text())
    paths = sorted({path for root in args.roots for path in root.rglob("summary.json")})
    print(
        json.dumps(
            {
                "audit_version": AUDIT_VERSION,
                "corpus_file_sha256": hashlib.sha256(corpus_path.read_bytes()).hexdigest(),
                "runs": [summarize(path.parent, corpus) for path in paths],
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
