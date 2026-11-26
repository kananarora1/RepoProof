"""Convert Green's token annotations into entity SFT pairs and RepoProof review drafts.

Standard library only. No model calls, inferred gold labels, or execution of source code.
"""

import argparse
import collections
import csv
import hashlib
import json
import re
import unicodedata
import zipfile
from pathlib import Path

HERE = Path(__file__).parent
REVISION = "ca1eadd2885a277853b01f0ec96fc89094adf71e"
SOURCE_URL = "https://github.com/acp19tag/skill-extraction-dataset"
LABELS = {"Skill", "Qualification", "Experience", "Occupation", "Domain"}
ENTITY_PROMPT = (
    "Extract Skill, Qualification, Experience, Occupation and Domain spans from source_lines. "
    "Return JSON with an entities array. Each entity uses label, text, line, start_char and "
    "end_char. Copy exact spans; character offsets are zero-based and end-exclusive in the "
    "supplied text. Return an empty entities array when none are present."
)


def sha256(value):
    return hashlib.sha256(
        value.encode("utf-8") if isinstance(value, str) else value
    ).hexdigest()


def normalize(text):
    # Comparison/grouping only. The exported source is never rewritten this way.
    return " ".join(unicodedata.normalize("NFKC", text).casefold().split())


def decode_entities(tokens, tags):
    if not tokens or len(tokens) != len(tags):
        raise ValueError("Token/tag count mismatch or empty sentence")
    if any(
        not token.strip() or any(unicodedata.category(c) == "Cc" for c in token)
        for token in tokens
    ):
        raise ValueError("Blank token or embedded control character")
    text = " ".join(tokens)
    starts, cursor = [], 0
    for token in tokens:
        starts.append(cursor)
        cursor += len(token) + 1
    entities, active_label, active_start = [], None, None

    def finish(end_token):
        if active_label is not None:
            start = starts[active_start]
            end = starts[end_token - 1] + len(tokens[end_token - 1])
            entities.append(
                {
                    "label": active_label,
                    "text": text[start:end],
                    "line": 1,
                    "start_char": start,
                    "end_char": end,
                    "start_token": active_start,
                    "end_token": end_token,
                }
            )

    for index, tag in enumerate(tags):
        if tag == "O":
            finish(index)
            active_label, active_start = None, None
            continue
        if not isinstance(tag, str) or not re.fullmatch(
            r"[BI]-(Skill|Qualification|Experience|Occupation|Domain)", tag
        ):
            raise ValueError(f"Unknown BIO tag: {tag}")
        prefix, label = tag.split("-", 1)
        if prefix == "B":
            finish(index)
            active_label, active_start = label, index
        elif active_label != label:
            raise ValueError(
                "Invalid I-tag continuation; annotation was not automatically repaired"
            )
    finish(len(tokens))
    return text, entities


def read_records(path, source_split):
    records, rejected, seen = [], [], set()
    current_id, current, first_row = None, [], None

    def finish():
        if not current:
            return
        tokens, tags = [row["word"] for row in current], [row["tag"] for row in current]
        record = {
            "id": f"green:{source_split}:{current_id}",
            "source_split": source_split,
            "source_sentence_ids": [current_id],
            "text": " ".join(tokens),
            "tokens": tokens,
            "bio_tags": tags,
            "pos_tags": [row["pos"] for row in current],
            "source_references": [
                {
                    "file": path.name,
                    "sentence_id": current_id,
                    "csv_row_start": first_row,
                    "csv_row_end": first_row + len(current) - 1,
                }
            ],
        }
        try:
            record["text"], record["entities"] = decode_entities(tokens, tags)
            records.append(record)
        except ValueError as exc:
            rejected.append(
                {**record, "reason": "invalid_annotation", "detail": str(exc)}
            )

    with path.open(encoding="utf-8", newline="") as source:
        reader = csv.DictReader(source)
        if reader.fieldnames != ["sentence_id", "word", "pos", "tag"]:
            raise ValueError(f"Unexpected columns in {path.name}")
        for row_number, row in enumerate(reader, 2):
            if (
                None in row
                or any(value is None for value in row.values())
                or not row["sentence_id"]
            ):
                raise ValueError(f"Malformed CSV record {row_number} in {path.name}")
            if row["sentence_id"] != current_id:
                finish()
                if row["sentence_id"] in seen:
                    raise ValueError(
                        "Non-contiguous sentence ID; refusing to concatenate unrelated blocks"
                    )
                current_id, current, first_row = row["sentence_id"], [], row_number
                seen.add(current_id)
            current.append(row)
    finish()
    return records, rejected


