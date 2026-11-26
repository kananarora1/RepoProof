# Empty-result recovery: controlled v2 experiment

Status: GPU comparison completed. Candidate not adopted as the backend default because context false positives increased.

Saved run: https://www.kaggle.com/code/kananarora1/repoproof-accuracy-comparison?scriptVersionId=374365828

## Problem and component

The v2 model returned no requirements for several complete postings, yet classified all source text as context. Grounding and coverage checks correctly found no missing source references, so the old recovery policy accepted those empty results without a second look. Source accounting alone cannot establish semantic completeness.

The isolated candidate changes only `review_targets`: when no grounded requirements survive, valid ignored context/uncertain lines join the existing review targets. Already identified extractor instructions remain preserved and excluded. The existing single review generation can still label genuine company-only content as context. It uses the same shared deadline and two-pass maximum; failures preserve the original input and return an explicit failed extraction.

The database, API schema, provider and v2 initial/review instructions are unchanged. Target IDs use a Python set to avoid reviewing a line twice. No role, keyword, industry or programming-language filter is introduced. This first component addresses empty missed extractions; nonempty omissions and unsupported priorities remain separate accuracy work.

## Controlled evaluation

Both variants use the pinned accepted v2 application snapshot and Qwen2.5-Coder 7B Q4_K_M on T4 GPU 0. Only the `review_targets` function differs. Source-isolation tests verify the frozen submitted source hashes, remove the single new conditional from the candidate AST and verify the rest equals the accepted baseline; all other application files and original assertions are byte-identical. Input source hashes are frozen in `empty_review_v1.freeze.json`.

Each variant runs all 16 original regressions and 18 previously evaluated sources (eight public excerpts plus ten complete collected postings, 732 selected critical checks). These are development/regression data. Five additional complete postings across five distinct companies are validation inputs (107 selected critical checks), frozen after the policy was chosen and before outputs. Their selected agent-authored checks are not exhaustive expert-reviewed gold or a representative accuracy estimate. Packed mixed-priority lines avoid blanket classification expectations.

The gate is all 16 originals passing, development checks improving and validation checks not regressing. No label edits during the run or automatic production deployment. All benchmark texts and job IDs must remain outside future SFT.

## Verification

Before GPU inference, 141 combined backend and harness tests passed. After isolating the candidate, 135 focused backend/harness/policy tests passed again, including context-only, instruction isolation, exact citations, the shared deadline, explicit failures, source hash preservation and durable archives. The nine experimental policy cases now run only in the benchmark suite with a scoped pytest monkeypatch; the production service retains its previous review policy.

The notebook prints COMPARISON_JSON in its saved logs and retains raw generations, final manifests, audits and input snapshots in a ZIP. This avoids requiring repeated inference or successful ZIP download just to inspect aggregate outcomes.

## Training-data separation

Rebuilt SFT bundles now reserve the additional ten development postings and five validation postings, extending the existing reserve list from 24 to 39 texts. The bundle integrity check passed. Existing downloaded notebooks must be rebuilt before a later training run to receive these exclusions. No SFT notebook was regenerated or trained in this experiment.

## Measured results and decision

The saved run completed successfully in 1,583.3 seconds. Both variants passed all 16 original regression assertions.

- Previously seen development sources: control **598/732 (81.7%)**, candidate **665/732 (90.8%)**.
- Eight public excerpts within that set: **311/330 → 312/330**.
- Ten complete postings within that set: **287/402 → 353/402**.
- Five additional validation postings: **72/107 (67.3%) → 86/107 (80.4%)**. Three improved and two tied on the selected checks.
- Missing requirement-line checks fell **19 → 4** in development and **6 → 2** in validation.
- Priority failures fell **37 → 18** in development, but remained **1 → 1** in validation. Missing requirements can also fail priority checks; this is not evidence of a general priority fix.
- Context falsely extracted as requirements increased **6 → 9** in development and **1 → 6** in validation.
- Validation median extraction time increased **17.681 → 22.796 seconds**. Development medians, including original fixtures, were **12.6685 → 17.0695 seconds**.

The predeclared aggregate gate passed, but inspection exposed a material precision regression. In the housekeeping posting (`validation_3891273788`), the candidate recovered the missing duty/qualification lines while also extracting context lines 21, 25, 29, 31, 33 and 35. These cover confidentiality, company messaging and recruitment slogans. Its required qualification on line 17 also retained a priority error. The entry-level IT training advertisement (`linkedin_3891071402`) remained empty after review. The parts-inspector posting (`linkedin_3884800882`) returned five requirements in both variants. This component is therefore **not ready to adopt**.

`empty_review_candidate.py` preserves the exact candidate function for reproducibility; the builder overlays that function into the frozen v2 application. The experimental service tests live in `test_empty_review_policy.py`. The backend's automatic reopening of context was removed after this result. No backend image was rebuilt or deployed. Current working-tree prompt experiments are separate from the pinned v2 application evaluated here; this result does not validate them.

`observed_summary.json` records scores transcribed from the saved `COMPARISON_JSON` log and the individual housekeeping failure preview. Raw generations, final manifests, audits and source snapshots remain in the Kaggle output ZIP; that archive has not been downloaded locally.

The fresh control scored 287/402 on the ten full postings versus 275/402 in the earlier run despite greedy settings. Use this same-run control for the comparison; temperature zero alone does not guarantee identical outputs across runs. The small, partially annotated validation set cannot establish production accuracy. Its texts are now observed evaluation data and must remain reserved from training.

The next component should preserve the recovered duties while excluding company/benefit text, using separate validation sources before adoption. Nonempty omissions and general priority classification remain open. No phase is marked complete.
