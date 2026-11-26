import csv
import importlib.util
import json
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location(
    "green_conversion", Path(__file__).with_name("convert.py")
)
converter = importlib.util.module_from_spec(spec)
spec.loader.exec_module(converter)


def record(identifier, tokens, tags, split="answers"):
    text, entities = converter.decode_entities(tokens, tags)
    return {
        "id": f"{split}:{identifier}",
        "source_split": split,
        "source_sentence_ids": [str(identifier)],
        "source_references": [{"sentence_id": str(identifier)}],
        "text": text,
        "tokens": tokens,
        "bio_tags": tags,
        "entities": entities,
    }


def test_bio_decoding_preserves_symbols_unicode_adjacent_spans_and_exact_offsets():
    tokens = ["Must", "use", "C++", "or", "C#", ".NET", "équipe", "."]
    tags = ["O", "O", "B-Skill", "O", "B-Skill", "B-Skill", "B-Domain", "O"]
    text, entities = converter.decode_entities(tokens, tags)
    assert [span["text"] for span in entities] == ["C++", "C#", ".NET", "équipe"]
    assert text == "Must use C++ or C# .NET équipe ."
    assert all(
        text[span["start_char"] : span["end_char"]] == span["text"] for span in entities
    )
    assert entities[-1]["start_token"] == 6 and entities[-1]["end_token"] == 7


@pytest.mark.parametrize(
    "tags", [["I-Skill"], ["B-Unknown"], ["B-Skill", "I-Experience"]]
)
def test_invalid_bio_is_not_silently_repaired(tags):
    with pytest.raises(ValueError):
        converter.decode_entities(["word"] * len(tags), tags)


def test_reading_quarantines_bad_sentence_and_keeps_other_labels(tmp_path):
    path = tmp_path / "input.csv"
    with path.open("w", newline="") as source:
        writer = csv.writer(source)
        writer.writerows(
            [
                ["sentence_id", "word", "pos", "tag"],
                ["1", "SQL", "NN", "I-Skill"],
                ["2", "Go", "NN", "B-Skill"],
            ]
        )
    good, bad = converter.read_records(path, "answers")
    assert [row["id"] for row in good] == ["green:answers:2"]
    assert bad[0]["reason"] == "invalid_annotation" and bad[0]["bio_tags"] == [
        "I-Skill"
    ]
    with path.open("a") as source:
        source.write("1,Rust,NN,B-Skill\n")
    with pytest.raises(ValueError, match="Non-contiguous"):
        converter.read_records(path, "answers")


def test_duplicate_conflicts_anchor_identical_mentions_to_their_position():
    first = record(1, ["SQL", "or", "SQL"], ["B-Skill", "O", "O"])
    second = record(2, ["SQL", "or", "SQL"], ["O", "O", "B-Skill"])
    clean, rejected, merged = converter.deduplicate([first, second])
    assert not clean and len(rejected) == 2 and merged == 0
    third = record(3, ["SQL", "or", "SQL"], ["B-Skill", "O", "O"])
    clean, rejected, merged = converter.deduplicate([first, third])
    assert (
        not rejected and merged == 1 and clean[0]["source_sentence_ids"] == ["1", "3"]
    )


def test_test_templates_and_benchmark_families_are_excluded_before_splitting():
    def duration(identifier, years, split="answers"):
        words = f"Need {years} years of relevant experience .".split()
        return record(identifier, words, ["O"] * len(words), split)

    answers = [duration(1, 3), duration(2, 7), record(3, ["SQL"], ["B-Skill"])]
    test = [duration(1, 5, "testset")]
    fingerprints = {converter.sha256(converter.normalize("SQL"))}
    splits, rejected, _ = converter.make_dataset(answers, test, fingerprints)
    assert not splits["train"] and not splits["validation"] and len(splits["test"]) == 1
    assert sorted(row["reason"] for row in rejected) == [
        "repoproof_benchmark_overlap",
        "upstream_test_overlap",
        "upstream_test_overlap",
    ]
    assert splits["test"][0]["source_split"] == "testset"


def test_o_tags_do_not_become_ignored_context_or_invented_gold_fields():
    row = record(1, ["Plan", "and", "prioritise", "your", "work", "."], ["O"] * 6)
    pair = converter.entity_pair(row, "train", "group")
    assert json.loads(pair["messages"][-1]["content"]) == {"entities": []}
    draft = converter.review_draft(pair)
    assert (
        draft["target"]["ignored"] == [] and len(draft["target"]["requirements"]) == 1
    )
    assert draft["target"]["requirements"][0]["p"] is None
    assert draft["target"]["requirements"][0]["v"] is None and not draft["reviewed"]


def test_number_and_near_duplicate_groups_stay_together_with_reproducible_splits():
    answers = [
        record(index, [f"unique{chr(65 + index)}"], ["B-Skill"]) for index in range(20)
    ]
    words = [f"token{n}" for n in range(60)]
    answers += [
        record(30, words, ["O"] * len(words)),
        record(31, words + ["extra"], ["O"] * (len(words) + 1)),
    ]
    first, rejected, _ = converter.make_dataset(answers, [])
    second, _, _ = converter.make_dataset(list(reversed(answers)), [])
    assert not rejected
    assert {split: [row["id"] for row in rows] for split, rows in first.items()} == {
        split: [row["id"] for row in rows] for split, rows in second.items()
    }
    memberships = {row["id"]: split for split, rows in first.items() for row in rows}
    assert memberships["answers:30"] == memberships["answers:31"]
    assert not {r["group_id"] for r in first["train"]} & {
        r["group_id"] for r in first["validation"]
    }
