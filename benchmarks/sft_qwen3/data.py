"""Validate human-reviewed labels and make a deterministic split by company/template."""

import hashlib
import json
import unicodedata
from pathlib import Path

from app.core.source_text import source_lines
from app.schemas.requirements import (
    CLASSIFICATION_CODES,
    CandidateExtraction,
    ExtractionRequest,
)
from app.services.requirements.prompt import build_prompt, load_model_json
from app.services.requirements.validation import validate_extraction


def canonical(text):
    return " ".join(unicodedata.normalize("NFKC", text).casefold().split())


def digest(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def compact_schema(value):
    if isinstance(value, dict):
        return {
            key: compact_schema(item)
            for key, item in value.items()
            if key not in {"title", "description", "default"}
        }
    if isinstance(value, list):
        return [compact_schema(item) for item in value]
    return value


def messages(system, user, schema):
    # Transformers has no Ollama `format` parameter. Supply the same schema as data.
    payload = {**json.loads(user), "output_schema": compact_schema(schema)}
    return [
        {"role": "system", "content": system},
        {
            "role": "user",
            "content": json.dumps(payload, ensure_ascii=False, separators=(",", ":")),
        },
    ]


def validate_row(row, reserved):
    if not isinstance(row, dict):
        raise TypeError("Each annotation record must be a JSON object")
    if row.get("reviewed") is not True or not str(row.get("reviewer", "")).strip():
        raise ValueError(
            "Provide a human-reviewed target and reviewer; raw JDs are not SFT labels"
        )
    for key in (
        "id",
        "group_id",
        "source_url",
        "license",
        "job_description",
        "text_sha256",
    ):
        if not isinstance(row.get(key), str) or not row[key].strip():
            raise ValueError(f"Missing {key}")
    if row["group_id"].startswith("NEEDS_"):
        raise ValueError("Assign the company/template group before splitting")
    text = ExtractionRequest(job_description=row["job_description"]).job_description
    if digest(text) != row["text_sha256"]:
        raise ValueError(
            "JD text changed after annotation; review it again and update its hash"
        )
    normalized = canonical(text)
    if any(canonical(item) in normalized for item in reserved):
        raise ValueError(
            "This JD overlaps a reserved benchmark source; keep it out of training"
        )
    target = row.get("target")
    if not isinstance(target, dict) or set(target) != {"requirements", "ignored"}:
        raise ValueError("target must contain requirements and ignored arrays")
    for item in target["requirements"]:
        if not isinstance(item, dict) or not {"s", "c", "p", "v", "k"} <= set(item):
            raise ValueError("Each requirement needs s,c,p,v,k and optional t")
        if set(item) - {"s", "c", "p", "v", "k", "t"}:
            raise ValueError(
                "Unexpected requirement fields; use the compact wire contract"
            )
        for key, field in (
            ("c", "category"),
            ("p", "priority"),
            ("v", "verifiability"),
        ):
            if item[key] not in CLASSIFICATION_CODES[field].values():
                raise ValueError(f"Use full enum words for {field}")
        if not isinstance(item["s"], list) or any(
            type(n) is not int for n in item["s"]
        ):
            raise ValueError("s must be a list of integer source line IDs")
    for item in target["ignored"]:
        if (
            not isinstance(item, dict)
            or set(item) != {"s", "r"}
            or type(item["s"]) is not int
        ):
            raise ValueError("Each ignored entry needs integer s and reason r")
        if item["r"] not in {"context", "uncertain", "instruction"}:
            raise ValueError("Invalid ignored reason")
    candidate = CandidateExtraction.model_validate(target)
    ignored_ids = [item.source.line for item in candidate.ignored]
    requirement_ids = {s.line for item in candidate.requirements for s in item.sources}
    if len(set(ignored_ids)) != len(ignored_ids) or requirement_ids & set(ignored_ids):
        raise ValueError(
            "Do not duplicate ignored lines or mark a whole requirement line ignored"
        )
    grounded = validate_extraction(text, candidate)
    if not grounded.coverage.coverage_complete:
        raise ValueError(
            "Every source line must be accounted for in the reviewed target"
        )
    if {"source_casing_restored", "verifiability_downgraded"} & set(grounded.warnings):
        raise ValueError(
            "Correct labels/text instead of relying on automatic repairs in gold data"
        )
    if len(grounded.requirements) != len(candidate.requirements):
        raise ValueError("Merge equivalent repeated requirements in the gold target")
    if "source_lines" in row and row["source_lines"] != [
        {"line": line.number, "text": line.text} for line in source_lines(text)
    ]:
        raise ValueError("Displayed source_lines no longer match the original JD")
    return row


def load_split(path, reserved, validation_fraction=0.2):
    if path.stat().st_size > 25_000_000:
        raise ValueError("Use a reviewed pilot file smaller than 25 MB")
    rows, ids, texts = [], set(), set()
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        try:
            row = validate_row(load_model_json(line), reserved)
            normalized = canonical(row["job_description"])
            if row["id"] in ids or normalized in texts:
                raise ValueError(
                    "Duplicate ID or description; remove duplicate examples"
                )
            ids.add(row["id"])
            texts.add(normalized)
            rows.append(row)
        except (ValueError, TypeError, KeyError) as exc:
            raise ValueError(f"Annotation record {number}: {exc}") from None
    if len(rows) < 10:
        raise ValueError(
            "Provide at least 10 reviewed examples for a setup pilot; more are needed for accuracy"
        )
    groups = sorted(
        {row["group_id"] for row in rows}, key=lambda group: digest("17:" + group)
    )
    if len(groups) < 5:
        raise ValueError(
            "Use at least five independent company/template groups for the pilot"
        )
    held_groups = set(groups[: max(1, round(len(groups) * validation_fraction))])
    train = [row for row in rows if row["group_id"] not in held_groups]
    validation = [row for row in rows if row["group_id"] in held_groups]
    if len(train) < 5 or len(validation) < 2:
        raise ValueError("Group split is too small; add independent reviewed examples")
    return train, validation


def encode_example(row, tokenizer, max_length):
    system, user, schema = build_prompt(row["job_description"])
    prefix = tokenizer.apply_chat_template(
        messages(system, user, schema),
        tokenize=True,
        add_generation_prompt=True,
        enable_thinking=False,
    )
    completion = tokenizer.encode(
        json.dumps(row["target"], ensure_ascii=False, separators=(",", ":")),
        add_special_tokens=False,
    ) + [tokenizer.eos_token_id]
    if len(prefix) + len(completion) > max_length:
        raise ValueError(
            f"{row['id']}: {len(prefix) + len(completion)} tokens exceeds {max_length}; "
            "choose a shorter reviewed pilot example or explicitly raise the budget; never truncate"
        )
    return {
        "input_ids": prefix + completion,
        "attention_mask": [1] * (len(prefix) + len(completion)),
        # -100 tells PyTorch to exclude instructions/JD tokens from the training loss.
        "labels": [-100] * len(prefix) + completion,
    }


def write_json(path, value):
    Path(path).write_text(
        json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
