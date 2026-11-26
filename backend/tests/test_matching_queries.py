from uuid import uuid4

import pytest
from pydantic import ValidationError

from app.schemas.matching import MatchingRequest, SuppliedRequirement
from app.services.matching.queries import QueryBudgetError, plan_queries


def requirement(text="Must use C++ or Rust without a cloud service.", **changes):
    return SuppliedRequirement(
        requirement_id=uuid4(),
        text=text,
        category="technical",
        verifiability="potentially_verifiable",
        **changes,
    )


def tokens(text):
    return len(text.split()) + 2


def test_full_requirement_keeps_negation_alternatives_and_original_text():
    item = requirement(technical_concepts=["C++", "Rust"])
    assert plan_queries(item, tokens, 256) == [item.text, "C++ Rust"]
    assert item.text == "Must use C++ or Rust without a cloud service."


@pytest.mark.parametrize(
    "text", ["未知言語の処理を実装する。" * 30, "abc/xy+🦀" * 110, "word " * 250]
)
def test_source_windows_cover_all_nonwhitespace_without_truncation(text):
    item = requirement(text)
    result = plan_queries(item, tokens, 256)
    assert len(result) <= 4
    assert all(0 < len(q) <= 500 for q in result)
    assert "".join("".join(q.split()) for q in result) == "".join(text.split())


def test_token_aware_windows_work_for_scripts_without_spaces():
    item = requirement("界" * 500)
    result = plan_queries(item, lambda s: len(s) + 2, 256)
    assert "".join(result) == item.text
    assert all(len(q) + 2 <= 256 for q in result)


def test_exhausted_token_or_query_budget_is_explicit():
    with pytest.raises(QueryBudgetError):
        plan_queries(requirement("界" * 1500), lambda s: len(s) + 2, 256)
    with pytest.raises(QueryBudgetError):
        plan_queries(requirement(), lambda _: 999, 256)


def test_optional_concept_query_never_replaces_full_text_or_exceeds_budget():
    text = "WidgetΛ " * 180
    item = requirement(text, technical_concepts=["WidgetΛ"])
    result = plan_queries(item, tokens, 256)
    assert len(result) <= 4
    assert "".join("".join(q.split()) for q in result[:3]) == "".join(text.split())


@pytest.mark.parametrize("text", [" ", "***", "\x07invalid", "\0bad", "x" * 2001])
def test_invalid_requirement_text_is_rejected(text):
    with pytest.raises(ValidationError):
        requirement(text)


def test_request_rejects_invented_concepts_duplicate_ids_and_bool_limits():
    with pytest.raises(ValidationError):
        requirement(technical_concepts=["InventedPlatform"])
    item = requirement()
    for payload in (
        {"requirements": []},
        {"requirements": [item, item]},
        {"requirements": [item], "limit_per_requirement": True},
        {"requirements": [item], "extra": 1},
    ):
        with pytest.raises(ValidationError):
            MatchingRequest.model_validate(payload)
    assert MatchingRequest.model_validate({"requirements": [item.model_dump(mode="json")]})