def annotation_signature(record):
    # Anchor repeated identical mentions by their position, not just their string value.
    return tuple(
        (
            entity["label"],
            len(normalize(record["text"][: entity["start_char"]]))
            + bool(entity["start_char"]),
            normalize(entity["text"]),
        )
        for entity in record["entities"]
    )


def deduplicate(records):
    buckets = collections.defaultdict(list)
    for record in records:
        buckets[normalize(record["text"])].append(record)
    clean, rejected, merged = [], [], 0
    for duplicates in buckets.values():
        if len({annotation_signature(row) for row in duplicates}) != 1:
            rejected.extend(
                {**row, "reason": "conflicting_duplicate_annotations"}
                for row in duplicates
            )
            continue
        first = dict(duplicates[0])
        first["source_sentence_ids"] = [
            sid for row in duplicates for sid in row["source_sentence_ids"]
        ]
        first["source_references"] = [
            ref for row in duplicates for ref in row["source_references"]
        ]
        clean.append(first)
        merged += len(duplicates) - 1
    return clean, rejected, merged


def template_groups(records):
    """Connect numeric templates and sentences sharing >=90% of their word 4-grams."""
    parents = list(range(len(records)))

    def find(index):
        while parents[index] != index:
            parents[index] = parents[parents[index]]
            index = parents[index]
        return index

    def union(left, right):
        parents[find(left)] = find(right)

    templates, postings, shingles = {}, collections.defaultdict(list), []
    for index, record in enumerate(records):
        text = normalize(record["text"])
        template = re.sub(r"\d+(?:\.\d+)?", "<number>", text)
        if template in templates:
            union(index, templates[template])
        templates[template] = index
        words = text.split()
        grams = (
            {tuple(words[n : n + 4]) for n in range(len(words) - 3)}
            if len(words) >= 4
            else {tuple(words)}
        )
        shared = collections.Counter(
            previous for gram in grams for previous in postings[gram]
        )
        for previous, intersection in shared.items():
            total = len(grams) + len(shingles[previous]) - intersection
            if intersection * 100 >= total * 90:
                union(index, previous)
        shingles.append(grams)
        for gram in grams:
            postings[gram].append(index)
    members = collections.defaultdict(list)
    for index in range(len(records)):
        members[find(index)].append(index)
    group_ids = {}
    for indices in members.values():
        group = "green:text-group:" + min(
            sha256(normalize(records[n]["text"])) for n in indices
        )
        group_ids.update({index: group for index in indices})
    return group_ids


def entity_pair(record, split, group_id):
    target = {
        "entities": [
            {
                key: value
                for key, value in span.items()
                if key not in {"start_token", "end_token"}
            }
            for span in record["entities"]
        ]
    }
    return {
        **record,
        "split": split,
        "group_id": group_id,
        "source_dataset": "Green2022",
        "source_revision": REVISION,
        "source_url": SOURCE_URL,
        "license": "CC BY 4.0",
        "text_sha256": sha256(record["text"]),
        "text_basis": (
            "Source tokens joined by one space; "
            "original document spacing/offsets unavailable"
        ),
        "annotation_provenance": (
            "Source-provided preprocessed labels derived from human annotations"
        ),
        "task": "auxiliary_entity_extraction",
        "repoproof_contract_ready": False,
        "messages": [
            {"role": "system", "content": ENTITY_PROMPT},
            {
                "role": "user",
                "content": json.dumps(
                    {"source_lines": [{"line": 1, "text": record["text"]}]},
                    ensure_ascii=False,
                ),
            },
            {"role": "assistant", "content": json.dumps(target, ensure_ascii=False)},
        ],
    }


