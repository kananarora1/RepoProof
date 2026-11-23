from uuid import UUID

from fastapi import APIRouter, Request, Response
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from app.core.errors import IngestionError
from app.db.indexes import find_reusable, get_index, get_index_manifest, load_source, save_index
from app.schemas.indexing import IndexManifest, SearchRequest, SearchResponse
from app.services.indexing.search import encode_query, search_index
from app.services.indexing.service import build_index, index_configuration, reuse_key

router = APIRouter(prefix="/api/v1", tags=["repository indexing and search"])


@router.post(
    "/repository-snapshots/{snapshot_id}/index",
    response_model=IndexManifest,
    status_code=201,
    responses={200: {"model": IndexManifest, "description": "Reused an existing index"}},
)
def create_index(snapshot_id: UUID, request: Request, response: Response) -> IndexManifest:
    factory = request.app.state.session_factory
    embedder = request.app.state.embedder
    configuration = index_configuration(request.app.state.settings, embedder)
    try:
        with factory() as session:
            source = load_source(session, snapshot_id)
            existing = find_reusable(session, reuse_key(source, configuration))
            if existing:
                response.status_code = 200
                return get_index_manifest(
                    session, existing, requested_snapshot_id=snapshot_id, reused=True
                )
        result = build_index(source, configuration, embedder)
        try:
            with factory.begin() as session:
                index_id = save_index(session, result)
                manifest = get_index_manifest(session, index_id, requested_snapshot_id=snapshot_id)
            return manifest
        except IntegrityError:
            # Concurrent builds may finish together; the unique reusable key selects one winner.
            with factory() as session:
                existing = find_reusable(session, result.reuse_key) if result.reuse_key else None
                if existing:
                    response.status_code = 200
                    return get_index_manifest(
                        session, existing, requested_snapshot_id=snapshot_id, reused=True
                    )
            raise
    except SQLAlchemyError:
        raise IngestionError(
            "storage_unavailable", "Index could not be stored; retry later.", 503
        ) from None


@router.get("/repository-indexes/{index_id}", response_model=IndexManifest)
def read_index(index_id: UUID, request: Request) -> IndexManifest:
    try:
        with request.app.state.session_factory() as session:
            return get_index_manifest(session, index_id)
    except SQLAlchemyError:
        raise IngestionError("storage_unavailable", "Index storage is unavailable.", 503) from None


@router.post("/repository-indexes/{index_id}/search", response_model=SearchResponse)
def search(index_id: UUID, body: SearchRequest, request: Request) -> SearchResponse:
    factory = request.app.state.session_factory
    try:
        with factory() as session:
            index = get_index(session, index_id)
            if index.status == "failed":
                raise IngestionError(
                    "index_not_searchable", "A failed index cannot be searched.", 409
                )
            configuration = index.indexing_config
            has_chunks = bool(index.coverage_metadata["chunk_count"])
        # Model inference never holds a database transaction open.
        vector = (
            encode_query(configuration, body.query, request.app.state.embedder)
            if has_chunks
            else None
        )
        with factory() as session:
            return search_index(session, index_id, body, vector)
    except SQLAlchemyError:
        raise IngestionError("storage_unavailable", "Search storage is unavailable.", 503) from None
