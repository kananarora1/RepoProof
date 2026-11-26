"""Provision the explicitly selected local model inside a disposable Kaggle runtime."""

import hashlib
import json
import os
import subprocess
import sys
import tarfile
import time
from pathlib import Path
from urllib.request import Request, urlopen

import zstandard

ROOT = Path(__file__).resolve().parents[1]
RUNTIME = Path("/kaggle/temp/repoproof-ollama")
RESULTS = Path(os.environ.get("BENCHMARK_RESULTS_DIR", str(ROOT / "results")))
VERSION = "0.40.14"
ASSET_SHA = "993e83d08c3d13d17c55009a3e2664c8a25445e644aec3a68bef5abb6abce67d"
MODEL = os.environ.get("BENCHMARK_MODEL", "qwen3:8b")
MODEL_DIGESTS = {
    "qwen3:8b": "500a1f067a9f782620b40bee6f7b0c89e17ae61f686b92c24933e4ca4b2b8b41",
    "qwen2.5-coder:7b": "dae161e27b0e90dd1856c8bb3209201fd6736d8eb66298e75ed87571486f4364",
}


def api(path, payload=None, timeout=30):
    data = None if payload is None else json.dumps(payload).encode()
    request = Request(
        "http://127.0.0.1:11434" + path,
        data=data,
        headers={"Content-Type": "application/json"},
    )
    with urlopen(request, timeout=timeout) as response:
        return json.load(response)


def main():
    expected_digest = MODEL_DIGESTS[MODEL]
    RESULTS.mkdir(parents=True, exist_ok=True)
    RUNTIME.mkdir(parents=True, exist_ok=True)
    started = time.monotonic()
    hardware = subprocess.run(
        [
            "nvidia-smi",
            "--query-gpu=index,name,memory.total,driver_version",
            "--format=csv",
        ],
        check=True,
        capture_output=True,
        text=True,
        timeout=20,
    ).stdout
    print(hardware, flush=True)
    (RESULTS / "hardware.txt").write_text(hardware)
    archive = RUNTIME / "ollama-linux-amd64.tar.zst"
    marker = RUNTIME / "verified-version.txt"
    if not marker.exists() or marker.read_text() != VERSION:
        url = f"https://github.com/ollama/ollama/releases/download/v{VERSION}/{archive.name}"
        print("Downloading pinned Ollama release (about 1.5 GB)...", flush=True)
        digest = hashlib.sha256()
        with urlopen(url, timeout=120) as response, archive.open("wb") as destination:
            while chunk := response.read(4 * 1024 * 1024):
                destination.write(chunk)
                digest.update(chunk)
        if digest.hexdigest() != ASSET_SHA:
            raise RuntimeError("Ollama archive checksum mismatch; refusing extraction")
        # The archive is from the official release and its full digest was verified.
        with archive.open("rb") as compressed:
            with zstandard.ZstdDecompressor().stream_reader(compressed) as stream:
                with tarfile.open(fileobj=stream, mode="r|") as package:
                    package.extractall(RUNTIME, filter="data")
        archive.unlink()
        marker.write_text(VERSION)
    executable = RUNTIME / "bin/ollama"
    environment = {
        **os.environ,
        "OLLAMA_HOST": "127.0.0.1:11434",
        "OLLAMA_MODELS": str(RUNTIME / "models"),
        "OLLAMA_NO_CLOUD": "1",
        "OLLAMA_NUM_PARALLEL": "1",
        "OLLAMA_MAX_LOADED_MODELS": "1",
        "OLLAMA_MAX_QUEUE": "1",
        "OLLAMA_DEBUG_LOG_REQUESTS": "0",
        "CUDA_VISIBLE_DEVICES": "0",
    }
    pid_file = RUNTIME / "server.pid"
    try:
        version = api("/api/version", timeout=2)
        if not pid_file.exists() or version.get("version") != VERSION:
            raise RuntimeError("Port 11434 is occupied by an unrelated server")
    except OSError:
        log = (RESULTS / "ollama-server.log").open("ab")
        process = subprocess.Popen(
            [str(executable), "serve"],
            env=environment,
            stdout=log,
            stderr=subprocess.STDOUT,
        )
        pid_file.write_text(str(process.pid))
        for _ in range(90):
            if process.poll() is not None:
                raise RuntimeError(
                    "Ollama startup failed; inspect results/ollama-server.log"
                ) from None
            try:
                version = api("/api/version", timeout=2)
                break
            except OSError:
                time.sleep(1)
        else:
            raise RuntimeError("Ollama startup timed out")
    if version.get("version") != VERSION:
        raise RuntimeError("Unexpected Ollama server version")
    print(f"Pulling the explicitly selected {MODEL} model...", flush=True)
    with (RESULTS / "model-pull.log").open("w") as log:
        subprocess.run(
            [str(executable), "pull", MODEL],
            env=environment,
            stdout=log,
            stderr=subprocess.STDOUT,
            check=True,
            timeout=1800,
        )
    model = next(m for m in api("/api/tags")["models"] if m["name"] == MODEL)
    if model["digest"] != expected_digest:
        raise RuntimeError("Model tag changed; expected pinned digest was not installed")
    if model["details"].get("quantization_level") != "Q4_K_M":
        raise RuntimeError("Unexpected model quantization")
    (RESULTS / "setup.json").write_text(
        json.dumps(
            {
                "setup_seconds": round(time.monotonic() - started, 3),
                "python": sys.version,
                "ollama_version": VERSION,
                "ollama_archive_sha256": ASSET_SHA,
                "model": model,
                "visible_gpu": "0",
                "thinking": False,
            },
            indent=2,
        )
    )
    print("Setup complete. Model digest and Q4_K_M quantization verified.", flush=True)


if __name__ == "__main__":
    main()
