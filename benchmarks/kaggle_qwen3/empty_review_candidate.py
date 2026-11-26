"""Experimental empty-result review policy; not enabled in the backend.

The GPU comparison recovered duties but increased context false positives.
Keep this policy isolated for reproducibility rather than adopting it by default.
"""

from pydantic import ValidationError

from app.core.source_text import source_lines
from app.schemas.requirements import CandidateExtraction
from app.services.requirements.validation import GroundingError, validate_extraction


def review_targets(
    text: str, candidate: CandidateExtraction
) -> tuple[CandidateExtraction, set[int]]:
    actual = {line.number for line in source_lines(text)}
    requirements, ignored, targets = [], [], set()
    for item in candidate.requirements:
        try:
            validate_extraction(text, CandidateExtraction(requirements=[item], ignored=[]))
            requirements.append(item)
        except (GroundingError, ValidationError):
            targets.update(source.line for source in item.sources if source.line in actual)
    for item in candidate.ignored:
        try:
            validate_extraction(text, CandidateExtraction(requirements=[], ignored=[item]))
            ignored.append(item)
        except (GroundingError, ValidationError):
            if item.source.line in actual:
                targets.add(item.source.line)
    valid = CandidateExtraction(requirements=requirements, ignored=ignored)
    targets.update(source.line for source in validate_extraction(text, valid).coverage.unassigned)
    # Complete source accounting can hide an entirely missed job description.
    # Recheck empty results once; keep extractor-directed instructions excluded.
    if not requirements:
        targets.update(item.source.line for item in ignored if item.reason != "instruction")
    # A merged requirement must be reviewed as a whole, including all of its source lines.
    while True:
        expanded = targets | {
            source.line
            for item in requirements
            if targets.intersection(source.line for source in item.sources)
            for source in item.sources
        }
        if expanded == targets:
            break
        targets = expanded
    preserved = CandidateExtraction(
        requirements=[
            item
            for item in requirements
            if not targets.intersection(source.line for source in item.sources)
        ],
        ignored=[item for item in ignored if item.source.line not in targets],
    )
    return preserved, targets
