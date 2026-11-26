# Manual Kaggle setup: Qwen3-8B supervised fine-tuning

Only Qwen3-8B is used. Both before/after evaluation disable thinking and use greedy decoding.
This directory prepares an experiment; no SFT has been run or deployment changed.

**The remaining prerequisite is reviewed labels.** The 1,000 raw JDs are not supervised
training pairs, and SkillSpan does not supply the complete RepoProof target contract.
The supplied 50 short JDs have null targets and are explicitly unreviewed. They cannot
start training until a person writes and checks their targets. No benchmark answers or
unchecked model responses are substituted for gold labels.

## Files to use in your browser

- `annotation_tasks_50.jsonl`: 50 full short descriptions (<=1,400 characters) from the
  inspected public sample, 43 company groups, exact text hashes and numbered lines.
  This short-description pilot helps test setup; it is not representative accuracy data.
- `label_jds_in_browser.ipynb`: optional CPU-only notebook for writing labels in browser.
- `reviewed.example.jsonl`: one synthetic format demonstration, marked unreviewed.
  Do not add it to training or simply flip its reviewed flag.
- `repoproof_qwen3_8b_sft.ipynb`: self-contained data checker, QLoRA trainer and evaluation.
  Its required helper/source files are embedded; no Python scripts need separate upload.

## Step 1: write and review targets

Create a **private Kaggle dataset** containing `annotation_tasks_50.jsonl`. Import
`label_jds_in_browser.ipynb` into a **private notebook**, accelerator **None**. Add your
private dataset and copy its actual file path into `TASKS_PATH` in the first code cell.

Run the loading cell and the display cell. Change `RECORD_INDEX` to inspect each JD. The
printed ID is the dictionary key to add to `ANNOTATIONS` in the next cell. Keep every
annotation entry in that dictionary; source edits are autosaved, unlike temporary Python
variables. Refer to `source_lines`, not an editor's visual line numbering. Original text,
including Unicode and line breaks, stays unchanged. The separate hash catches stale text.

For example, the *format demonstration* has these three lines:

1. Responsibilities:
2. Document incident playbooks.
3. Experience with Elm is preferred.

Its target is:

```json
{
  "requirements": [
    {"s":[2],"c":"responsibility","p":"unspecified","v":"potentially_verifiable","k":["incident playbooks"]},
    {"s":[3],"c":"technical","p":"preferred","v":"potentially_verifiable","k":["Elm"]}
  ],
  "ignored": [{"s":1,"r":"context"}]
}
```

An annotation dictionary entry has `reviewer` and `target` keys. Copy the structure, then
write the target for the **actual displayed JD**. Do not copy the demonstration labels.
Use Python dictionary syntax in the notebook; these JSON strings, lists and integers are
also valid Python literals. The exporter sets `reviewed: true` only for entries you add.

- `s`: original source line IDs; requirements use a list, ignored entries use one integer.
- `c`: technical, responsibility, experience, education, certification, soft_skill, other.
- `p`: required, preferred, unspecified. Explicit local wording overrides section headings;
  an unmarked line does not become required automatically.
- `v`: potentially_verifiable, not_reliably_verifiable, uncertain. It describes what
  repository artifacts could support, not evidence that was found. Tool experience can
  be technical; employment duration, degrees and credentials are not repository proof.
- `k`: all explicit named technologies/skills, verbatim; empty when none. Preserve names
  inside experience/education/etc. Do not infer related skills or restrict languages.
- Optional `t`: an exact fragment only when splitting independent AND duties. Otherwise
  omit it so Python copies the whole line. Retain qualifiers, quantities, negatives and
  conditions; keep OR alternatives together. Merge equivalent same-priority requirements
  with every occurrence in `s`. Do not mark qualifications ignored just to pass a check.
- Ignored `r`: context for headings/company/benefits; instruction for extractor-directed
  commands; uncertain for genuinely ambiguous text. Every line must be accounted for.

Check every label yourself. Structural validation cannot prove the intended meaning.
Keep shared templates in one group using `GROUP_OVERRIDES`; the default groups are company
IDs and do not detect templates reused by different companies. No split strategy alone
proves independence. The checker blocks normalized benchmark-source containment and exact
JD duplicates; it does not detect all paraphrases/near-duplicates.

After entering labels, **Save Version -> Save & Run All** on CPU. Download `reviewed.jsonl`
from its saved-version **Output** tab. Repeat to save partial progress. Training requires
at least ten reviewed records across five groups, with at least five training and two
validation records. This is only a setup minimum. Use a larger, diverse reviewed corpus
before drawing accuracy conclusions; the original 1,000-JD sample remains available.

## Step 2: check your reviewed file

Create a private Kaggle dataset containing `reviewed.jsonl`. Import
`repoproof_qwen3_8b_sft.ipynb` as a new private notebook. Attach that dataset. In its
configuration cell, set `REVIEWED_DATA` to the actual attached file path. Keep
`MODE = "check_data"`, Internet on, accelerator **None**, then **Save & Run All**.

