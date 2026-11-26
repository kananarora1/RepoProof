# JD data for a future SFT pilot

No training has started. These downloads provide source text and an auxiliary annotation
reference, not reviewed RepoProof targets. Keep benchmark cases out of training.

## Available locally

### 123,849 LinkedIn postings (primary raw-text pool)

Publisher: Arsh Koneru, [LinkedIn Job Postings 2023–2024](https://www.kaggle.com/datasets/arshkon/linkedin-job-postings),
version 13, updated 2024-08-19. The publisher lists **CC BY-SA 4.0**.
The metadata snapshot is `arshkon__linkedin-job-postings.metadata.json`.

The public `postings.csv` archive was downloaded without an API token. Its SHA-256 is
`f0cf1c6f4e2c61a3340bb0b688481817a88df0023e39997098ad3436de67dce1`;
the local original archive is `/tmp/repoproof-jd-data/postings-v13.download` (153,716,294 bytes).
The CSV contains 123,849 records: seven blank descriptions and 16,314 repeated descriptions
leave **107,528 unique nonblank descriptions**. Comparison ignores Unicode compatibility,
casing and whitespace; saved JD text preserves its decoded CSV contents exactly.

`samples/linkedin_unlabeled_1000.jsonl` is a deterministic, seed-17 reservoir sample of
1,000 unique descriptions, with no role or programming-language filter. It contains 811
identified company IDs; 19 records have no company ID. Every record retains source version,
CSV record number, job/company identifiers, title, original JD, text hash and explicit
`annotation_status: unlabeled`. The manifest records counts and hashes.

960 sampled descriptions fit the current character, UTF-8 byte and nonblank-line budgets;
40 oversized records remain intact and are flagged. That flag checks size only, not the
complete API input policy. No truncation, normalization of saved text, generated labels or
train/dev/test allocation has been applied. This is an annotation pool, not an SFT dataset.
The sample is general job data, so a backend-only evaluation would not represent its breadth.

Reproduce from the project root (Python standard library only):

```sh
curl --fail --location --output /tmp/repoproof-postings-v13.zip \
  'https://www.kaggle.com/api/v1/datasets/download/arshkon/linkedin-job-postings/postings.csv?datasetVersionNumber=13'
python3 benchmarks/jd_data/prepare_sample.py /tmp/repoproof-postings-v13.zip \
  benchmarks/jd_data/samples/linkedin_unlabeled_1000.jsonl
```

The sampler reads only the named ZIP member, rejects unexpected columns/oversized CSV files,
counts malformed rows, and verifies the archive through a complete read. The manifest makes
source changes observable. Raw text downloads are excluded from Git; provenance is retained.
See `samples/ATTRIBUTION.md` for attribution and license links. A publisher's collection
license is not independent verification of rights to every underlying employer's text.

### SkillSpan (annotated skill/knowledge spans)

Downloaded from the [authors’ Hugging Face distribution](https://huggingface.co/datasets/jjzha/skillspan),
revision `33062e6bd0e03a5e01ae299ce0518f4613ef4298`, whose card lists **CC BY 4.0**.
Files and SHA-256 hashes are recorded in `skillspan_download.manifest.json`.
Local originals are under `skillspan_reference/`:

- `train.json`: 4,800 sentences, 140 `(source, idx)` groups.
- `dev.json`: 3,174 sentences, 58 groups.
- `test.json`: 3,569 sentences, 65 groups.

These are sentence records, **not 11,543 whole JDs**. Fields contain tokens and BIO tags
for skills and knowledge. They do not label RepoProof priority, category, verifiability,
source coverage, grouping, negation or full-document constraints. Joining tokens would not
recover the original formatting or valid original character offsets. Use as an annotation
reference or separate auxiliary task; do not silently treat it as RepoProof gold.

Original splits are preserved. IDs restart by split, so identify records using
`(split, source, idx)` and keep sentences from a job together. The
[paper](https://aclanthology.org/2022.naacl-main.366/) describes a larger three-source corpus;
only two sources are public in this distribution. The [original repository](https://github.com/kris927b/SkillSpan)
also has a software license; do not confuse that with the dataset card's listed license.

## Optional larger source

[Asaniczka’s 1.3M LinkedIn Jobs & Skills](https://www.kaggle.com/datasets/asaniczka/1-3m-linkedin-jobs-and-skills-2024),
version 2, updated 2024-02-08, lists **ODC-By**. Public metadata and its three-file listing
were verified and saved in `asaniczka__1-3m-linkedin-jobs-and-skills-2024.metadata.json`.
The files total about 6.19 GB uncompressed, including a 5.10 GB `job_summary.csv`.
This source has **not** been downloaded or inspected for full-JD fidelity. Skill lists are
not full extraction labels. The smaller inspected pool is sufficient for an initial pilot.

The 853-row `jacob-hugging-face/job-descriptions` collection was inspected but is not the
recommended primary pool: its displayed text has lost quantities/formatting, its responses
are generated rather than reviewed targets, and its card lists a different license.

## Before starting SFT

1. Fix the label contract using the existing schema and source-grounding rules. Write reviewed
   outputs for duties, qualifications, priorities, verifiability, concepts, AND/OR handling,
   duplicates, context and injection text. Do not use model outputs as unchecked gold.
2. Remove benchmark overlaps and cluster near-duplicate templates before dividing data.
   Use company/template groups, not a random row split; audit cross-split overlap.
3. Review a small, diverse pilot first. Include technical and nontechnical roles, headings,
   experience limits, negatives, alternatives, Unicode/formatting and long descriptions.
   Document reviewer disagreements and resolve ambiguous labeling rules before scaling.
4. Freeze a test split before training. Evaluate both the base and adapted model using the
   same concise prompt, schema, decoding profile and deterministic validation. Report
   individual field errors as well as strict case scores; do not train on reserved tests.

These are preparation steps, not a claim that more data alone will resolve every failure.
