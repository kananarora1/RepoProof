"""Offline HF evaluation through the existing extractor and unchanged model assertions."""

import contextlib
import importlib.util
import json
import time
import traceback

from app.core.config import Settings
from app.services.requirements.provider import GenerationError, GenerationResult
from app.services.requirements.service import extract_requirements
from benchmark.evaluate_public import evaluate
from benchmark.run_benchmark import parameters

from data import digest, messages, write_json


class HFProvider:
    def __init__(self, model, tokenizer):
        self.model, self.tokenizer = model, tokenizer
        self.generations = []
        self.content = None

    def generate(self, system, user, schema, *, deadline=None):
        import torch

        self.content = None
        started = time.monotonic()
        remaining = (deadline or started + 600) - started
        if remaining <= 0:
            raise GenerationError("llm_timeout", "The extraction deadline expired")
        inputs = self.tokenizer.apply_chat_template(
            messages(system, user, schema),
            tokenize=True,
            add_generation_prompt=True,
            enable_thinking=False,
            return_tensors="pt",
            return_dict=True,
        ).to(self.model.device)
        size = inputs["input_ids"].shape[-1]
        if size + 4096 > 8192:
            raise GenerationError(
                "llm_context_budget", "HF pilot evaluation exceeds 8192 tokens"
            )
        self.model.eval()
        with torch.inference_mode():
            output = self.model.generate(
                **inputs,
                max_new_tokens=4096,
                do_sample=False,
                num_beams=1,
                use_cache=True,
                max_time=remaining,
                pad_token_id=self.tokenizer.pad_token_id,
            )
        tokens = output[0, size:]
        content = self.tokenizer.decode(tokens, skip_special_tokens=True)
        self.content = content
        self.generations.append(
            {
                "system": system,
                "user": user,
                "schema_sha256": digest(json.dumps(schema, sort_keys=True)),
                "content": content,
                "input_tokens": size,
                "output_tokens": len(tokens),
                "seconds": time.monotonic() - started,
            }
        )
        if time.monotonic() > (deadline or float("inf")):
            raise GenerationError(
                "llm_timeout", "HF generation exceeded the shared deadline"
            )
        if not len(tokens) or tokens[-1].item() != self.tokenizer.eos_token_id:
            raise GenerationError(
                "llm_incomplete_output", "HF generation stopped without EOS"
            )
        return GenerationResult(
            content,
            {
                "provider": "hf_nf4",
                "generation_requests": 1,
                "prompt_eval_count": size,
                "eval_count": len(tokens),
                "thinking": False,
            },
        )


def run_suite(model, tokenizer, root, output):
    import torch

    torch.manual_seed(0)
    output.mkdir(parents=True, exist_ok=True)
    provider = HFProvider(model, tokenizer)
    manifests, results, audits = [], [], []

    def extract(text, settings, _provider):
        result = extract_requirements(text, settings, provider)
        result.configuration.update(
            provider="hf_nf4",
            model="Qwen/Qwen3-8B",
            thinking=False,
            do_sample=False,
            schema_guided_decoding=False,
            input_wrapper="source-lines-plus-schema-v1",
            context_tokens=8192,
            output_tokens=4096,
        )
        manifests.append(result.model_dump(mode="json"))
        return result

    spec = importlib.util.spec_from_file_location(
        "unchanged_jd_tests", root / "tests/test_real_ollama.py"
    )
    tests = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(tests)
    tests.RecordingProvider = lambda _settings: provider
    tests.extract_requirements = extract
    roles = tests.test_real_model_extracts_labeled_diverse_job_requirements
    edges = tests.test_real_model_preserves_extraction_edge_cases
    cases = [(case["role"], roles, (case,)) for case in parameters(roles, "case")]
    cases += [(name, edges, (name,)) for name in parameters(edges, "scenario")]
    cases.append(
        (
            "long_platform",
            tests.test_real_model_extracts_long_jd_within_configured_deadline,
            (),
        )
    )
    assert len(cases) == 16
    corpus = json.loads((root / "benchmark/public_jds.json").read_text())

    def public(case):
        result = extract(case["text"], Settings(_env_file=None), provider)
        report = evaluate(case, result.model_dump(mode="json"))
        audits.append(report)
        assert not report["failures"], report["failures"]

    cases += [("public_" + case["id"], public, (case,)) for case in corpus["cases"]]
    for name, function, arguments in cases:
        before, generation_before = len(manifests), len(provider.generations)
        started = time.monotonic()
        with (
            (output / (name + ".log")).open("w") as log,
            contextlib.redirect_stdout(log),
        ):
            try:
                function(*arguments)
                passed = True
            except AssertionError:
                traceback.print_exc(file=log)
                passed = False
        if len(manifests) != before + 1:
            raise RuntimeError("Evaluation did not produce exactly one manifest")
        write_json(output / (name + ".json"), manifests[-1])
        write_json(
            output / (name + ".generations.json"),
            provider.generations[generation_before:],
        )
        results.append(
            {
                "case": name,
                "passed": passed,
                "seconds": round(time.monotonic() - started, 3),
            }
        )
        print(name, "PASS" if passed else "FAIL", flush=True)
    summary = {
        "cases": results,
        "public_audits": audits,
        "regression_passed": sum(row["passed"] for row in results[:16]),
        "regression_total": 16,
        "public_checks_passed": sum(row["passed_checks"] for row in audits),
        "public_checks_total": sum(row["total_checks"] for row in audits),
        "thinking": False,
        "do_sample": False,
        "schema_guided_decoding": False,
    }
    write_json(output / "summary.json", summary)
    return summary
