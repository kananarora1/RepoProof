# Green corpus conversion for RepoProof

The first dataset is built: **8,651 train / 959 validation / 336 test** entity-extraction
examples, plus the same number of full-RepoProof review drafts. The converter used no
LLM calls and did not start training. Outputs are in `output/green_repoproof_v1/`, with a
complete downloadable `output/green_repoproof_v1.zip`.

19,504 source-labeled entity spans were checked against their exact reconstructed text
and token ranges. All 9,970 original source sentence records are accounted for, including
merged duplicate references and quarantined records. Two consistent duplicate records
were merged; four records with conflicting annotations and eighteen training-side records
sharing an upstream test family were quarantined. Source test examples stayed test-only.
Train/validation/test have disjoint exported text/group identities. Nine focused tests,
project lint checks and an independent replay with identical data-file hashes passed.
The audit JSON next to the archive records integrity checks and its SHA-256.

## Use the correct output

- `entity_sft_*.jsonl` contains source-derived entity annotations serialized as chat pairs.
  This is an **auxiliary entity-extraction** task, not the complete RepoProof contract.
- `repoproof_review_*.jsonl` contains full-sentence annotation scaffolds with those source
  spans. Unknown category/priority/verifiability remain null, `reviewed` remains false,
  and context/grouping/concepts still require review. Existing training validation has
  not been bypassed. O-tagged words were not automatically made ignored context.

The current full-contract training notebook requires completed, reviewed targets. Do not
rename entity-only files to reviewed.jsonl and assume they supply missing labels. The
full [dataset README](dataset_README.md), also included in the ZIP, explains source quality,
text reconstruction, split limits and required attribution.

The source consists of preprocessed token annotations, not complete original JDs. Entity
offsets address a sentence reconstructed by joining the supplied tokens with one space;
they do not claim to recover original document character offsets. Original document and
company IDs are unavailable. Numeric templates and >=90% Jaccard word-4gram families are
grouped, but this cannot detect all paraphrases or establish company independence.

## Reproduce (Python standard library only)

From the project root:

```sh
python3 benchmarks/jd_data/green_conversion/fetch.py
python3 benchmarks/jd_data/green_conversion/convert.py
```

Sources are pinned to upstream commit `ca1eadd2885a277853b01f0ec96fc89094adf71e`;
`source_manifest.json` records URLs, lengths and SHA-256 hashes. Existing verified downloads
are reused. No downloaded repository code is executed. The converter rejects a nonempty
output directory so it cannot overwrite edits to review drafts; use `--output` with a fresh
directory when reproducing alongside existing results. `reserved_fingerprints.json` keeps
known RepoProof evaluation sources/lines out of training, including their detected families.

Tests cover strict BIO decoding, Unicode/symbol offsets, malformed continuations, sentence
boundaries, anchored duplicate conflicts, upstream-test/benchmark family exclusion,
untagged-text treatment and deterministic grouped splits. Quarantines retain the original
annotations for audit instead of silently repairing or selecting a conflicting label.
