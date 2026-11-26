from uuid import UUID

from fastapi import APIRouter, Request
from sqlalchemy.exc import SQLAlchemyError

from app.core.errors import IngestionError
from app.db.indexes import get_index_manifest
from app.schemas.indexing import SearchRequest
from app.schemas.matching import MatchingRequest, MatchingResponse
from app.services.indexing.search import encode_query, search_index
from app.services.matching.service import match_requirements

router = APIRouter(prefix="/api/v1/repository-indexes", tags=["requirement candidates"])


@router.post("/{index_id}/requirement-candidates", response_model=MatchingResponse)
def requirement_candidates(index_id: UUID, body: MatchingRequest, request: Request):
    factory = request.app.state.session_factory
    embedder = request.app.state.embedder
    settings = request.app.state.settings
    try:
        with factory() as session:
            index = get_index_manifest(session, index_id)
            if index.status == "failed":
                raise IngestionError(
                    "index_not_searchable", "A failed index cannot be searched.", 409
                )

        def retrieve(query: str):
            # Tokenization/inference run without holding a database transaction.
            vector = encode_query(index.configuration, query, embedder)
            with factory() as session:
                return search_index(session, index_id, SearchRequest(query=query, limit=20), vector)

        return match_requirements(
            body,
            index,
            retrieve,
            embedder.count_tokens,
            max_tokens=embedder.spec.max_tokens,
            min_similarity=settings.matching_min_similarity,
            max_seconds=settings.max_matching_seconds,
        )
    except SQLAlchemyError:
        raise IngestionError(
            "storage_unavailable", "Candidate search storage unavailable.", 503
        ) from None
