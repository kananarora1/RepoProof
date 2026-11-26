# Phase 3 GPU accuracy experiment

## Selected baseline

The user selected **Qwen2.5-Coder 7B, Q4_K_M, accepted v2 instructions, on Kaggle
T4 GPU 0** for subsequent extraction experiments. Greedy sampling uses temperature 0
and seed 0. Exact model, prompt and application-snapshot hashes are pinned in
[`selected_baseline.json`](selected_baseline.json).

Use `repoproof_7b_fresh10.ipynb` for the existing full-posting benchmark. Rebuild it with:

```sh
python3 benchmarks/kaggle_qwen3/build_prompt_tuning_notebook.py --fresh-baseline
```

This notebook restores the accepted v2 application snapshot. The older generic builder
bundles the current working tree and is not the selected-baseline entry point.
The selection is a reference for further accuracy work: the ten-posting run passed
275/402 selected checks and only 1/10 postings passed every check. A 16/16 regression
score does not establish broad accuracy. Kaggle execution does not deploy an API provider.

This experiment compares the existing Ollama extraction with a candidate prompt and
source-text restoration fix. It does not implement repository matching or Phase 8.
The local API still uses its configured model; a Kaggle notebook is not a deployed provider.

## Scope and checks

- Original 16 opt-in assertions from `backend/tests/test_real_ollama.py`, unchanged.
  Eight roles, seven semantic/security edge cases, and one longer platform JD.
- Eight selected public JD excerpts from six employers, with source URLs, retrieval
  dates, exact text hashes and manual critical-fact annotations in `corpus/public_jds.json`.
  Four development excerpts guide changes; four held-out excerpts are reserved for the
  locked comparison. These are excerpts, not complete postings.
- Public checks cover presence, retained constraints in displayed text, named concepts,
  priorities, categories, verifiability, context exclusion, source spans and accounting.
  They are targeted checks, not an exhaustive semantic oracle or population accuracy metric.
- No model-based judge, hiring judgment, repository evidence, credentials or private JD data.

The corpus annotation v2 corrects one confirmed false negative: a concept list containing
both `ETL` and `ELT` satisfies `ETL/ELT`. Either component alone still fails. All original
expectations and source texts remain. `public-critical-facts-v3` applies this correction with
a fixed denominator; extra output rows earn no extra checks. Historical raw scores remain
untouched; `summarize_results.py` can rescore every saved manifest consistently.

## Reproduce

From the project root, with the backend environment installed:

```sh
backend/.venv/bin/pytest benchmarks/kaggle_qwen3/test_benchmark.py -q
BENCHMARK_STAGE=simplified BENCHMARK_RUN_NAME=repoproof_accuracy_v4_simple_20261125 \
  python3 benchmarks/kaggle_qwen3/build_accuracy_notebook.py
```

Import the generated notebook into a **private** Kaggle notebook. Enable Internet and the
already authorized T4 x2 allocation. Inference uses GPU 0 only. Run restore, launch and
progress cells in order; export only after `Finished: True`. Save results locally before
stopping the session. Use Quick Save rather than an unintentional second background run.
Stop the GPU session explicitly after export; terminating Ollama does not stop allocation.

`BENCHMARK_RUN_NAME` gives a fresh immutable folder for repeated experiments. The launcher
refuses to overwrite a run that has started. Stages include `development`, `accuracy_screen`,
`thinking_preflight`, `thinking_full`, `final_development`, `heldout`, `simplified`, and
`simplified_heldout`. Preflight stages
are subsets, never substitutes for the full original regression suite.

Only after selecting and freezing the candidate using development results:

```sh
BENCHMARK_STAGE=heldout BENCHMARK_FINAL_MODEL=qwen3:8b BENCHMARK_FINAL_THINK=1 \
  python3 benchmarks/kaggle_qwen3/build_accuracy_notebook.py
```

The held-out stage compares frozen v2/7B against the selected candidate. Use the actual
selected model/profile; the command above illustrates the thinking candidate. Do not tune
on held-out outputs and continue calling those same cases held out.

Selection requires all sixteen original assertions to pass. Among eligible configurations,
prefer more development critical checks passed, then more completely passing development
excerpts; latency is secondary. A subset screen cannot establish eligibility. Record the
selected source/prompt hashes before generating held-out outputs. If no improved candidate
meets the regression gate, retain the accepted configuration and report the remaining failures.

Rescore archived outputs without altering original evidence:

```sh
python3 benchmarks/kaggle_qwen3/summarize_results.py benchmarks/kaggle_qwen3/results
```

## Controls and provenance