def review_draft(pair):
    concepts = list(
        dict.fromkeys(
            span["text"] for span in pair["entities"] if span["label"] == "Skill"
        )
    )
    labels = sorted({span["label"] for span in pair["entities"]})
    return {
        "id": pair["id"],
        "group_id": pair["group_id"],
        "split": pair["split"],
        "source_url": SOURCE_URL,
        "source_revision": REVISION,
        "license": "CC BY 4.0",
        "job_description": pair["text"],
        "text_sha256": pair["text_sha256"],
        "source_lines": [{"line": 1, "text": pair["text"]}],
        "source_entities": pair["entities"],
        "source_references": pair["source_references"],
        "reviewed": False,
        "reviewer": "",
        "annotation_status": "needs_repoproof_review",
        # Retain the full sentence, including untagged qualifiers/negations. O is not context.
        "target": {
            "requirements": [
                {"s": [1], "c": None, "p": None, "v": None, "k": concepts}
            ],
            "ignored": [],
        },
        "review_required": [
            "requirement_or_context",
            "category",
            "priority",
            "verifiability",
            "named_concepts",
            "AND_OR_grouping",
        ],
        "source_entity_labels": labels,
        "missing_context": "Sentence-level source has no original document/section identifiers",
        "technical_terms_need_review": len(concepts) > 20
        or any(len(term) > 100 for term in concepts),
    }


def make_dataset(
    answers, test_records, reserved_fingerprints=(), invalid_test_records=()
):
    candidates, conflicts, merged_train = deduplicate(answers)
    clean_test, test_conflicts, merged_test = deduplicate(test_records)
    # All upstream test texts reserve their family, even if test labels conflict.
    all_rows = candidates + test_records + list(invalid_test_records)
    groups = template_groups(all_rows)
    held_groups = {groups[index] for index in range(len(candidates), len(all_rows))}
    benchmark_groups = {
        groups[index]
        for index, row in enumerate(all_rows)
        if sha256(normalize(row["text"])) in reserved_fingerprints
    }
    quarantine, eligible = list(conflicts) + list(test_conflicts), []
    for index, row in enumerate(candidates):
        if groups[index] in held_groups:
            quarantine.append(
                {**row, "reason": "upstream_test_overlap", "group_id": groups[index]}
            )
        elif groups[index] in benchmark_groups:
            quarantine.append({**row, "reason": "repoproof_benchmark_overlap"})
        else:
            eligible.append((row, groups[index]))
    ordered_groups = sorted(
        {group for _, group in eligible}, key=lambda group: sha256("17:" + group)
    )
    validation_count = (
        max(1, round(len(ordered_groups) * 0.1)) if len(ordered_groups) > 1 else 0
    )
    validation_groups = set(ordered_groups[:validation_count])
    splits = {"train": [], "validation": [], "test": []}
    for row, group in eligible:
        split = "validation" if group in validation_groups else "train"
        splits[split].append(entity_pair(row, split, group))
    test_groups_by_text = {
        normalize(row["text"]): groups[index + len(candidates)]
        for index, row in enumerate(test_records)
    }
    splits["test"] = [
        entity_pair(row, "test", test_groups_by_text[normalize(row["text"])])
        for row in clean_test
    ]
    for rows in splits.values():
        rows.sort(key=lambda row: row["id"])
    return (
        splits,
        quarantine,
        {
            "merged_answer_duplicates": merged_train,
            "merged_test_duplicates": merged_test,
        },
    )


def write_jsonl(path, records):
    path.write_text(
        "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in records),
        encoding="utf-8",
    )


