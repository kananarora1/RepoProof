# Frozen concise prompt v4: completed benchmark

All eight experiments completed. The existing ZIP was transferred from the completed
Kaggle workspace without rerunning models. Integrity, per-file source hashes, unchanged
original assertions, candidate prompt hashes, GPU residency and the two-pass limit were
verified. The saved version viewer shows the same aggregate scores; byte identity between
its download artifact and the workspace ZIP was not checked.

- Archive: `results.zip`, 535,795 bytes.
- SHA-256: `c9222838fba8511fc13d3d1a1a9fc0c264164c001ed7ec5f58297a2e170ab3c3`.
- Batch elapsed time recorded in the archive: 2,276.798 seconds.
- Concise initial/review prompts: 241 / 190 words, frozen before any outputs.
- All profiles: pinned Ollama/models, Q4_K_M, one T4 for inference, seed 0,
  unchanged extraction/validation checks. Thinking uses its separately recorded settings.
- No training, model deployment or acceptance promotion occurred. The idle draft GPU
  session was explicitly stopped after transfer.

## Results

Strict original regression cases (16 unchanged assertions):

- v4 Qwen2.5-Coder 7B greedy: **4/16**.
- v4 Qwen3 8B greedy: **7/16**.
- v4 Qwen3 8B thinking: **6/16**.

Public development excerpts (four JDs, 173 fixed critical checks):

- Frozen v2 / 7B control: **168/173**, one completely passing excerpt.
- v4 / 7B greedy: **135/173**, zero completely passing excerpts.
- v4 / 8B greedy: **160/173**, zero completely passing excerpts.
- v4 / 8B thinking: **152/173**, zero completely passing excerpts.

Reserved excerpts (four additional JDs, 157 fixed critical checks):

- Frozen v2 / 7B control: **143/157**, zero completely passing excerpts.
- v4 / 7B greedy: **144/157**, one completely passing excerpt.
- v4 / 8B greedy: **151/157**, one completely passing excerpt.
- v4 / 8B thinking: **152/157**, two completely passing excerpts.

The v2 control runs only public excerpts in this batch. Its earlier 16/16 T4 regression
result is historical; those sixteen control cases were not freshly rerun here.
Reserved outputs were generated without changing the prompt after development results.
Do not use these excerpts for SFT or subsequent prompt tuning and still call them reserved.

These are targeted checks on eight selected excerpts, not an exhaustive semantic or
population accuracy estimate. Strict case scores fail when any asserted condition fails;
critical-check totals show partial correctness. The larger raw JD pool was not benchmarked.

## What failed

8B greedy was the strongest v4 profile on development, but no candidate passed all sixteen
original cases. All three failed independent-AND splitting and the context-only case;
thinking also failed equivalent-requirement merging. The seven/eight role failures must
not be read as every duty being absent: field labels and warning policy can fail a case.

Public development failures for 8B greedy were nine priority checks, two named concepts,
one category and one context exclusion. Thinking missed seven retained-fact checks,
nine priorities, two concepts, two categories and one requirement-presence check.
7B missed requirements, constraints and concepts in addition to labels. On reserved
excerpts the remaining 8B errors were mainly category, priority and verifiability.
Exact source spans and complete accounting did not establish semantic correctness.

This establishes a reproducible SFT starting point, not an accuracy improvement to deploy.
Keep the concise prompt fixed. Prepare reviewed targets for the existing contract, resolve
ambiguous labels, group duplicate templates/companies before splitting, and keep these
benchmark cases outside training. Raw JDs and SkillSpan are described in [the project data guide](../../../jd_data/README.md); neither already supplies complete RepoProof labels.

## Files

- `comparison.json`: compact comparison, failed original cases and public error counts.
- `audit-v3-rescored.json`: independent consistent public scoring from saved manifests.
- `results/`: eight experiment directories, summaries, raw generations, final manifests,
  settings, model metadata and per-case logs.
- `original/` and `candidate/`: exact source snapshots and per-file hashes.

The inline FileLink in the executed notebook used an invalid absolute web path. Kaggle's
saved-version Output tab provides the actual artifact download. The local builder now
prints that instruction instead of generating the misleading link. This change does not
alter the archived execution, prompt, model settings or test expectations.