`frozen_v2_sources.json.gz` preserves the previously accepted application and tests, with
SHA-256 verified by the builder. The allowlisted bundle contains only extraction modules,
test fixtures and benchmark code. Each run retains source snapshots, source hashes, raw
model content, final manifests, generation counts, parameters, durations, model digest,
package versions, GPU residency and independent audits. No `.env`, tokens, databases,
repository contents, public tunnel or automatic model substitution is included.

Pinned Ollama 0.40.14 is downloaded from its official release and SHA-256 checked. Both
models use Q4_K_M: `qwen2.5-coder:7b` and `qwen3:8b`; exact digests are checked at setup.
The baseline uses temperature 0 and seed 0. Qwen3 greedy is a controlled comparison;
the separate thinking candidate follows [Qwen's published settings](https://huggingface.co/Qwen/Qwen3-8B#best-practices):
temperature .6, top_p .95, top_k 20, min_p 0, seed 0, 8192 output tokens. Both profiles share
the same 600-second total extraction deadline. Model setup/preload is timed separately;
first-request and prompt-cache effects still make isolated latency numbers noisy.

## Results and limitations

The original 7B implementation passed 16/16 on both the local machine and a T4. Its long
case took 260.61 seconds locally versus 65.46 seconds on T4. The initial 8B greedy run
passed 12/16 and took 49.926 seconds on the long case. A larger model did not automatically
improve extraction under the original prompt/profile.

Rejected candidate snapshots remain under `results/2026-11-25-round1` and
`results/2026-11-25-accuracy-screen`. The screen ran all sixteen originals for 7B but only
AND splitting and duplicate merging for 8B. Thinking mode improved development critical
checks to 169/173 in that screen, but still failed duplicate merging and other checks.
These screen results do not qualify that candidate for adoption.

Round 3 full development results were 15/16 original assertions for both candidates;
public critical checks were 170/173 for 7B and 164/173 for 8B thinking. Neither qualified
for promotion. The subsequent grouping screen was stopped after both candidates failed
AND splitting; its partial results and explicit stop reason are archived under
`results/2026-11-25-round4`. At the end of that experiment, the four held-out excerpts were still unevaluated.
The subsequent concise-prompt experiment below replaces the unbenchmarked worked examples;
its prompt is frozen rather than revised after failures. The local
running backend was not rebuilt or switched to these rejected prompt/model configurations.
Do not interpret a successful terminal status or exact citations as semantic correctness.
One generation per case, a small selected corpus and manually chosen critical checks cannot
establish universal extraction accuracy. Broader evaluation remains future-phase work.

## Frozen concise prompt v4 (2026-11-25)

The user requested a short, generic prompt, a measured starting point, and JD data before SFT.
`simple_prompt_v4.json` freezes both actual instruction strings: 241 words initially and
190 for targeted review. There are no language restrictions or role-specific examples.
The initial SHA-256 is `d8724c94a0b5fd1d27a25ce449a82c14704d07455f00c1edf901948760b8bff5`;
review SHA-256 is `f0d31257fcf4859a4032b90c85eba7ebedd24dd0a2979e48c45e0ac4b6986129`.
The schema remains `requirements-v2`; grounding and restoration logic are unchanged.

`simplified` runs all original cases plus four development excerpts for each of 7B greedy,
8B greedy, and 8B thinking. `simplified_heldout` measures the frozen v2/7B control and all
three frozen v4 profiles on the four reserved excerpts. This stage records the SFT starting
point even when the development gate fails; it is not an adoption exception or prompt tuning.
Reserved outputs must not guide prompt revisions or become training examples.

```sh
BENCHMARK_STAGE=simplified_heldout \
  BENCHMARK_RUN_NAME=repoproof_accuracy_v4_simple_heldout_20261125 \
  python3 benchmarks/kaggle_qwen3/build_accuracy_notebook.py
```

The [JD data guide](../jd_data/README.md) records inspected raw postings, a deterministic
1,000-JD unlabeled sample, and downloaded SkillSpan annotations. No SFT has started.

### Interactive run interruption and manual saved-run handoff

The initial v4 interactive attempt lost its working files when Kaggle expired the session
before export. Browser-observed completed summaries were 4/16 originals + 135/173 public
checks for 7B, and 7/16 + 160/173 for 8B greedy. Thinking was incomplete; reserved excerpts
were not generated. `results/2026-11-25-simple-v4-interrupted.json` records these observations
explicitly **without raw generation evidence**. They are provisional observations, not a
replayable result archive. The prompt and tests were not revised in response.

The user chose manual execution to reduce repeated Codex/browser overhead. Run:

```sh
python3 benchmarks/kaggle_qwen3/build_saved_baseline_notebook.py
```

Import `repoproof_simple_v4_saved_run.ipynb` into the private Kaggle notebook. Enable Internet
and T4 x2, then choose **Save Version → Save & Run All → Save**. This notebook blocks until
its child experiments finish, rather than launching a background child and exiting early.
It compares the frozen v2 public control with all three v4 profiles on development and
reserved excerpts; candidates also run all sixteen original cases. The existing 16/16 v2
T4 regression result remains historical, not a fresh execution in this batch.

Download `repoproof_simple_v4_results.zip` from the saved version's Output files. Its
`results/run_status.json` states whether all eight experiments completed, and preserves a
handled failure reason and available outputs otherwise. The archive contains source
snapshots, manifests, raw generations and logs; model weights are outside the archive.
A two-hour batch deadline bounds execution. An external VM termination or disk failure can
still interrupt collection. No result qualifies for adoption until independently checked.

Validation: 331 backend tests passed (16 real-model cases skipped locally), 18 benchmark
checks and 3 sample-preparation checks passed. Saved-run tests simulate success, dependency
failure and benchmark failure without downloads, and verify truthful archived status.

### Completed manual run and recovered archive

The user completed all eight saved-run experiments. The generated 535,795-byte ZIP was
recovered from the existing Kaggle workspace after the inline download link failed; no
model calls were repeated for recovery. Source hashes, unchanged original tests, frozen
candidate prompt hashes, two-pass limits and GPU residency were verified. All public
outputs were rescored with the same audit. The draft GPU session was then stopped.

See [the complete results](results/2026-11-25-simple-v4-saved/README.md) and
[compact comparison](results/2026-11-25-simple-v4-saved/comparison.json). v4 strict original
scores were 4/16 (7B), 7/16 (8B greedy), and 6/16 (8B thinking). Development critical checks
were 135/173, 160/173, and 152/173 respectively. Reserved checks were 144/157, 151/157,
and 152/157; the frozen v2/7B control scored 168/173 development and 143/157 reserved.
No candidate met the adoption gate. The prompt remains frozen for reviewed-data/SFT work;
no training or production model switch occurred.

The inline FileLink used an invalid absolute web path. The builder now directs downloads
to the saved version's Output tab; successful and handled-failure ZIP retention tests pass.

## 2026-11-26 prompt tuning and additional complete postings

A frozen prompt-only 7B comparison rejected the 366-word v5 candidate: original
regressions fell from 16/16 to 5/16, although the eight seen public excerpts improved
from 311/330 to 316/330 critical checks. Initial/review strings, the comparison notebook,
source-isolation tests and observed summaries are retained. See
`results/2026-11-26-prompt-v5/README.md` for failure causes, token use and provenance.

The accepted v2 application then ran ten additional complete collected postings on T4:
275/402 selected checks and 1/10 postings fully passed; median extraction 18.118 seconds.
See `results/2026-11-26-fresh10/README.md` and `corpus/fresh_full_jds_10.json`.
These labels are agent-authored critical checks, not exhaustive expert gold; the set is
small and deliberately selected. All ten texts must remain outside future SFT.
The original 16 are regression data used during prompt development (three short source
sentences occur verbatim in v2 examples), not an independent generalization benchmark.
The v5 candidate was not promoted and no phase acceptance or production deployment is
claimed. Both saved runs completed; raw ZIPs remain on their linked Kaggle Output pages.

## 2026-11-26 bounded recovery iterations

The first isolated empty-result review improved observed checks but increased context
false positives and was not adopted. See
[the first recovery results](results/2026-11-26-empty-review-v1/README.md).

The second iteration retained that policy and added a 60-word review eligibility rule,
keeping the accepted v2 initial prompt, model and original assertions fixed. Both variants
passed 16/16 original checks. Observed development improved 670/839 to 773/839, but context
false positives increased 7 to 10. Five additional complete validation postings remained
111/157 in both variants, with identical per-posting scores and six missing requirement
lines each. The predeclared adoption gate failed; no backend or selected-baseline change.
See [the second recovery results](results/2026-11-26-context-review-v2/README.md).

`build_context_review_notebook.py` reconstructs the isolated comparison, and
`context_review_v2.freeze.json` records submitted hashes and acceptance criteria.
All twenty complete posting texts remain reserved from future training; rebuilt SFT
bundles now contain 44 reserved evaluation texts in total. These partial agent-authored
checks are not expert gold or a population accuracy estimate. No SFT was started.

## Versioned artifacts

Git retains the benchmark code, frozen source snapshot, runnable notebooks, curated
evaluation inputs, frozen manifests and compact reports. Downloaded raw run
trees, ZIP archives, server/download logs and process IDs stay local and are ignored.
They are not deleted. When a report links a saved Kaggle run, its Output archive is
the source for raw generations; an observed summary is labeled as such.
