# Green annotations converted for RepoProof dataset preparation

This package contains sentence-level entity SFT pairs and full-RepoProof review drafts.
No training or model-generated labeling was performed during conversion.

## Files and intended use

- `entity_sft_train.jsonl`, `entity_sft_validation.jsonl`, `entity_sft_test.jsonl` contain
  chat-style `messages` pairs for **auxiliary entity extraction**, preserving the source
  Skill, Qualification, Experience, Occupation and Domain annotations. They also retain
  tokens, BIO tags, exact span offsets, source record references and grouping metadata.
  These pairs are suitable in form for an entity-extraction SFT task; their labels retain
  the quality and scope limitations of the source corpus.
- `repoproof_review_train.jsonl`, `repoproof_review_validation.jsonl` and
  `repoproof_review_test.jsonl` use the RepoProof annotation-record shape. They retain
  whole sentences and prefill source skill spans, with category/priority/verifiability
  explicitly null, `reviewed: false` and a list of required reviews. The provisional
  single requirement must also be reviewed for context and AND/OR grouping. It is not
  a claim that every sentence is a requirement. No missing gold labels were invented.
- `quarantine.jsonl` records invalid annotations, conflicting duplicates, upstream-test
  overlap and RepoProof-benchmark overlap. No automatic BIO repair or majority-label
  selection was applied to conflicts.
- `manifest.json` contains exact counts, source revision, checksums, grouping rules and
  limitations. The source manifest and original license are included.

**The current full-RepoProof SFT notebook cannot take the entity-only files unchanged.**
They have an `entities` target, rather than complete `requirements`/`ignored` labels.
Full-contract drafts must be reviewed and validated before entering that notebook;
its unreviewed-data checks remain in place. `null` means unknown, never `unspecified`.
Do not turn `O` tokens into ignored context. They may contain real duties or qualifiers.

## Text and offsets

The source CSV supplies tokens, not original job documents or original character offsets.
`text`/`job_description` is an explicit reconstruction: tokens joined by one space.
Original tokens, case, punctuation, symbols and BIO tags are retained. Offsets are Unicode
codepoints, zero-based and end-exclusive, **relative to that reconstructed sentence**.
They do not claim to address the original raw job posting. This corpus does not supply
section-heading context or source company/document identities in these CSVs.

## Splits and leakage precautions

The upstream `df_testset.csv` stays test-only. Training-side duplicates with conflicting
labels are quarantined; consistent duplicates merge source references. Normalized text
duplicates, numeric-template variants and near-duplicate sentences with at least 90%
Jaccard overlap of word 4-grams share a connected group. Training-side groups touching
upstream test sources or matching known RepoProof benchmark fingerprints are excluded.
Validation receives a deterministic 10% of the remaining groups (seed 17).

Grouping changes only split assignment; quantities and source text are never normalized
in the examples. These checks do not detect all paraphrases and cannot establish company
or document independence when the source omits those IDs. Test/validation records must
not be included in subsequent training or treated as untouched tests after tuning on them.

## Source and attribution

Thomas AF Green, Diana Maynard and Chenghua Lin, **Development of a Benchmark Corpus to
Support Entity Recognition in Job Descriptions**, LREC 2022, pages 1201–1208.
[Source repository](https://github.com/acp19tag/skill-extraction-dataset), revision
`ca1eadd2885a277853b01f0ec96fc89094adf71e`, listed
[Creative Commons Attribution 4.0 International](https://creativecommons.org/licenses/by/4.0/).
The source authors credit the original job descriptions to Kaggle user airiddha.

The converted labels come from the authors' **preprocessed** CSVs, derived from crowd
annotations. Their repository also contains heuristic preprocessing. This conversion
preserves the provided labels rather than claiming they are independently adjudicated
human gold or re-running that preprocessing. Changes here: BIO-to-span decoding,
explicit text reconstruction, deduplication, overlap filtering, grouped splitting,
chat-pair serialization and unreviewed RepoProof draft scaffolds. Retain attribution,
the source link and the license with redistributed copies. No endorsement is implied.
