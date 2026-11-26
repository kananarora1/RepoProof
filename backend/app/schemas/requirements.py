import unicodedata
from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, ValidationInfo, field_validator

from app.core.source_text import source_lines

Category = Literal[
    "technical", "responsibility", "experience", "education", "certification", "soft_skill", "other"
]
Priority = Literal["required", "preferred", "unspecified"]
Verifiability = Literal["potentially_verifiable", "not_reliably_verifiable", "uncertain"]
ExtractionStatus = Literal["completed", "completed_with_limitations", "failed"]
Term = Annotated[str, Field(min_length=1, max_length=100)]

CLASSIFICATION_CODES = {
    "category": {
        "T": "technical",
        "R": "responsibility",
        "X": "experience",
        "E": "education",
        "C": "certification",
        "S": "soft_skill",
        "O": "other",
    },
    "priority": {"R": "required", "P": "preferred", "U": "unspecified"},
    "verifiability": {
        "P": "potentially_verifiable",
        "N": "not_reliably_verifiable",
        "U": "uncertain",
    },
}


class StrictModel(BaseModel):
    model_config = ConfigDict(
        extra="forbid", strict=True, hide_input_in_errors=True, populate_by_name=True
    )

    @field_validator("*")
    @classmethod
    def valid_text(cls, value):
        if isinstance(value, str):
            if "\0" in value:
                raise ValueError("NUL characters are not supported")
            try:
                value.encode("utf-8")
            except UnicodeEncodeError:
                raise ValueError("Invalid Unicode") from None
        return value


class ExtractionRequest(StrictModel):
    job_description: str = Field(min_length=1, max_length=8000)

    @field_validator("job_description")
    @classmethod
    def validate_description(cls, text: str) -> str:
        has_content = any(
            not char.isspace() and unicodedata.category(char) not in {"Cc", "Cf"} for char in text
        )
        if not has_content or any(
            unicodedata.category(char) == "Cc" and char not in "\t\n\r\v\f\x1c\x1d\x1e\x85"
            for char in text
        ):
            raise ValueError("Job description contains blank text or unsupported controls")
        try:
            size = len(text.encode("utf-8"))
        except UnicodeEncodeError:
            raise ValueError("Job description must contain valid Unicode") from None
        if size > 24_000 or len(source_lines(text)) > 128:
            raise ValueError("Job description exceeds the byte or line budget")
        return text


class CandidateSource(StrictModel):
    line: int = Field(ge=1, le=8001)
    quote: str | None = Field(
        default=None,
        min_length=1,
        max_length=8000,
        description="Omit for the whole line; only provide an exact partial quote if needed.",
    )


class CandidateRequirement(StrictModel):
    text: str | None = Field(
        default=None,
        alias="t",
        min_length=1,
        max_length=1000,
        description=(
            "Omit for the whole first source line. Only provide a verbatim fragment "
            "when splitting independent AND clauses. Preserve qualifiers and alternatives."
        ),
    )
    category: Category = Field(
        alias="c", json_schema_extra={"enum": list(CLASSIFICATION_CODES["category"])}
    )
    priority: Priority = Field(
        alias="p",
        json_schema_extra={"enum": list(CLASSIFICATION_CODES["priority"])},
        description=(
            "required or preferred only when supported by local wording or a section heading; "
            "otherwise unspecified. Must means required. Preferred and nice to have mean preferred."
        ),
    )
    verifiability: Verifiability = Field(
        alias="v",
        json_schema_extra={"enum": list(CLASSIFICATION_CODES["verifiability"])},
        description=(
            "potentially_verifiable for skills or work artifacts could demonstrate; "
            "not_reliably_verifiable for degrees, credentials, employment duration and personal "
            "qualities; uncertain if unclear. This is not a claim that evidence was found."
        ),
    )
    technical_terms: list[Term] = Field(
        default_factory=list,
        max_length=20,
        alias="k",
        description="ALL explicit platform, tool, language and skill names, verbatim.",
    )
    sources: list[CandidateSource] = Field(min_length=1, max_length=10, alias="s")

    @field_validator("category", "priority", "verifiability", mode="before")
    @classmethod
    def expand_labels(cls, value, info: ValidationInfo):
        codes = CLASSIFICATION_CODES[info.field_name]
        return codes.get(value, value) if isinstance(value, str) else value

    @field_validator("sources", mode="before")
    @classmethod
    def expand_source_ids(cls, value):
        if isinstance(value, list):
            return [{"line": item} if type(item) is int else item for item in value]
        return value


class CandidateIgnored(StrictModel):
    source: CandidateSource = Field(alias="s")
    reason: Literal["context", "uncertain", "instruction"] = Field(
        alias="r", json_schema_extra={"enum": ["C", "U", "I"]}
    )
    explanation: str | None = Field(
        default=None,
        alias="e",
        min_length=1,
        max_length=300,
        description="Omit for ordinary context or headings; explain only important uncertainty.",
    )

    @field_validator("source", mode="before")
    @classmethod
    def expand_source_id(cls, value):
        return {"line": value} if type(value) is int else value

    @field_validator("reason", mode="before")
    @classmethod
    def expand_reason(cls, value):
        codes = {"C": "context", "U": "uncertain", "I": "instruction"}
        return codes.get(value, value) if isinstance(value, str) else value


class CandidateExtraction(StrictModel):
    requirements: list[CandidateRequirement] = Field(max_length=60)
    ignored: list[CandidateIgnored] = Field(max_length=128)


class SourceSpan(StrictModel):
    line: int
    start_char: int
    end_char: int
    quote: str


class Requirement(BaseModel):
    requirement_id: UUID
    position: int
    text: str
    category: Category
    priority: Priority
    verifiability: Verifiability
    technical_concepts: list[str]
    sources: list[SourceSpan]


class IgnoredSource(BaseModel):
    source: SourceSpan
    reason: Literal["context", "uncertain", "instruction"]
    explanation: str


class ExtractionCoverage(BaseModel):
    lines_total: int
    lines_with_requirements: int = 0
    lines_with_ignored_text: int = 0
    substantive_characters: int
    accounted_characters: int = 0
    coverage_complete: bool = False
    duplicates_removed: int = 0
    unassigned: list[SourceSpan] = Field(default_factory=list)


class ExtractionManifest(BaseModel):
    extraction_id: UUID
    job_description: str
    jd_hash: str
    status: ExtractionStatus
    created_at: datetime
    configuration: dict
    model_metadata: dict
    coverage: ExtractionCoverage
    requirements: list[Requirement]
    ignored: list[IgnoredSource]
    warnings: list[str]
    error: dict[str, str] | None
