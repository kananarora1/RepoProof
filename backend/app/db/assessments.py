import hashlib
import json
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import IngestionError
from app.db.models import (
    CodeChunk,
    EvidenceAssessmentRecord,
    EvidenceAssessmentRun,
    IndexFile,
    Repository,
    RepositoryFile,
    RepositoryIndex,
    RepositorySnapshot,
)
from app.schemas.assessment import (
    AssessmentManifest,
    ConditionEvidence,
    EvidenceAssessment,
    EvidenceCitation,
)
from app.schemas.matching import MatchingResponse
from app.services.assessment.validation import verify_final_citations
from app.services.indexing.citations import source_url, verify_chunk


def result_hash(result: AssessmentManifest) -> str:
    data = result.model_dump(mode="json")
    # Older saved manifests predate the conditions field. Preserve their checksums.
    if result.configuration.get("prompt_version") not in {
        "evidence-assessment-v4",
        "evidence-assessment-v5",
        "evidence-assessment-v6",
        "evidence-assessment-v7",
        "evidence-assessment-v8",
    }:
        for item in data["assessments"]:
            if not item["conditions"]:
                del item["conditions"]
    payload = json.dumps(data, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(payload.encode()).hexdigest()


def verify_retrieval(session: Session, retrieval: MatchingResponse) -> str:
    """Recheck server-selected context; share locks last only for this transaction."""
    row = session.execute(
        select(RepositoryIndex, RepositorySnapshot, Repository)
        .join(RepositorySnapshot, RepositorySnapshot.id == RepositoryIndex.source_snapshot_id)
        .join(Repository, Repository.id == RepositorySnapshot.repository_id)
        .where(RepositoryIndex.id == retrieval.index_id)
        .with_for_update(read=True)
    ).one_or_none()
    if row is None:
        raise IngestionError("index_not_found", "Repository index not found.", 404)
    index, snapshot, repository = row
    error = IngestionError(
        "source_integrity", "Assessment source context failed verification.", 409
    )
    if (
        index.status == "failed"
        or snapshot.id != retrieval.source_snapshot_id
        or snapshot.commit_sha != retrieval.commit_sha
        or index.coverage_metadata != retrieval.coverage.model_dump(mode="json")
        or index.indexing_config != retrieval.configuration.get("index_configuration")
    ):
        raise error
    candidates = [c for item in retrieval.requirements for c in item.candidates]
    ids = {c.chunk_id for c in candidates}
    rows = (
        session.execute(
            select(CodeChunk, RepositoryFile)
            .join(IndexFile, CodeChunk.index_file_id == IndexFile.id)
            .join(RepositoryFile, IndexFile.file_id == RepositoryFile.id)
            .where(
                CodeChunk.id.in_(ids), IndexFile.index_id == index.id, IndexFile.status == "indexed"
            )
            .with_for_update(read=True)
        ).all()
        if ids
        else []
    )
    by_id = {chunk.id: (chunk, file) for chunk, file in rows}
    for candidate in candidates:
        if candidate.chunk_id not in by_id:
            raise error
        chunk, file = by_id[candidate.chunk_id]
        verify_chunk(file, chunk, snapshot.id, snapshot.commit_sha)
        if (
            candidate.commit_sha != snapshot.commit_sha
            or candidate.path != file.path
            or candidate.start_line != chunk.start_line
            or candidate.end_line != chunk.end_line
            or candidate.content != chunk.content
            or candidate.content_hash != chunk.content_hash
            or candidate.source_url
            != source_url(
                repository.canonical_url,
                snapshot.commit_sha,
                file.path,
                chunk.start_line,
                chunk.end_line,
            )
        ):
            raise error
    return repository.canonical_url


def save_assessment(
    session: Session, result: AssessmentManifest, *, analysis_id: UUID | None = None
) -> None:
    repository_url = verify_retrieval(session, result.retrieval)
    verify_final_citations(result, repository_url)
    session.add(
        EvidenceAssessmentRun(
            analysis_id=analysis_id,
            id=result.run_id,
            index_id=result.index_id,
            created_at=result.created_at,
            status=result.status,
            retrieval_manifest=result.retrieval.model_dump(mode="json"),
            configuration=result.configuration,
            model_metadata=result.model_metadata,
            result_hash=result_hash(result),
        )
    )
    session.flush()
    for item in result.assessments:
        session.add(
            EvidenceAssessmentRecord(
                id=item.assessment_id,
                run_id=result.run_id,
                requirement_id=item.requirement_id,
                position=item.position,
                status=item.status,
                classification=item.classification,
                explanation=item.explanation,
                citations=[c.model_dump(mode="json") for c in item.citations],
                conditions=[c.model_dump(mode="json") for c in item.conditions],
                limitations=item.limitations,
                warnings=item.warnings,
                verification=item.verification,
                error=item.error,
            )
        )
    session.flush()


def get_assessment(session: Session, run_id: UUID) -> AssessmentManifest:
    run = session.get(EvidenceAssessmentRun, run_id)
    if run is None:
        raise IngestionError("assessment_not_found", "Evidence assessment not found.", 404)
    retrieval = MatchingResponse.model_validate_json(json.dumps(run.retrieval_manifest))
    repository_url = verify_retrieval(session, retrieval)
    rows = session.scalars(
        select(EvidenceAssessmentRecord)
        .where(EvidenceAssessmentRecord.run_id == run_id)
        .order_by(EvidenceAssessmentRecord.position)
    ).all()
    result = AssessmentManifest(
        run_id=run.id,
        index_id=run.index_id,
        created_at=run.created_at,
        status=run.status,
        retrieval=retrieval,
        configuration=run.configuration,
        model_metadata=run.model_metadata,
        assessments=[
            EvidenceAssessment(
                assessment_id=item.id,
                requirement_id=item.requirement_id,
                position=item.position,
                status=item.status,
                classification=item.classification,
                explanation=item.explanation,
                citations=[
                    EvidenceCitation.model_validate_json(json.dumps(c)) for c in item.citations
                ],
                conditions=[
                    ConditionEvidence.model_validate_json(json.dumps(c)) for c in item.conditions
                ],
                limitations=item.limitations,
                warnings=item.warnings,
                verification=item.verification,
                error=item.error,
            )
            for item in rows
        ],
    )
    verify_final_citations(result, repository_url)
    if result_hash(result) != run.result_hash:
        raise IngestionError(
            "assessment_integrity", "Stored assessment checksum failed validation.", 409
        )
    return result
