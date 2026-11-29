from time import monotonic
from uuid import UUID

from app.core.errors import IngestionError
from app.db.indexes import get_index_manifest
from app.schemas.indexing import SearchRequest
from app.services.indexing.search import encode_query, search_index
from app.services.matching.service import match_requirements


def retrieve_for_requirements(index_id: UUID, body, factory, embedder, settings, *, deadline=None):
    with factory() as session:
        index = get_index_manifest(session, index_id)
        if index.status == "failed":
            raise IngestionError("index_not_searchable", "A failed index cannot be searched.", 409)

    def retrieve(query: str):
        vector = encode_query(index.configuration, query, embedder)
        with factory() as session:
            return search_index(session, index_id, SearchRequest(query=query, limit=20), vector)

    budget = settings.max_matching_seconds
    if deadline is not None:
        budget = min(budget, max(0, deadline - monotonic()))
    return index, match_requirements(
        body,
        index,
        retrieve,
        embedder.count_tokens,
        max_tokens=embedder.spec.max_tokens,
        min_similarity=settings.matching_min_similarity,
        max_seconds=budget,
    )