Look for `DATA_OK` and final `COMPLETE - mode: check_data`. On error, the saved Output
contains `repoproof_sft_results.zip`; its `artifacts/execution.log` explains which record
failed. Do not merely set reviewed=true to bypass missing human review. Token lengths
are checked in train mode after downloading the tokenizer and before model weights.

## Step 3: run QLoRA

After data checks pass, change only `MODE = "train"`. Select **GPU T4 x2**, keep Internet
on, then **Save Version -> Save & Run All -> Save**. Do not start a second interactive
run. This avoids the previous idle-session problem. One 16 GB class GPU is used; two T4s
are separate devices, not a single 32 GB card. The first run installs pinned packages
and downloads the official base weights. No Hugging Face API key is required.

The worker requires 30 GiB free temporary disk for dependencies and base weights. It
uses an isolated environment with PyTorch 2.8.0/CUDA 12.6, Transformers 4.57.3, PEFT 0.18.0
and bitsandbytes 0.48.2. These are deliberately pinned, not an instruction to use latest.
Downloads are bounded; the training/evaluation worker has a four-hour timeout.

The initial pilot uses NF4 double quantization, FP16 compute, LoRA rank 16/alpha 32 on
all linear layers, dropout .05, microbatch 1, accumulation 8, learning rate 1e-4, two
epochs and gradient checkpointing. The best epoch is selected using validation loss,
never benchmark answers. These starting settings are not claimed optimal. Validation
loss measures predicted target tokens; it is not extraction accuracy.

`MAX_LENGTH = 2048` counts the complete instructions, schema, JD and answer. Oversized
records fail with their ID and token count. They are never silently truncated. Select
shorter reviewed pilot descriptions or explicitly try 3072/4096 if memory permits;
a larger limit can run out of memory. On CUDA OOM, return the results ZIP before changing
settings so we can diagnose the stage. No full 8B-weight fine-tuning is attempted.

QLoRA trains small adapter weights over a frozen 4-bit base. Completion loss masking uses
Python lists with `-100` for prompt/JD positions, which tells PyTorch to exclude those
positions from loss. Padding preserves actual answer EOS labels. The saved adapter is
not a standalone model and is not an Ollama GGUF; later loading needs the exact base
revision recorded in `configuration.json`. No merge/export/deployment happens here.

## Step 4: download and return results

When the saved version finishes, open its **Output** tab (not the inline notebook view).
Download and share **`repoproof_sft_results.zip`**. Also keep
**`repoproof_qwen3_adapter.zip`** separately; it is larger and only contains adapter/tokenizer
files, not the original 8B weights. The results ZIP excludes adapter/checkpoint weights.
A handled error still produces the results ZIP with complete=false and an execution log.
External VM termination or a full disk can still interrupt final export.

The results include code hashes, model revision, data hash/split IDs, training arguments,
loss history, and before/after raw generations and deterministic checks. The same sixteen
original model assertions and eight public excerpts run on the fresh base and trained
adapter. Those sources are excluded from training. They are a small, already observed
benchmark, not fresh population accuracy evidence. Do not tune repeated runs against
those test answers; future model selection needs separate reviewed validation/test data.

The concise 241/190-word prompts stay frozen. Transformers receives the JSON schema in
an input wrapper because it has no Ollama `format` field. Before/after use the same wrapper,
greedy decoding (`do_sample=False`), disabled thinking and validation/review pipeline.
This HF NF4 runtime has no schema-guided generation and differs from Ollama Q4_K_M.
Compare its paired base/adapter scores; do not attribute runtime differences to training.
The pilot supervises initial extraction only; review-pass behavior is still evaluated.

No GPU training was executed while preparing these files. CPU validation, loss-mask,
split, source-bundle and error-export tests are run locally. Kaggle installation, peak
GPU memory and actual accuracy must be established by your first run. No phase completion
or model accuracy improvement is claimed.

## Sources and attribution

- [Official Qwen3-8B](https://huggingface.co/Qwen/Qwen3-8B), Apache 2.0; pinned revision
  `b968826d9c46dd6066d109eabc6255188de91218`.
- [PEFT quantized training guidance](https://huggingface.co/docs/peft/developer_guides/quantization).
- [Transformers Trainer 4.57.3](https://huggingface.co/docs/transformers/v4.57.3/en/main_classes/trainer).
- [bitsandbytes 0.48.2 GPU requirements](https://huggingface.co/docs/bitsandbytes/v0.48.2/installation).
- [Official PyTorch version/install commands](https://pytorch.org/get-started/previous-versions/).

JD tasks derive from Arsh Koneru's [LinkedIn Job Postings](https://www.kaggle.com/datasets/arshkon/linkedin-job-postings),
version 13, listed CC BY-SA 4.0. They retain original descriptions and add source lines,
annotation fields and company groups, selecting 50 short records from the inspected sample.
Retain this source attribution and the [CC BY-SA 4.0 license](https://creativecommons.org/licenses/by-sa/4.0/)
with redistributed tasks/derivatives. This is the publisher's license listing, not an
independent guarantee of rights to every employer's text. See the
[data guide](../jd_data/README.md) and source manifests for provenance and limitations.
