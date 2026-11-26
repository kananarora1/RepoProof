"""A CPU notebook for keeping manual labels in saved notebook source, not kernel memory."""

import json
from pathlib import Path


def notebook():
    def cell(kind, text):
        value = {"cell_type": kind, "metadata": {}, "source": text.splitlines(keepends=True)}
        if kind == "code":
            value.update(execution_count=None, outputs=[])
        return value

    return {
        "nbformat": 4, "nbformat_minor": 5,
        "metadata": {"kernelspec": {"display_name": "Python 3", "language": "python", "name": "python3"}},
        "cells": [
            cell("markdown", """# Review JD labels in your browser — CPU only

Keep this notebook private. Attach annotation_tasks_50.jsonl as a private dataset and
set TASKS_PATH below. Run the next two cells to display one JD and its source line IDs.
Change RECORD_INDEX to inspect other JDs. Do not edit the original text or line IDs.

Write reviewed targets in the ANNOTATIONS dictionary, keyed by the displayed record ID.
Each value needs reviewer and target (requirements and ignored arrays). Keep all entries
in that cell: they are saved with notebook source, rather than only in temporary memory.
The separate format example and annotation guide explain the fields. Do not mark a
record reviewed until every duty, qualification, condition and ignored line is checked.

Use GROUP_OVERRIDES to put shared near-duplicate templates into one group, even across
companies. Default groups use company IDs. The exporter does not infer duplicates or
prove that labels are correct; the training notebook performs deterministic validation.

After adding labels, choose **Save Version → Save & Run All** with accelerator **None**.
Download reviewed.jsonl from that saved version's Output tab. You can repeat this to save
partial progress; training requires at least ten reviewed examples and five groups for
a setup pilot. That minimum does not establish useful accuracy. Aim for a substantially
larger, diverse reviewed set before judging SFT quality.
"""),
            cell("code", '''import hashlib, json
from pathlib import Path
TASKS_PATH = "/kaggle/input/repoproof-jd-annotation/annotation_tasks_50.jsonl"
tasks = [json.loads(line) for line in Path(TASKS_PATH).read_text().splitlines() if line.strip()]
assert len({row['id'] for row in tasks}) == len(tasks), 'Duplicate record IDs'
assert all(hashlib.sha256(row['job_description'].encode()).hexdigest()==row['text_sha256'] for row in tasks)
print('Loaded',len(tasks),'unlabeled tasks. No model calls and no training.')
'''),
            cell("code", '''RECORD_INDEX = 0
row = tasks[RECORD_INDEX]
print('Record ID:',row['id'],'Group:',row['group_id'])
for line in row['source_lines']: print(str(line['line'])+': '+line['text'])
'''),
            cell("code", '''# Add one entry per JD after you have reviewed its target.
# "displayed-record-id": {"reviewer": "your name", "target": {"requirements": [...], "ignored": [...]}}
ANNOTATIONS = {}

# If multiple companies share a near-duplicate JD template, use the same override group.
GROUP_OVERRIDES = {}
'''),
            cell("code", '''known = {row['id'] for row in tasks}
assert not (set(ANNOTATIONS)|set(GROUP_OVERRIDES))-known, 'Unknown record ID'
reviewed = []
for original in tasks:
    if original['id'] not in ANNOTATIONS: continue
    annotation = ANNOTATIONS[original['id']]
    assert set(annotation)=={'reviewer','target'}, 'Each annotation needs reviewer and target'
    assert isinstance(annotation['reviewer'],str) and annotation['reviewer'].strip(), 'Reviewer required'
    assert isinstance(annotation['target'],dict) and set(annotation['target'])=={'requirements','ignored'}
    reviewed.append({**original,**annotation,'reviewed':True,
                     'group_id':GROUP_OVERRIDES.get(original['id'],original['group_id'])})
assert reviewed, 'No labels yet. Fill ANNOTATIONS after reviewing the JDs.'
output = Path('/kaggle/working/reviewed.jsonl')
output.write_text(''.join(json.dumps(row,ensure_ascii=False)+'\\n' for row in reviewed))
print('Saved',len(reviewed),'reviewed records. Download reviewed.jsonl from the saved version Output tab.')
'''),
        ],
    }


if __name__ == "__main__":
    path = Path(__file__).with_name("label_jds_in_browser.ipynb")
    path.write_text(json.dumps(notebook(), indent=2))
    print(path)