def convert(source, destination, reserved_file):
    if destination.exists() and any(destination.iterdir()):
        raise ValueError(
            "Output directory is not empty; use a fresh version to preserve earlier datasets"
        )
    expected = json.loads((HERE / "source_manifest.json").read_text())
    if expected["revision"] != REVISION:
        raise ValueError("Source revision changed")
    for item in expected["files"]:
        path = source / item["path"]
        if (
            path.stat().st_size != item["bytes"]
            or sha256(path.read_bytes()) != item["sha256"]
        ):
            raise ValueError(
                f"Pinned source failed checksum verification: {item['path']}"
            )
    reserved = json.loads(reserved_file.read_text())
    fingerprints = set(reserved["fingerprints"])
    answers, bad_answers = read_records(
        source / "preprocessed_data/df_answers.csv", "answers"
    )
    tests, bad_tests = read_records(
        source / "preprocessed_data/df_testset.csv", "testset"
    )
    splits, quarantine, counts = make_dataset(answers, tests, fingerprints, bad_tests)
    quarantine += bad_answers + bad_tests
    accounted = sum(
        len(row["source_references"]) for rows in splits.values() for row in rows
    )
    accounted += sum(len(row["source_references"]) for row in quarantine)
    if accounted != len(answers) + len(tests) + len(bad_answers) + len(bad_tests):
        raise RuntimeError("Source sentence accounting failed")
    destination.mkdir(parents=True, exist_ok=True)
    for split, rows in splits.items():
        write_jsonl(destination / f"entity_sft_{split}.jsonl", rows)
        write_jsonl(
            destination / f"repoproof_review_{split}.jsonl",
            [review_draft(row) for row in rows],
        )
    write_jsonl(destination / "quarantine.jsonl", quarantine)
    (destination / "LICENSE.source.txt").write_bytes((source / "LICENSE").read_bytes())
    (destination / "source_manifest.json").write_bytes(
        (HERE / "source_manifest.json").read_bytes()
    )
    (destination / "reserved_fingerprints.json").write_bytes(reserved_file.read_bytes())
    (destination / "README.md").write_bytes((HERE / "dataset_README.md").read_bytes())
    manifest = {
        "dataset_version": "green-repoproof-v1",
        "source_revision": REVISION,
        "source_url": SOURCE_URL,
        "source_listed_license": "CC BY 4.0",
        "input_sentences": {
            "answers": len(answers) + len(bad_answers),
            "testset": len(tests) + len(bad_tests),
        },
        "entity_sft_examples": {split: len(rows) for split, rows in splits.items()},
        "source_entity_counts": {
            split: dict(
                collections.Counter(
                    span["label"] for row in rows for span in row["entities"]
                )
            )
            for split, rows in splits.items()
        },
        "no_entity_examples": {
            split: sum(not row["entities"] for row in rows)
            for split, rows in splits.items()
        },
        "quarantined": len(quarantine),
        "quarantine_reasons": dict(
            collections.Counter(row["reason"] for row in quarantine)
        ),
        **counts,
        "split_seed": 17,
        "validation_fraction_by_group": 0.1,
        "grouping": (
            "Normalized duplicates, numeric templates and "
            ">=90% Jaccard word-4gram components"
        ),
        "grouping_limit": (
            "Original document/company IDs are unavailable; "
            "company independence is not established"
        ),
        "offset_basis": (
            "Unicode codepoints, zero-based, end-exclusive, "
            "relative to reconstructed space-joined source"
        ),
        "o_tag_policy": "No annotated entity; never inferred to mean ignored context",
        "label_policy": (
            "Entity targets preserve source-preprocessed labels; "
            "unknown RepoProof fields remain null and unreviewed"
        ),
        "full_contract_reviewed_records": 0,
        "source_records_accounted": accounted,
        "reserved_fingerprint_file_sha256": sha256(reserved_file.read_bytes()),
        "converter_sha256": sha256(Path(__file__).read_bytes()),
        "files": {
            path.name: {
                "sha256": sha256(path.read_bytes()),
                "bytes": path.stat().st_size,
            }
            for path in sorted(destination.iterdir())
            if path.is_file()
        },
    }
    (destination / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    archive = destination.with_suffix(".zip")
    with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED) as output:
        for path in sorted(destination.iterdir()):
            info = zipfile.ZipInfo(path.name, date_time=(1980, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            output.writestr(info, path.read_bytes())
    return manifest, archive


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--source", type=Path, default=HERE.parent / "green_source" / REVISION
    )
    parser.add_argument(
        "--output", type=Path, default=HERE / "output/green_repoproof_v1"
    )
    parser.add_argument(
        "--reserved", type=Path, default=HERE / "reserved_fingerprints.json"
    )
    args = parser.parse_args()
    report, archive = convert(args.source, args.output, args.reserved)
    print(
        json.dumps(
            {
                "examples": report["entity_sft_examples"],
                "quarantined": report["quarantined"],
                "archive": str(archive),
            }
        )
    )
