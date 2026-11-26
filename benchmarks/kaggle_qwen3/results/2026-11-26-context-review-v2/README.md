# Context-aware recovery review: second bounded iteration

Status: completed; rejected for adoption. No production changes.

Saved run: https://www.kaggle.com/code/kananarora1/repoproof-accuracy-comparison?scriptVersionId=374458949

## Change and scope

The previous empty-result review recovered duties but increased context false positives. This isolated candidate keeps that recovery policy and prepends one generic, 60-word eligibility rule to the accepted v2 review prompt: applicant duties/qualifications remain requirements; employer promises, benefits, recruitment slogans, confidentiality/EEO notices and posting identifiers remain context. Mixed lines containing real duties remain eligible. No keyword filter or programming-language restriction is introduced.

The accepted v2 initial prompt, model/digest, wire schema, original assertions, shared 600-second deadline and maximum two generations are unchanged. Prompt-version metadata distinguishes the candidate. No database, endpoint, backend default, model deployment or training change is included. All other application source files are byte-identical to the selected frozen v2 application. Current working-tree v4 prompt experiments are separate and are not validated by this benchmark.

## Frozen evaluation and acceptance

Both variants run all 16 original regressions, 23 previously observed JDs with 839 selected checks, and five additional complete postings with 157 selected checks. The previously evaluated five-posting validation set is now development data. New validation sources cover accounting, nursing, business systems, software management and warehouse work, from five companies absent from the prior fifteen full postings. Checks and source hashes were fixed before inference. They are partial agent-authored source checks, not exhaustive human-reviewed gold or population accuracy.

Acceptance requires both variants to pass all original assertions, improved aggregate checks and fewer missing requirement lines in both splits, and no increase in context false positives or priority failures in either split. Inspect individual case regressions and recovered wording as well. No output-guided prompt/label changes or automatic adoption.

## Tests and artifacts

30 local benchmark/policy/SFT harness checks passed, covering source isolation, unchanged initial instructions/assertions, fixed old annotations, exact validation spans and disjoint companies, review boundaries/deadlines/failures, and durable success/failure archives. Ruff passed for changed files. One existing pytest marker-registration warning occurred in the mocked SFT evaluation test; no model training or inference ran locally.

The frozen notebook is `repoproof_context_review_v2.ipynb`; its source and input hashes are in `context_review_v2.freeze.json`. The saved output retains raw generations, manifests, audits and source snapshots in `repoproof_context_review_v2_results.zip`. COMPARISON_JSON logs include error line IDs, so final metrics do not depend on a successful ZIP download.

Rebuilt SFT bundles reserve these five texts too (44 reserved evaluation texts total). Existing downloaded SFT notebooks require rebuilding to receive the exclusions; no SFT notebook was generated or trained here.


## Results and decision

The saved run completed successfully in **2,060.7 seconds**. Both variants passed **16/16** unchanged original assertions.

- Observed development: **670/839 (79.9%) → 773/839 (92.1%)**.
- Missing requirement-line failures: **25 → 4** in development.
- Development context false positives: **7 → 10**. New false positives are the Braze business introductory heading (line 1), IT training-track list (line 13), and financial-analyst title/footer (line 41).
- Development priority-check failures: **38 → 16**. These counts include omissions; they are not standalone priority accuracy.
- Separate validation: **111/157 (70.7%) → 111/157 (70.7%)**, identical scores on every posting. Missing lines stayed **6 → 6**, context false positives **1 → 1**, priority failures **3 → 3**.
- Validation median time: **35.798 → 39.317 seconds**. Development medians including originals: **14.701 → 18.122 seconds**.

The known housekeeping posting improved from **18/30 to 27/30** checks, with the two duty/qualification lines recovered. Its recruitment slogan on line 35 still became a requirement, and its explicit qualification priority remained wrong. The new validation set exposed uncorrected omissions: both software-manager qualification paragraphs and the warehouse duties paragraph were missing. Both variants also extracted the business-systems section heading as a requirement. This demonstrates that fixing observed examples did not establish general improvement.

The frozen acceptance gate **failed**: no validation gain, no decrease in validation omissions, and increased development context false positives. The candidate remains isolated in its notebook and specification. The backend, running image and selected baseline were not changed. No phase is marked complete; no further prompt iteration, deployment or training was started.

`observed_summary.json` retains exact per-case counts and error locations transcribed from the saved log. Its totals and error counts were checked arithmetically against the aggregate metrics. Raw generations and manifests remain in the saved Kaggle output archive; they have not been downloaded locally. All submitted source and annotation hashes remain unchanged.

For the next product slice, retrieval can be developed using reviewed requirement fixtures. Live extraction should remain provisional until completeness and classification improve on independently reviewed evaluation data. Repeated broad prompt edits on these same observed inputs would not supply that evidence.
