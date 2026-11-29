from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Header, Request, Response
from pydantic import ValidationError
from sqlalchemy.exc import SQLAlchemyError

from app.core.errors import IngestionError
from app.db.analyses import get_analysis, submit_analysis
from app.db.analysis_lifecycle import delete_analysis, retry_analysis
from app.db.reports import get_report
from app.schemas.analyses import AnalysisState, AnalysisSubmission, RetryRequest
from app.schemas.reports import AnalysisReport
from app.services.assessment.validation import AssessmentValidationError

router = APIRouter(prefix="/api/v1/analyses", tags=["analysis jobs"])
IdempotencyKey = Annotated[
    str | None, Header(max_length=128, pattern=r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$")
]


@router.post("", response_model=AnalysisState, status_code=202)
def create_analysis(
    body: AnalysisSubmission,
    request: Request,
    response: Response,
    idempotency_key: IdempotencyKey = None,
) -> AnalysisState:
    try:
        with request.app.state.session_factory.begin() as session:
            result = submit_analysis(session, body, request.app.state.settings, idempotency_key)
    except SQLAlchemyError:
        raise IngestionError(
            "storage_unavailable", "Analysis queue is unavailable; retry later.", 503
        ) from None
    response.headers["Location"] = f"/api/v1/analyses/{result.analysis_id}"
    return result


@router.get("/{analysis_id}", response_model=AnalysisState)
def read_analysis(analysis_id: UUID, request: Request) -> AnalysisState:
    try:
        with request.app.state.session_factory() as session:
            return get_analysis(session, analysis_id)
    except SQLAlchemyError:
        raise IngestionError(
            "storage_unavailable", "Analysis status is unavailable; retry later.", 503
        ) from None


@router.get("/{analysis_id}/report", response_model=AnalysisReport)
def read_report(analysis_id: UUID, request: Request):
    try:
        with request.app.state.session_factory() as session:
            return get_report(session, analysis_id)
    except SQLAlchemyError:
        raise IngestionError("storage_unavailable", "Report storage is unavailable.", 503) from None
    except (ValidationError, AssessmentValidationError, ValueError):
        raise IngestionError(
            "report_integrity", "Stored report failed verification.", 409
        ) from None


@router.post("/{analysis_id}/retry", response_model=AnalysisState, status_code=202)
def retry(
    analysis_id: UUID,
    request: Request,
    response: Response,
    body: RetryRequest | None = None,
    idempotency_key: IdempotencyKey = None,
):
    try:
        with request.app.state.session_factory.begin() as session:
            result = retry_analysis(
                session, analysis_id, request.app.state.settings, idempotency_key
            )
    except SQLAlchemyError:
        raise IngestionError("storage_unavailable", "Analysis retry is unavailable.", 503) from None
    response.headers["Location"] = f"/api/v1/analyses/{result.analysis_id}"
    return result


@router.delete("/{analysis_id}", status_code=204)
def remove(analysis_id: UUID, request: Request):
    try:
        with request.app.state.session_factory.begin() as session:
            delete_analysis(session, analysis_id)
    except SQLAlchemyError:
        raise IngestionError(
            "storage_unavailable", "Analysis deletion is unavailable.", 503
        ) from None
    return Response(status_code=204)
