from uuid import UUID

from fastapi import APIRouter, Request
from sqlalchemy.exc import SQLAlchemyError

from app.core.errors import IngestionError
from app.schemas.matching import MatchingRequest, MatchingResponse
from app.services.matching.index import retrieve_for_requirements

router = APIRouter(prefix="/api/v1/repository-indexes", tags=["requirement candidates"])


@router.post("/{index_id}/requirement-candidates", response_model=MatchingResponse)
def requirement_candidates(index_id: UUID, body: MatchingRequest, request: Request):
    factory = request.app.state.session_factory
    embedder = request.app.state.embedder
    settings = request.app.state.settings
    try:
        _, result = retrieve_for_requirements(index_id, body, factory, embedder, settings)
        return result
    except SQLAlchemyError:
        raise IngestionError(
            "storage_unavailable", "Candidate search storage unavailable.", 503
        ) from None
