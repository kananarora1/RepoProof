from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Request
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app.api.jd_input import JD_REQUEST_BODY, read_jd_request
from app.core.errors import IngestionError
from app.db.requirements import get_extraction, save_extraction
from app.schemas.requirements import ExtractionManifest, ExtractionRequest
from app.services.requirements.service import extract_requirements

router = APIRouter(prefix="/api/v1/requirement-extractions", tags=["job-description requirements"])


@router.post(
    "",
    response_model=ExtractionManifest,
    status_code=201,
    openapi_extra=JD_REQUEST_BODY,
    responses={
        415: {"description": "Unsupported media type or encoding"},
        422: {"description": "Invalid JD input"},
    },
)
def create_extraction(
    body: Annotated[ExtractionRequest, Depends(read_jd_request)], request: Request
) -> ExtractionManifest:
    factory = request.app.state.session_factory
    try:
        # Fail cheaply if storage is down. No transaction stays open during generation.
        with factory() as session:
            session.execute(text("SELECT 1"))
        result = extract_requirements(
            body.job_description, request.app.state.settings, request.app.state.requirement_provider
        )
        with factory.begin() as session:
            save_extraction(session, result)
        return result
    except SQLAlchemyError:
        raise IngestionError(
            "storage_unavailable", "Extraction could not be stored; retry later.", 503
        ) from None


@router.get("/{extraction_id}", response_model=ExtractionManifest)
def read_extraction(extraction_id: UUID, request: Request) -> ExtractionManifest:
    try:
        with request.app.state.session_factory() as session:
            return get_extraction(session, extraction_id)
    except SQLAlchemyError:
        raise IngestionError(
            "storage_unavailable", "Extraction storage is unavailable.", 503
        ) from None
