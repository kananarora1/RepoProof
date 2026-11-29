from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import IngestionError
from app.db.models import JobRequirement, RequirementExtraction
from app.schemas.requirements import ExtractionManifest, Requirement


def save_extraction(
    session: Session, result: ExtractionManifest, *, analysis_id: UUID | None = None
) -> None:
    session.add(
        RequirementExtraction(
            analysis_id=analysis_id,
            id=result.extraction_id,
            job_description=result.job_description,
            jd_hash=result.jd_hash,
            status=result.status,
            configuration=result.configuration,
            model_metadata=result.model_metadata,
            coverage_metadata=result.coverage.model_dump(mode="json"),
            ignored=[item.model_dump(mode="json") for item in result.ignored],
            warnings=result.warnings,
            error_code=result.error["code"] if result.error else None,
            error_message=result.error["message"] if result.error else None,
            created_at=result.created_at,
        )
    )
    session.flush()
    for item in result.requirements:
        session.add(
            JobRequirement(
                id=item.requirement_id,
                extraction_id=result.extraction_id,
                position=item.position,
                text=item.text,
                category=item.category,
                priority=item.priority,
                verifiability=item.verifiability,
                technical_concepts=item.technical_concepts,
                sources=[source.model_dump(mode="json") for source in item.sources],
            )
        )
    session.flush()


def get_extraction(session: Session, extraction_id: UUID) -> ExtractionManifest:
    extraction = session.get(RequirementExtraction, extraction_id)
    if extraction is None:
        raise IngestionError("extraction_not_found", "Requirement extraction not found.", 404)
    items = session.scalars(
        select(JobRequirement)
        .where(JobRequirement.extraction_id == extraction_id)
        .order_by(JobRequirement.position)
    ).all()
    return ExtractionManifest(
        extraction_id=extraction.id,
        job_description=extraction.job_description,
        jd_hash=extraction.jd_hash,
        status=extraction.status,
        created_at=extraction.created_at,
        configuration=extraction.configuration,
        model_metadata=extraction.model_metadata,
        coverage=extraction.coverage_metadata,
        ignored=extraction.ignored,
        warnings=extraction.warnings,
        error={"code": extraction.error_code, "message": extraction.error_message}
        if extraction.error_code
        else None,
        requirements=[
            Requirement(
                requirement_id=item.id,
                position=item.position,
                text=item.text,
                category=item.category,
                priority=item.priority,
                verifiability=item.verifiability,
                technical_concepts=item.technical_concepts,
                sources=item.sources,
            )
            for item in items
        ],
    )
