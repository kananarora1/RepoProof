from uuid import UUID

import httpx
from fastapi import APIRouter, Request
from sqlalchemy.exc import SQLAlchemyError

from app.core.errors import IngestionError
from app.db.snapshots import get_manifest, save_snapshot
from app.schemas.ingestion import IngestRequest, SnapshotManifest
from app.services.github.client import GitHubClient
from app.services.github.urls import parse_repository_url
from app.services.ingestion.service import ingest_repository

router = APIRouter(prefix="/api/v1/repository-snapshots", tags=["repository ingestion"])


@router.post("", response_model=SnapshotManifest, status_code=201)
def create_snapshot(body: IngestRequest, request: Request):
    ref = parse_repository_url(body.repository_url)
    settings = request.app.state.settings
    # This is synchronous intentionally; FastAPI runs sync routes in its thread pool.
    # No database transaction stays open during network calls.
    with httpx.Client(trust_env=False, transport=request.app.state.github_transport) as http:
        result = ingest_repository(ref, GitHubClient(settings, http), settings)
    try:
        with request.app.state.session_factory.begin() as session:
            snapshot_id = save_snapshot(session, result)
            manifest = get_manifest(session, snapshot_id)
        return manifest
    except SQLAlchemyError:
        raise IngestionError(
            "storage_unavailable", "Snapshot could not be saved; retry later.", 503
        ) from None


@router.get("/{snapshot_id}", response_model=SnapshotManifest)
def read_snapshot(snapshot_id: UUID, request: Request):
    try:
        with request.app.state.session_factory() as session:
            return get_manifest(session, snapshot_id)
    except SQLAlchemyError:
        raise IngestionError(
            "storage_unavailable", "Snapshot storage is unavailable.", 503
        ) from None
