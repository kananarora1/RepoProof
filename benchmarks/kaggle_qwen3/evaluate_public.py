"""Source-based checks for the frozen public JD excerpts; no model-based judge."""

import re
import unicodedata

AUDIT_VERSION = "public-critical-facts-v3"


def normalized(value):
    return " ".join(unicodedata.normalize("NFKC", value).casefold().split())


def evaluate(case, manifest):
    failures = []
    checks = 0

    def check(passed, line, rule, expected):
        nonlocal checks
        checks += 1
        if not passed:
            failures.append({"line": line, "rule": rule, "expected": expected})

    requirements = manifest["requirements"]
    for label in case["labels"]:
        line = label["line"]
        matches = [row for row in requirements if any(s["line"] == line for s in row["sources"])]
        if label["kind"] == "context":
            check(not matches, line, "context_not_requirement", True)
            continue
        check(bool(matches), line, "requirement_present", True)
        # Inspect displayed requirements, not the longer citation: citations alone can hide loss.
        displayed = [normalized(row["text"]) for row in matches]
        concepts = [normalized(term) for row in matches for term in row["technical_concepts"]]
        for fact in label.get("facts", []):
            check(any(normalized(fact) in text for text in displayed), line, "retained_fact", fact)
        for term in label.get("terms", []):
            # Explicit annotation alternatives preserve the same semantic check: both
            # parts of a compound are required when the extractor lists them separately.
            alternatives = label.get("concept_groups", {}).get(term, [[term]])
            check(
                any(
                    all(
                        any(
                            re.search(rf"(?<!\w){re.escape(normalized(part))}(?!\w)", concept)
                            for concept in concepts
                        )
                        for part in group
                    )
                    for group in alternatives
                ),
                line,
                "named_concept",
                term,
            )
        for key, field in [
            ("priorities", "priority"),
            ("categories", "category"),
            ("verifiability", "verifiability"),
        ]:
            if key in label:
                check(
                    bool(matches) and all(row[field] in label[key] for row in matches),
                    line,
                    field,
                    label[key],
                )
    text = case["text"]
    # Keep the denominator fixed: emitting more rows must not earn extra easy checks.
    check(
        all(
            text[source["start_char"] : source["end_char"]] == source["quote"]
            for row in requirements
            for source in row["sources"]
        ),
        0,
        "all_source_spans_exact",
        True,
    )
    check(manifest["status"] != "failed", 0, "successful_extraction", True)
    check(manifest["coverage"]["coverage_complete"], 0, "complete_source_coverage", True)
    return {
        "audit_version": AUDIT_VERSION,
        "case": case["id"],
        "split": case["split"],
        "source_url": case["source_url"],
        "corpus_sha256": case["sha256"],
        "passed_checks": checks - len(failures),
        "total_checks": checks,
        "failures": failures,
    }
