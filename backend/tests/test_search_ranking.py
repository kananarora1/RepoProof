from uuid import uuid4

from app.services.indexing.lexical import identifier_terms, lexical_query
from app.services.indexing.search import FusedRank, fuse_ranks, select_diverse


def test_rrf_combines_rankings_and_deduplicates_each_channel():
    a, b, c = uuid4(), uuid4(), uuid4()
    fused = {item.chunk_id: item for item in fuse_ranks([a, a, b], [c, b])}
    assert len(fused) == 3
    assert fused[a].score == 1 / 61
    assert fused[b].score == 2 / 62
    assert fused[b].lexical_rank == 2
    assert fused[b].semantic_rank == 2
    assert fused[c].lexical_rank is None
    assert fuse_ranks([], []) == []


def test_identifiers_expand_without_language_specific_technology_lists():
    terms = identifier_terms("getHTTPResponse cache_key routes/users 日本語")
    assert {
        "gethttpresponse",
        "get",
        "http",
        "response",
        "cache_key",
        "cache",
        "key",
        "日本語",
    } <= set(terms)
    assert lexical_query("OR 'DROP TABLE x; --") == '"or" OR "drop" OR "table" OR "x"'
    assert lexical_query("***") == ""


def test_file_diversity_prevents_one_file_from_consuming_all_result_slots():
    ids = [uuid4() for _ in range(7)]
    ranked = [FusedRank(id, score=1 / (i + 1)) for i, id in enumerate(ids)]
    paths = {id: ("README" if i < 5 else "source.xyz") for i, id in enumerate(ids)}
    selected = select_diverse(ranked, paths, 3)
    assert [hit.chunk_id for hit in selected] == ids[:2] + [ids[5]]
    single_file = {id: "only_file" for id in ids}
    assert len(select_diverse(ranked, single_file, 5)) == 5
