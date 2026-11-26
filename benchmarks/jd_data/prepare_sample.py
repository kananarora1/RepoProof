"""Create an unlabeled, reproducible JD inspection sample from Kaggle postings.csv."""

import argparse
import csv
import hashlib
import io
import json
import random
import unicodedata
import zipfile
from pathlib import Path

SOURCE_URL = "https://www.kaggle.com/datasets/arshkon/linkedin-job-postings"
DOWNLOAD_URL = (
    "https://www.kaggle.com/api/v1/datasets/download/"
    "arshkon/linkedin-job-postings/postings.csv?datasetVersionNumber=13"
)


def prepare(archive, output, count=1000, seed=17):
    if not 1 <= count <= 10_000:
        raise ValueError("Choose between 1 and 10,000 inspection records")
    rng = random.Random(seed)
    seen, sample = set(), []
    stats = {"rows_read": 0, "blank_descriptions": 0, "malformed_rows": 0, "duplicates": 0}
    csv.field_size_limit(1_000_000)
    with zipfile.ZipFile(archive) as source:
        info = source.getinfo("postings.csv")
        if info.file_size > 600 * 1024 * 1024:
            raise ValueError("Unexpected postings file size")
        # Read a named member directly; never extract paths supplied by an archive.
        with (
            source.open(info) as binary,
            io.TextIOWrapper(binary, encoding="utf-8", newline="") as text,
        ):
            reader = csv.DictReader(text)
            if not {"job_id", "title", "description", "company_id"} <= set(reader.fieldnames or []):
                raise ValueError("The source columns changed")
            for row_number, row in enumerate(reader, start=2):
                stats["rows_read"] += 1
                if None in row or any(value is None for value in row.values()):
                    stats["malformed_rows"] += 1
                    continue
                description = row["description"]
                if not description.strip():
                    stats["blank_descriptions"] += 1
                    continue
                key = " ".join(unicodedata.normalize("NFKC", description).casefold().split())
                key_hash = hashlib.sha256(key.encode()).hexdigest()
                if key_hash in seen:
                    stats["duplicates"] += 1
                    continue
                seen.add(key_hash)
                record = {
                    "source": "arshkon/linkedin-job-postings",
                    "source_version": 13,
                    "source_csv_row": row_number,
                    "source_url": SOURCE_URL,
                    "job_id": row["job_id"],
                    "company_id": row["company_id"],
                    "company_name": row.get("company_name", ""),
                    "title": row["title"],
                    "job_description": description,
                    "text_sha256": hashlib.sha256(description.encode()).hexdigest(),
                    "annotation_status": "unlabeled",
                    "within_current_input_limits": (
                        len(description) <= 8000
                        and len(description.encode()) <= 24_000
                        and sum(bool(line.strip()) for line in description.splitlines()) <= 128
                    ),
                }
                # Reservoir sampling gives each unique JD equal inclusion probability.
                index = len(sample) if len(sample) < count else rng.randrange(len(seen))
                if index < count:
                    if len(sample) < count:
                        sample.append(record)
                    else:
                        sample[index] = record
    sample.sort(key=lambda record: record["source_csv_row"])
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in sample))
    digest = hashlib.sha256()
    with archive.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    manifest = {
        "source_url": SOURCE_URL,
        "download_url": DOWNLOAD_URL,
        "publisher_listed_license": "CC BY-SA 4.0",
        "source_version": 13,
        "archive_sha256": digest.hexdigest(),
        "seed": seed,
        **stats,
        "unique_descriptions": len(seen),
        "sample_size": len(sample),
        "sample_sha256": hashlib.sha256(output.read_bytes()).hexdigest(),
        "unique_companies": len({row["company_id"] for row in sample if row["company_id"]}),
        "sample_without_company_id": sum(not row["company_id"] for row in sample),
        "within_current_input_limits": sum(row["within_current_input_limits"] for row in sample),
        "purpose": "Inspection and future annotation; no training labels or split assigned.",
        "text_policy": "Preserve decoded CSV text exactly; never truncate or rewrite JD content.",
    }
    output.with_suffix(".manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    return manifest


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--count", type=int, default=1000)
    parser.add_argument("--seed", type=int, default=17)
    args = parser.parse_args()
    print(json.dumps(prepare(args.archive, args.output, args.count, args.seed), indent=2))
