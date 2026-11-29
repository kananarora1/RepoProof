"""Kaggle-only orchestration smoke: real embeddings/LLM, synthetic read-only GitHub transport."""

import json
import os
import platform
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.main import create_app
from app.services.ingestion.content import source_lines
from app.worker import run_once

pytestmark = [
    pytest.mark.postgres,
    pytest.mark.real_ollama,
    pytest.mark.skipif(
        os.getenv("RUN_REAL_OLLAMA") != "1"
        or platform.system() != "Linux"
        or not Path("/kaggle/working").is_dir(),
        reason="Explicit Kaggle GPU run only",
    ),
]

FILES = {
    "src/server.custom": b"""import json
from http.server import BaseHTTPRequestHandler, HTTPServer

class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path != "/health":
            self.send_error(404)
            return
        body = json.dumps({"status": "ok"}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(body)

if __name__ == "__main__":
    HTTPServer(("127.0.0.1", 8000), Handler).serve_forever()
""",
    "README.md": b"# Example service\nRun: python src/server.custom\n"
    b"GET /health returns HTTP 200 and a JSON status response.\n",
}
JDS = [
    "Must implement an HTTP endpoint returning a JSON response.",
    "Must document how to start the service.",
]


def test_real_gpu_worker_reports_cache_and_lifecycle(postgres, repository_client):
    subprocess.run(["nvidia-smi"], check=True, capture_output=True, timeout=10)
    _, _, url = postgres
    settings = Settings(database_url=url.render_as_string(hide_password=False))
    github, requests = repository_client(FILES, settings=settings)
    app = create_app(settings)
    factory = app.state.session_factory
    output = Path(os.environ["PHASE6_RESULTS_DIR"])
    output.mkdir(parents=True, exist_ok=True)
    results = []
    with TestClient(app) as client:
        submissions = [
            client.post(
                "/api/v1/analyses",
                json={"repository_url": "https://github.com/o/r", "job_description": jd},
                headers={"Idempotency-Key": f"gpu-{i}"},
            )
            for i, jd in enumerate(JDS)
        ]
        assert all(r.status_code == 202 for r in submissions)
        ids = [r.json()["analysis_id"] for r in submissions]
        assert len(set(ids)) == len(JDS)
        assert all(
            client.get(f"/api/v1/analyses/{job_id}").json()["status"] == "queued" for job_id in ids
        )
        for job_id in ids:
            # The API remains responsive while the dedicated processing function runs.
            with ThreadPoolExecutor(max_workers=1) as pool:
                running = pool.submit(
                    run_once,
                    factory,
                    settings,
                    app.state.embedder,
                    app.state.requirement_provider,
                    github_transport=github.http._transport,
                )
                poll = client.get(f"/api/v1/analyses/{job_id}")
                assert poll.status_code == 200
                assert running.result(timeout=1500)
            state = client.get(f"/api/v1/analyses/{job_id}").json()
            response = client.get(f"/api/v1/analyses/{job_id}/report")
            item = {
                "state": state,
                "report_http_status": response.status_code,
                "report": response.json(),
            }
            results.append(item)
            (output / "worker_cases.json").write_text(json.dumps(results, indent=2) + "\n")
            assert state["status"] in {"completed", "completed_with_limitations"}, item
            assert response.status_code == 200, item
            report = response.json()
            assert report["coverage"]["requirement_count"] >= 1
            assert report["coverage"]["assessed_count"] == report["coverage"]["requirement_count"]
            assert report["provenance"]["model_digest"]
            assert report["commit_sha"] == "a" * 40
            assert client.get(f"/api/v1/analyses/{job_id}/report").json() == report
            for row in report["requirements"]:
                assessment = row["assessment"]
                for citation in assessment["citations"]:
                    text = FILES[citation["path"]].decode()
                    assert (
                        source_lines(text, citation["start_line"], citation["end_line"])
                        == citation["quote"]
                    )
                if assessment["classification"] in {
                    "direct_evidence",
                    "partial_evidence",
                    "indirect_evidence",
                }:
                    assert (
                        assessment["verification"] == "model_reviewed" and assessment["conditions"]
                    )
        assert (
            results[0]["state"]["artifacts"]["snapshot_id"]
            == results[1]["state"]["artifacts"]["snapshot_id"]
        )
        assert sum("/trees/" in r.url.path for r in requests) == 1
        assert client.delete(f"/api/v1/analyses/{ids[0]}").status_code == 204
        assert client.get(f"/api/v1/analyses/{ids[1]}/report").status_code == 200
        assert client.delete(f"/api/v1/analyses/{ids[1]}").status_code == 204
        assert client.get(f"/api/v1/analyses/{ids[1]}/report").status_code == 404
        results.append(
            {
                "deletion_and_shared_retention": "passed",
                "scope": "synthetic repository; real GPU models; "
                "orchestration, not an accuracy benchmark",
            }
        )
        (output / "worker_cases.json").write_text(json.dumps(results, indent=2) + "\n")
