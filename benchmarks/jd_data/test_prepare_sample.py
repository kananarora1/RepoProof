import csv
import hashlib
import importlib.util
import io
import json
import zipfile
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location(
    "prepare_sample", Path(__file__).with_name("prepare_sample.py")
)
sampler = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sampler)


def archive(tmp_path, descriptions):
    data = io.StringIO(newline="")
    writer = csv.DictWriter(data, fieldnames=["job_id", "title", "description", "company_id"])
    writer.writeheader()
    for index, description in enumerate(descriptions):
        writer.writerow(
            {
                "job_id": str(index),
                "title": "Example role",
                "description": description,
                "company_id": "company" if index == 0 else "",
            }
        )
    path = tmp_path / "source.zip"
    with zipfile.ZipFile(path, "w") as source:
        source.writestr("postings.csv", data.getvalue().encode())
    return path


def test_inspection_preserves_constraints_unicode_and_original_line_endings(tmp_path):
    text = 'Must use C++ or C#.\r\n3+ years; "preferred" work.\tÉquipe.'
    long_text = "x" * 8001
    source = archive(tmp_path, [text, " ".join(text.swapcase().split()), long_text, " "])
    output = tmp_path / "sample.jsonl"
    report = sampler.prepare(source, output, count=10)
    rows = [json.loads(line) for line in output.read_text().splitlines()]
    assert [row["job_description"] for row in rows] == [text, long_text]
    assert rows[0]["text_sha256"] == hashlib.sha256(text.encode()).hexdigest()
    assert all(row["annotation_status"] == "unlabeled" for row in rows)
    assert rows[1]["within_current_input_limits"] is False
    assert report["duplicates"] == 1 and report["blank_descriptions"] == 1
    assert report["unique_companies"] == 1 and report["sample_without_company_id"] == 1


def test_sample_is_reproducible_and_its_manifest_identifies_the_source(tmp_path):
    source = archive(tmp_path, [f"Requirement number {i}." for i in range(30)])
    first, second = tmp_path / "one.jsonl", tmp_path / "two.jsonl"
    report = sampler.prepare(source, first, count=5, seed=17)
    assert sampler.prepare(source, second, count=5, seed=17) == report
    assert first.read_bytes() == second.read_bytes()
    assert report["archive_sha256"] == hashlib.sha256(source.read_bytes()).hexdigest()
    assert report["sample_sha256"] == hashlib.sha256(first.read_bytes()).hexdigest()


def test_changed_source_contract_fails_before_creating_training_candidates(tmp_path):
    source = tmp_path / "changed.zip"
    with zipfile.ZipFile(source, "w") as data:
        data.writestr("postings.csv", "unexpected\nvalue\n")
    output = tmp_path / "sample.jsonl"
    with pytest.raises(ValueError, match="source columns changed"):
        sampler.prepare(source, output)
    assert not output.exists()
