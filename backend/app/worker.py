"""Explicit worker entry point. Run beside Ollama on the GPU machine."""

import argparse
import logging
import signal
from threading import Event, Thread

from pydantic import ValidationError
from sqlalchemy.exc import SQLAlchemyError

from app.core.config import Settings
from app.core.errors import IngestionError
from app.db.session import create_session_factory
from app.db.worker import LeaseLost, claim_next, fail_attempt, heartbeat
from app.services.analysis.pipeline import TRANSIENT, AnalysisPipeline, StageFailed
from app.services.assessment.validation import AssessmentValidationError
from app.services.embeddings.provider import MiniLMEmbedder
from app.services.requirements.provider import OllamaProvider

logger = logging.getLogger("repoproof.worker")


def run_once(factory, settings, embedder, provider, *, github_transport=None):
    claim = claim_next(factory, settings)
    if claim is None:
        return False
    stop, lost = Event(), Event()

    def renew():
        # A session is never shared between this thread and the pipeline.
        while not stop.wait(settings.worker_heartbeat_seconds):
            try:
                if heartbeat(factory, claim, settings):
                    continue
            except SQLAlchemyError:
                pass
            lost.set()
            return

    thread = Thread(target=renew, name="analysis-heartbeat", daemon=True)
    thread.start()
    try:
        AnalysisPipeline(
            factory, settings, embedder, provider, github_transport=github_transport
        ).run(claim, lost)
        logger.info("analysis_finished analysis_id=%s attempt=%s", claim.analysis_id, claim.attempt)
    except LeaseLost:
        logger.warning("analysis_lease_lost analysis_id=%s", claim.analysis_id)
    except Exception as error:
        # Exception text/tracebacks can contain source, JDs, provider output or credentials.
        if isinstance(error, StageFailed):
            code, retryable = error.code, error.retryable
        elif isinstance(error, IngestionError):
            code, retryable = error.code, error.code in TRANSIENT
        elif isinstance(error, SQLAlchemyError):
            code, retryable = "storage_unavailable", True
        elif isinstance(error, (ValidationError, AssessmentValidationError)):
            code, retryable = "analysis_integrity", False
        else:
            code, retryable = "analysis_internal_error", False
        try:
            if not lost.is_set():
                fail_attempt(factory, claim, settings, code, retryable=retryable)
        except (LeaseLost, SQLAlchemyError):
            # Leave ownership for expiry/recovery when storage is unavailable.
            pass
        logger.warning("analysis_attempt_failed analysis_id=%s code=%s", claim.analysis_id, code)
    finally:
        stop.set()
        thread.join(timeout=3)
    return True


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Run the durable RepoProof analysis worker on the GPU host."
    )
    parser.add_argument("--once", action="store_true", help="Attempt one eligible job, then exit.")
    parser.add_argument(
        "--allow-inference",
        action="store_true",
        help="Explicitly enable inference on this host (use the Kaggle GPU host).",
    )
    args = parser.parse_args(argv)
    if not args.allow_inference:
        parser.error("Worker inference is disabled. Start on the GPU host with --allow-inference.")
    settings = Settings()
    factory = create_session_factory(settings)
    embedder = MiniLMEmbedder(
        settings.embedding_model_dir, settings.embedding_threads, settings.embedding_batch_size
    )
    provider = OllamaProvider(settings)
    stopping = Event()
    for signum in (signal.SIGINT, signal.SIGTERM):
        signal.signal(signum, lambda *_: stopping.set())
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s %(message)s")
    try:
        while not stopping.is_set():
            try:
                processed = run_once(factory, settings, embedder, provider)
            except SQLAlchemyError:
                logger.warning("worker_storage_unavailable")
                processed = False
            if args.once:
                break
            if not processed:
                stopping.wait(settings.worker_poll_seconds)
    finally:
        factory.kw["bind"].dispose()


if __name__ == "__main__":
    main()
