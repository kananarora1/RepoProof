import logging
from contextlib import asynccontextmanager
from uuid import uuid4

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from app.api.analyses import router as analyses_router
from app.api.assessments import router as assessments_router
from app.api.indexes import router as indexing_router
from app.api.matching import router as matching_router
from app.api.requirements import router as requirements_router
from app.api.snapshots import router
from app.core.config import Settings
from app.core.errors import IngestionError
from app.core.http import RequestSizeLimit
from app.db.session import create_session_factory
from app.services.embeddings.provider import MiniLMEmbedder
from app.services.requirements.provider import OllamaProvider

logger = logging.getLogger("repoproof.requests")
logger.setLevel(logging.INFO)
if not logger.handlers:
    handler = logging.StreamHandler()
    handler.setFormatter(logging.Formatter("%(levelname)s %(name)s %(message)s"))
    logger.addHandler(handler)


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings()
    factory = create_session_factory(settings)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        yield
        factory.kw["bind"].dispose()

    app = FastAPI(title="RepoProof", version="0.1.0", lifespan=lifespan)
    app.state.settings = settings
    app.state.session_factory = factory
    app.state.github_transport = None
    app.state.requirement_provider = OllamaProvider(settings)
    app.state.assessment_provider = app.state.requirement_provider
    app.state.embedder = MiniLMEmbedder(
        settings.embedding_model_dir, settings.embedding_threads, settings.embedding_batch_size
    )
    app.include_router(router)
    app.include_router(indexing_router)
    app.include_router(requirements_router)
    app.include_router(matching_router)
    app.include_router(assessments_router)
    app.include_router(analyses_router)
    app.add_middleware(RequestSizeLimit)

    @app.middleware("http")
    async def request_context(request: Request, call_next):
        # Generate our own ID: untrusted headers must not inject log entries.
        request.state.request_id = str(uuid4())
        try:
            response = await call_next(request)
        except Exception:
            logger.error("request_failed request_id=%s", request.state.request_id)
            response = JSONResponse(
                status_code=500,
                content={"error": {"code": "internal_error", "message": "Request failed."}},
            )
        response.headers["X-Request-ID"] = request.state.request_id
        logger.info(
            "request_completed request_id=%s method=%s status=%s",
            request.state.request_id,
            request.method,
            response.status_code,
        )
        return response

    @app.exception_handler(IngestionError)
    async def ingestion_error(request: Request, exc: IngestionError):
        return JSONResponse(
            status_code=exc.http_status,
            content={"error": {"code": exc.code, "message": exc.message}},
        )

    @app.exception_handler(RequestValidationError)
    async def validation_error(request: Request, exc: RequestValidationError):
        # Pydantic errors normally include the submitted input; omit it.
        return JSONResponse(
            status_code=422,
            content={"error": {"code": "invalid_request", "message": "Invalid request data."}},
        )

    @app.get("/health")
    def health():
        return {"status": "ok"}

    return app


app = create_app()
