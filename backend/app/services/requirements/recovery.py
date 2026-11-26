"""Select grounded output to retain and source lines needing one bounded review."""

from pydantic import ValidationError

from app.core.source_text import source_lines
from app.schemas.requirements import CandidateExtraction
from app.services.requirements.validation import GroundingError, normalize_term, validate_extraction


def restore_whole_line_text(
    text: str, candidate: CandidateExtraction
) -> tuple[CandidateExtraction, list[int]]:
    """Restore grounded lone fragments from their full citations; retain real splits."""
    lines = {line.number: line for line in source_lines(text)}
    fragments: dict[int, set[str]] = {}
    valid_items = set()
    for index, item in enumerate(candidate.requirements):
        try:
            primary = item.model_copy(update={"technical_terms": []})
            validate_extraction(text, CandidateExtraction(requirements=[primary], ignored=[]))
        except (GroundingError, ValidationError):
            # Never hide invented text or an invalid citation by replacing it with source text.
            continue
        valid_items.add(index)
        for source in item.sources:
            fragment = normalize_term(item.text or lines[source.line].text)
            fragments.setdefault(source.line, set()).add(fragment)

    restored, requirements = set(), []
    for index, item in enumerate(candidate.requirements):
        if index in valid_items and item.text is not None:
            source = item.sources[0]
            line = lines[source.line]
            if (
                len(fragments[source.line]) == 1
                and (source.quote is None or source.quote == line.text)
                and item.text != line.text
            ):
                try:
                    first_source = item.model_copy(
                        update={"technical_terms": [], "sources": [source]}
                    )
                    validate_extraction(
                        text, CandidateExtraction(requirements=[first_source], ignored=[])
                    )
                except (GroundingError, ValidationError):
                    # Text grounded only in a later citation cannot justify copying the first.
                    requirements.append(item)
                    continue
                # None already means 'copy the complete first source' in our schema.
                item = item.model_copy(update={"text": None})
                restored.add(source.line)
        requirements.append(item)
    return CandidateExtraction(requirements=requirements, ignored=candidate.ignored), sorted(
        restored
    )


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


def grounded_review_terms(
    text: str, candidate: CandidateExtraction
) -> tuple[CandidateExtraction, int]:
    """Retain primary facts strictly; omit unsupported auxiliary keywords with a warning."""
    requirements, removed = [], 0
    for item in candidate.requirements:
        primary = item.model_copy(update={"technical_terms": []})
        # A bad quote or invented requirement is fatal, regardless of its keywords.
        validate_extraction(text, CandidateExtraction(requirements=[primary], ignored=[]))
        terms = []
        for term in item.technical_terms:
            try:
                validate_extraction(
                    text,
                    CandidateExtraction(
                        requirements=[item.model_copy(update={"technical_terms": [term]})],
                        ignored=[],
                    ),
                )
                terms.append(term)
            except GroundingError:
                removed += 1
        requirements.append(item.model_copy(update={"technical_terms": terms}))
    return CandidateExtraction(requirements=requirements, ignored=candidate.ignored), removed
