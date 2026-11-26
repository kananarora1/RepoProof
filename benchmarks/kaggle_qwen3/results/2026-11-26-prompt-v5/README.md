# Prompt tuning, 2026-11-26

Status: both GPU experiments completed. Concise v5 is rejected; accepted v2 remains a reference configuration, and the new full-posting test shows it also needs substantial accuracy work.

## Measured outcome

The prompt-only comparison on current extraction code preserved 16/16 original checks for v2 instructions; v5 passed 5/16. Public critical checks were 311/330 for v2 and 316/330 for v5. Development was 168/173 versus 164/173; the four previously seen reserved excerpts were 143/157 versus 152/157. A five-check public increase does not satisfy the original regression gate.

Across the eight short fixtures (32 requirements), candidate categories were correct for all 32, priorities for 24/32 and verifiability for 31/32. All eight unmarked soft skills were incorrectly preferred rather than unspecified. Swift familiarity was incorrectly considered not reliably verifiable. These are field counts, not a whole-extraction accuracy measure.

The candidate passed AND splitting, OR alternatives, negation, context-only input and equivalent-requirement merging. It correctly ignored the injection text but emitted the legitimate SQL requirement twice, failing that case's exact-count assertion. It merged duplicate C++ sources correctly but promoted the Preferred skills heading into an extra requirement. The long case mislabeled preferred qualifications as required.

Long-case extraction took 84.622 seconds for the matched v2 control and 164.194 seconds for v5. Both used two passes. v2 processed 3,261 input tokens and generated 1,809 output tokens across both passes; v5 processed 3,475 and generated 3,943. The shorter initial instruction produced more output and required a larger source review. Input-word reduction did not reduce total inference-token use. Effective initial contexts differed (20,480 versus 16,384) under the unchanged production context-budget policy. First-case compilation/cache effects also remain; interpret timing as observed runs, not an isolated microbenchmark.

The follow-up used the exact accepted v2 application snapshot and 7B model on ten additional complete collected postings. It passed 275/402 selected critical checks; 1/10 postings passed every selected check. Median extraction time was 18.118 seconds; maximum 63.966. The saved run finished in 407.2 seconds including setup. It returned zero requirements for the Parts Inspector and Financial Reporting Analyst postings, despite explicit duties, and also for the training-program advertisement. All ten outputs reported complete source coverage: coverage/status are not semantic accuracy guarantees.

Full-posting output: https://www.kaggle.com/code/kananarora1/repoproof-accuracy-comparison/output?scriptVersionId=374349738

Local observed-summary JSON files preserve the inspected scores and case timings. Raw ZIPs (331.55 kB comparison; 108.61 kB full-posting run, as displayed by Kaggle) remain in the saved Output pages. The browser download failed to return a local file, so no raw-archive checksum or complete local archive audit is claimed. Exact case outcomes and diagnostic model logs were inspected through Kaggle's file previews. The input bundles themselves were checksummed by their restore cells.

## Selection and historical results

Qwen2.5-Coder 7B / accepted v2 is the strongest configuration meeting the full original regression gate: 16/16 locally and 16/16 on T4. The local long platform case took 260.61 seconds; a separate live API request took 251.09 seconds. The T4 long case took 65.46 seconds, about 4x faster. Hardware alone does not establish improved accuracy.

Initial Qwen3 8B greedy / v2: 12/16, long case 49.926 seconds on T4. Round-three v3: 7B and 8B thinking both 15/16; development critical checks 170/173 and 164/173 respectively. Neither candidate cleared the original gate.

Latest concise v4: 7B 4/16, 8B greedy 7/16, 8B thinking 6/16. Public v3-audit totals across the eight excerpts: v2/7B 311/330; v4/7B 279/330; v4/8B greedy 311/330; v4/8B thinking 304/330. These are selected critical checks, not full extraction or population accuracy. Equal public totals can conceal serious grouping/security regressions.

Historical evidence: ../2026-11-25-7b-baseline/summary.json, ../2026-11-24-t4/summary.json, ../2026-11-25-round3/results/, ../2026-11-25-simple-v4-saved/results/. Local acceptance provenance is in docs/phase-acceptance.md, v2 section.

## Evaluation independence

The original 16 cases are regression checks that guided earlier prompt development. Three of the 32 short-fixture sentences occur verbatim among v2's initial examples (backend communication, frontend collaboration and product requirement documents). None occurs verbatim in v5. This is another reason 16/16 is a regression gate, not an independent accuracy estimate or proof that 7B generalizes better than 8B. Both models need the same independent evaluation before a broader quality ranking.

## Frozen experiment

Saved run: https://www.kaggle.com/code/kananarora1/repoproof-accuracy-comparison?scriptVersionId=374139026

Same 7B Q4_K_M model, exact digest dae161e27b0e90dd1856c8bb3209201fd6736d8eb66298e75ed87571486f4364, pinned Ollama 0.40.14, GPU 0, greedy temperature 0 / seed 0, 4096 output tokens, shared 600-second extraction deadline and maximum two passes.

Both variants use the same current app, schema, deterministic recovery, tests and evaluator. The configured context ceiling is unchanged; the provider chooses an effective window from prompt size, so effective context tokens can differ and are logged per generation. Latencies also retain prompt-cache/order effects; this is not a hardware-isolated timing experiment. Only initial/review instructions and their version identifiers differ. Control instructions are extracted from the checksummed accepted v2 snapshot. This is a prompt-only control on current code, not a rerun of the entire old v2 application. Raw source manifests distinguish the two.

Candidate initial: 366 words, SHA b3c260aca733b8dd9c8a035be6a1dd3be87b7f629984856849521d63abca5a49. Review: 280 words, SHA ace4b10aea4214facc81087b85339160490ad90a3a332ee9a5bb8999522c8942. Control: 690 initial and 214 review words. Initial instructions are 47% shorter; the review is longer, so this is not a claim of halving total inference tokens.

The candidate gives explicit priority precedence and heading scope, distinguishes tool familiarity from employment tenure, retains independent AND / OR / duplicate rules, includes all lines and non-verifiable qualifications, distinguishes context from extractor attacks, and grounds all wording and names. One generic AND output example replaces the large repeated examples. No prompt edits after freezing or weakened assertions.

Each variant runs all original 16 assertions and the same eight already-seen public excerpts (330 critical checks). They are regression data, not an unseen holdout. Adoption requires all 16 originals and an improvement in the public checks; otherwise retain accepted v2.

## Additional full postings

corpus/fresh_full_jds_10.json contains ten complete source postings across ten identified companies from the previously downloaded LinkedIn dataset v13. Their source SHA, job/company IDs, collection version and original CSV row are retained. Corpus file SHA: 545aadecfd03209238ea2404e0c0eaec26449e668702068a57128283638f348e.

This is a deliberate mix of short technical, business, healthcare and manufacturing postings, not a representative random sample. Original text is unchanged, including concatenated bullets and placeholder fields in one posting. The set has 402 fixed-denominator critical checks. Selected critical checks were authored before any outputs on these cases; they are not exhaustive human-reviewed gold. Mixed lines avoid misleading blanket category/priority expectations. Preserve all ten sources outside future SFT data.

The fallback notebook uses the exact accepted v2 application snapshot, not the current experiment app, on the same 7B model in Kaggle. It runs these ten postings without prompt tuning. No training or production deployment is part of this experiment.
