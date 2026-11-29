from time import monotonic
from uuid import UUID

from fastapi import APIRouter, Request
from pydantic import ValidationError
from sqlalchemy.exc import SQLAlchemyError

from app.core.errors import IngestionError
from app.db.assessments import get_assessment, save_assessment, verify_retrieval
from app.schemas.assessment import AssessmentManifest, AssessmentRequest
from app.services.assessment.service import assess_candidates
from app.services.assessment.validation import AssessmentValidationError
from app.services.matching.index import retrieve_for_requirements

router = APIRouter(prefix="/api/v1", tags=["evidence assessment"])


@router.post(
    "/repository-indexes/{index_id}/evidence-assessments",
    response_model=AssessmentManifest,
    status_code=201,
)
def create_assessment(index_id: UUID, body: AssessmentRequest, request: Request):
    state = request.app.state
    deadline = monotonic() + state.settings.assessment_timeout_seconds
    try:
        _, retrieval = retrieve_for_requirements(
            index_id,
            body,
            state.session_factory,
            state.embedder,
            state.settings,
            deadline=deadline,
        )
        with state.session_factory() as session:
            repository_url = verify_retrieval(session, retrieval)
        result = assess_candidates(
            retrieval, repository_url, state.settings, state.assessment_provider, deadline=deadline
        )
        with state.session_factory.begin() as session:
            save_assessment(session, result)
        return result
    except SQLAlchemyError:
        raise IngestionError(
            "storage_unavailable", "Evidence assessment storage unavailable.", 503
        ) from None
    except (AssessmentValidationError, ValidationError):
        raise IngestionError("assessment_integrity", "Assessment failed validation.", 409) from None


@router.get("/evidence-assessments/{run_id}", response_model=AssessmentManifest)
def read_assessment(run_id: UUID, request: Request):
    try:
        with request.app.state.session_factory() as session:
            return get_assessment(session, run_id)
    except SQLAlchemyError:
        raise IngestionError(
            "storage_unavailable", "Evidence assessment storage unavailable.", 503
        ) from None
    except (AssessmentValidationError, ValidationError):
        raise IngestionError(
            "assessment_integrity", "Stored assessment failed validation.", 409
        ) from None
