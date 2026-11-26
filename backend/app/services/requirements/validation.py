import re
import unicodedata
from dataclasses import dataclass
from uuid import uuid4

from app.core.source_text import source_lines
from app.schemas.requirements import (
    CandidateExtraction,
    CandidateSource,
    ExtractionCoverage,
    ExtractionStatus,
    IgnoredSource,
    Requirement,
    SourceSpan,
)


class GroundingError(ValueError):
    """Model output cannot be anchored to the supplied job description."""


@dataclass
class ValidatedExtraction:
    status: ExtractionStatus
    requirements: list[Requirement]
    ignored: list[IgnoredSource]
    coverage: ExtractionCoverage
    warnings: list[str]


def normalize_term(text: str) -> str:
    # Preserve meaningful punctuation in terms such as C++, C#, and .NET.
    return " ".join(unicodedata.normalize("NFKC", text).casefold().split())


def substantive(char: str) -> bool:
    return not char.isspace() and not unicodedata.category(char).startswith("P")


def validate_extraction(text: str, candidate: CandidateExtraction) -> ValidatedExtraction:
    lines = {line.number: line for line in source_lines(text)}
    covered = {number: [False] * len(line.text) for number, line in lines.items()}
    warnings: set[str] = set()

    def resolve(source: CandidateSource) -> SourceSpan:
        line = lines.get(source.line)
        if line is None:
            raise GroundingError("invalid_source_reference")
        quote = line.text if source.quote is None else source.quote
        if not quote.strip():
            raise GroundingError("invalid_source_reference")
        start = line.text.find(quote)
        if start < 0:
            raise GroundingError("invalid_source_reference")
        if line.text.find(quote, start + 1) >= 0:
            warnings.add("ambiguous_quote_location")
        end = start + len(quote)
        covered[source.line][start:end] = [True] * (end - start)
        return SourceSpan(
            line=source.line,
            start_char=line.start_char + start,
            end_char=line.start_char + end,
            quote=quote,
        )

    requirements = []
    by_key = {}
    labels: dict[str, set[tuple[str, str, str]]] = {}
    duplicates = 0

    def grounded_text(value: str, sources: list[SourceSpan]) -> str:
        if not value.strip():
            raise GroundingError("unsupported_requirement_text")
        if any(value in source.quote for source in sources):
            return value
        # Restore only unambiguous letter casing from already exact source quotes.
        # No word changes, whitespace repair, or invented connective words are allowed.
        matches = {
            match.group(0)
            for source in sources
            for match in re.finditer(re.escape(value), source.quote, re.IGNORECASE)
        }
        if len(matches) != 1:
            raise GroundingError("unsupported_requirement_text")
        warnings.add("source_casing_restored")
        return matches.pop()

    for item in candidate.requirements:
        sources = [resolve(source) for source in item.sources]
        original_text = grounded_text(sources[0].quote if item.text is None else item.text, sources)
        concepts = []
        for term in item.technical_terms:
            # Models sometimes lowercase a name while copying it. Apply the same
            # unambiguous case-only restoration as requirement fragments.
            normalized = normalize_term(grounded_text(term, sources))
            if normalized not in concepts:
                concepts.append(normalized)
        verifiability = item.verifiability
        if item.category in {"soft_skill", "education", "certification"}:
            if verifiability != "not_reliably_verifiable":
                warnings.add("verifiability_downgraded")
            verifiability = "not_reliably_verifiable"
        if verifiability == "uncertain":
            warnings.add("uncertain_verifiability")
        normalized_text = normalize_term(original_text)
        classification = (item.category, item.priority, verifiability)
        labels.setdefault(normalized_text, set()).add(classification)
        key = (normalized_text, *classification)
        if key in by_key:
            existing = by_key[key]
            existing.sources.extend(s for s in sources if s not in existing.sources)
            existing.technical_concepts.extend(
                c for c in concepts if c not in existing.technical_concepts
            )
            duplicates += 1
        else:
            requirement = Requirement(
                requirement_id=uuid4(),
                position=0,
                text=original_text,
                category=item.category,
                priority=item.priority,
                verifiability=verifiability,
                technical_concepts=concepts,
                sources=sources,
            )
            requirements.append(requirement)
            by_key[key] = requirement
    if any(len(variants) > 1 for variants in labels.values()):
        warnings.add("conflicting_requirements")
    requirements.sort(key=lambda item: min(source.start_char for source in item.sources))
    for position, requirement in enumerate(requirements, start=1):
        requirement.position = position
        requirement.sources.sort(key=lambda source: (source.start_char, source.end_char))

    ignored = []
    default_explanations = {
        "context": "Marked as context or a section heading.",
        "uncertain": "Marked as ambiguous; review the original source.",
        "instruction": "Marked as an untrusted instruction directed at the extractor.",
    }
    for item in candidate.ignored:
        ignored.append(
            IgnoredSource(
                source=resolve(item.source),
                reason=item.reason,
                explanation=item.explanation or default_explanations[item.reason],
            )
        )
        if item.reason != "context":
            warnings.add(
                "ambiguous_source" if item.reason == "uncertain" else "untrusted_instructions_seen"
            )

    unassigned = []
    total = accounted = 0
    for number, line in lines.items():
        mask = covered[number]
        total += sum(substantive(char) for char in line.text)
        accounted += sum(
            mark and substantive(char) for mark, char in zip(mask, line.text, strict=True)
        )
        start = 0
        while start < len(line.text):
            if mask[start]:
                start += 1
                continue
            end = start + 1
            while end < len(line.text) and not mask[end]:
                end += 1
            quote = line.text[start:end]
            if any(substantive(char) for char in quote):
                unassigned.append(
                    SourceSpan(
                        line=number,
                        start_char=line.start_char + start,
                        end_char=line.start_char + end,
                        quote=quote,
                    )
                )
            start = end
    if unassigned:
        warnings.add("unassigned_source_text")
    coverage = ExtractionCoverage(
        lines_total=len(lines),
        substantive_characters=total,
        accounted_characters=accounted,
        lines_with_requirements=len({source.line for r in requirements for source in r.sources}),
        lines_with_ignored_text=len({item.source.line for item in ignored}),
        coverage_complete=not unassigned,
        duplicates_removed=duplicates,
        unassigned=unassigned,
    )
    status: ExtractionStatus = "completed_with_limitations" if warnings else "completed"
    if not requirements and unassigned:
        status = "failed"
    return ValidatedExtraction(status, requirements, ignored, coverage, sorted(warnings))
