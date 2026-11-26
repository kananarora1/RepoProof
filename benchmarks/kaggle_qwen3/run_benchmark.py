"""Run the existing 16 extraction assertions; never modify the production provider."""

import contextlib
import importlib.metadata
import importlib.util
import json
import os
import statistics
import sys
import time
import traceback
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
RESULTS = Path(os.environ.get("BENCHMARK_RESULTS_DIR", str(ROOT / "results")))


class BenchmarkTransport(httpx.BaseTransport):
    """Apply an explicit benchmark profile without changing schemas or deadlines."""

    def __init__(self, inner=None, *, thinking=False, sampling=None):
        self.inner = inner if inner is not None else httpx.HTTPTransport()
        self.thinking = thinking
        self.sampling = sampling or {}
        self.effective_options = None

    def handle_request(self, request):
        if request.url.path == "/api/chat":
            payload = json.loads(request.content)
            payload["think"] = self.thinking
            payload["options"] = {**payload.get("options", {}), **self.sampling}
            self.effective_options = payload["options"]
            headers = [
                (key, value)
                for key, value in request.headers.raw
                if key.lower() not in {b"content-length", b"transfer-encoding"}
            ]
            request = httpx.Request(
                request.method,
                request.url,
                headers=headers,
                json=payload,
                extensions=request.extensions,
            )
        return self.inner.handle_request(request)

    def close(self):
        self.inner.close()


def parameters(function, argument):
    marker = next(
        mark
        for mark in function.pytestmark
        if mark.name == "parametrize" and mark.args[0] == argument
    )
    return marker.args[1]


def main():
    selected_model = os.environ.get("BENCHMARK_MODEL", "qwen3:8b")
    expected_digests = {
        "qwen3:8b": "500a1f067a9f782620b40bee6f7b0c89e17ae61f686b92c24933e4ca4b2b8b41",
        "qwen2.5-coder:7b": "dae161e27b0e90dd1856c8bb3209201fd6736d8eb66298e75ed87571486f4364",
    }
    expected_digest = expected_digests[selected_model]
    thinking = os.environ.get("BENCHMARK_THINK", "0") == "1"
    if thinking and selected_model != "qwen3:8b":
        raise ValueError("The thinking profile requires the selected thinking-capable model")
    sampling = {"temperature": 0.6, "top_p": 0.95, "top_k": 20, "min_p": 0} if thinking else {}
    os.environ.update(
        OLLAMA_MODEL=selected_model,
        OLLAMA_BASE_URL="http://127.0.0.1:11434",
        RUN_REAL_OLLAMA="1",
        OLLAMA_TIMEOUT_SECONDS="600",
        OLLAMA_OUTPUT_TOKENS="8192" if thinking else "4096",
    )
    sys.path.insert(0, str(ROOT))
    RESULTS.mkdir(parents=True, exist_ok=True)
    spec = importlib.util.spec_from_file_location("jd_tests", ROOT / "tests/test_real_ollama.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    original_provider = module.RecordingProvider
    original_extract = module.extract_requirements
    manifests = []
    generations = []
    public_reports = []

    class BenchmarkProvider(original_provider):
        def __init__(self, settings):
            super().__init__(settings)

        def generate(self, system, user, schema, *, deadline=None):
            if selected_model != "qwen3:8b":
                generated = super().generate(system, user, schema, deadline=deadline)
                generations.append({"content": generated.content, "metadata": generated.metadata})
                return generated
            # The production client closes its transport after each generation.
            with BenchmarkTransport(thinking=thinking, sampling=sampling) as transport:
                self.transport = transport
                try:
                    generated = super().generate(system, user, schema, deadline=deadline)
                finally:
                    self.transport = None
            generated.metadata["think"] = thinking
            generated.metadata["effective_options"] = transport.effective_options
            generations.append({"content": generated.content, "metadata": generated.metadata})
            return generated

    def capture(text, settings, provider):
        manifest = original_extract(text, settings, provider)
        if thinking:
            manifest.configuration.update(
                thinking=True,
                temperature=0.6,
                top_p=0.95,
                top_k=20,
                min_p=0,
                benchmark_profile="qwen3_official_thinking",
            )
        manifests.append(manifest.model_dump(mode="json"))
        return manifest

    module.RecordingProvider = BenchmarkProvider
    module.extract_requirements = capture
    roles = module.test_real_model_extracts_labeled_diverse_job_requirements
    edges = module.test_real_model_preserves_extraction_edge_cases
    cases = [(case["role"], roles, (case,)) for case in parameters(roles, "case")]
    cases += [(name, edges, (name,)) for name in parameters(edges, "scenario")]
    cases.append(
        (
            "long_platform",
            module.test_real_model_extracts_long_jd_within_configured_deadline,
            (),
        )
    )
    if len(cases) != 16:
        raise RuntimeError("Fixture set changed; update the explicitly reviewed benchmark")
    requested_cases = os.environ.get("BENCHMARK_CASES", "")
    if requested_cases:
        selected = set(requested_cases.split(","))
        if selected - {case[0] for case in cases}:
            raise ValueError("Unknown regression case selection")
        cases = [case for case in cases if case[0] in selected]
    split = os.environ.get("BENCHMARK_PUBLIC_SPLIT", "none")
    if split not in {"none", "development", "heldout"}:
        raise ValueError("Unknown public corpus split")
    if os.environ.get("BENCHMARK_ONLY_PUBLIC") == "1":
        cases = []
    if split != "none":
        from benchmark.evaluate_public import evaluate

        corpus = json.loads((ROOT / "benchmark/public_jds.json").read_text())

        def public_case(case):
            settings = module.Settings(_env_file=None)
            manifest = capture(case["text"], settings, BenchmarkProvider(settings))
            report = evaluate(case, manifest.model_dump(mode="json"))
            public_reports.append(report)
            (RESULTS / ("public_" + case["id"] + ".audit.json")).write_text(
                json.dumps(report, ensure_ascii=False, indent=2)
            )
            assert not report["failures"], json.dumps(report["failures"])

        cases.extend(
            ("public_" + case["id"], public_case, (case,))
            for case in corpus["cases"]
            if case["split"] == split
        )
    # Load separately, outside inference timings. No generation and no warm-up JD is used.
    with httpx.Client(trust_env=False, timeout=180) as client:
        started = time.monotonic()
        response = client.post(
            "http://127.0.0.1:11434/api/generate",
            json={
                "model": selected_model,
                "keep_alive": "30m",
                "stream": False,
                "options": {"num_ctx": 16384},
            },
        )
        response.raise_for_status()
        preload_seconds = time.monotonic() - started
        loaded = client.get("http://127.0.0.1:11434/api/ps").json()
        installed = client.get("http://127.0.0.1:11434/api/tags").json()
    model = next(m for m in installed["models"] if m["name"] == selected_model)
    if model["digest"] != expected_digest:
        raise RuntimeError("Unexpected model digest")
    loaded_model = next(m for m in loaded["models"] if m["name"] == selected_model)
    if loaded_model.get("size_vram", 0) < loaded_model["size"]:
        raise RuntimeError("Model is not fully GPU resident; refusing a misleading GPU benchmark")
    results = []
    for name, function, arguments in cases:
        print(f"RUN {name}", flush=True)
        before = len(manifests)
        generation_before = len(generations)
        started = time.monotonic()
        with (RESULTS / f"{name}.log").open("w") as log:
            try:
                with contextlib.redirect_stdout(log), contextlib.redirect_stderr(log):
                    function(*arguments)
                passed, failure = True, None
            except Exception as exc:
                traceback.print_exc(file=log)
                passed, failure = False, type(exc).__name__
        elapsed = round(time.monotonic() - started, 3)
        manifest = manifests[-1] if len(manifests) > before else None
        if manifest:
            (RESULTS / f"{name}.json").write_text(
                json.dumps(manifest, ensure_ascii=False, indent=2)
            )
        (RESULTS / f"{name}.generations.json").write_text(
            json.dumps(generations[generation_before:], ensure_ascii=False, indent=2)
        )
        row = {
            "case": name,
            "passed": passed,
            "seconds": elapsed,
            "failure_type": failure,
            "status": manifest["status"] if manifest else None,
            "requirements": len(manifest["requirements"]) if manifest else 0,
            "warnings": manifest["warnings"] if manifest else [],
            "generation_requests": manifest["model_metadata"].get("generation_requests", 0)
            if manifest
            else 0,
            "coverage_complete": manifest["coverage"]["coverage_complete"] if manifest else False,
        }
        results.append(row)
        (RESULTS / "cases.json").write_text(json.dumps(results, indent=2))
        print(json.dumps(row), flush=True)
    durations = [row["seconds"] for row in results]
    with httpx.Client(trust_env=False, timeout=10) as client:
        response = client.get("http://127.0.0.1:11434/api/ps")
        response.raise_for_status()
        final_residency = response.json()
    final_model = next(
        (
            model
            for model in final_residency.get("models", [])
            if model.get("name") == selected_model
        ),
        None,
    )
    summary = {
        "model": model,
        "thinking": thinking if selected_model == "qwen3:8b" else "not_applicable",
        "temperature": 0.6 if thinking else 0,
        "seed": 0,
        "sampling_note": (
            "Qwen official thinking profile: temperature=.6, top_p=.95, top_k=20, min_p=0."
            if thinking
            else "Same greedy sampling as production; thinking disabled."
        ),
        "regression_case_selection": requested_cases or "all_16",
        "regression_cases_run": [
            row["case"] for row in results if not row["case"].startswith("public_")
        ],
        "single_gpu": True,
        "preload_seconds": round(preload_seconds, 3),
        "gpu_residency": loaded,
        "gpu_residency_after_run": final_residency,
        "fully_gpu_resident_after_run": bool(
            final_model and final_model.get("size_vram", 0) >= final_model["size"]
        ),
        "passed": sum(row["passed"] for row in results),
        "total": len(results),
        "median_seconds": statistics.median(durations),
        "max_seconds": max(durations),
        "cases": results,
        "public_split": split,
        "public_checks_passed": sum(row["passed_checks"] for row in public_reports),
        "public_checks_total": sum(row["total_checks"] for row in public_reports),
        "public_audits": public_reports,
        "packages": {
            name: importlib.metadata.version(name)
            for name in ("httpx", "pydantic", "pydantic-settings", "pytest")
        },
    }
    (RESULTS / "summary.json").write_text(json.dumps(summary, indent=2))
    print(
        "BENCHMARK_COMPLETE "
        + json.dumps(
            {
                k: summary[k]
                for k in (
                    "passed",
                    "total",
                    "median_seconds",
                    "max_seconds",
                    "preload_seconds",
                )
            }
        ),
        flush=True,
    )


if __name__ == "__main__":
    main()
