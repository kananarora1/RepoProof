from collections.abc import Callable

from app.schemas.matching import SuppliedRequirement, normalized

MAX_QUERIES = 4
MAX_QUERY_CHARS = 500


class QueryBudgetError(Exception):
    pass


def plan_queries(
    requirement: SuppliedRequirement, count_tokens: Callable[[str], int], max_tokens: int
) -> list[str]:
    """Cover the complete text with bounded source windows; never truncate silently."""
    remaining = requirement.text.strip()
    queries = []
    while remaining:
        if len(queries) == MAX_QUERIES:
            raise QueryBudgetError("Requirement exceeds the query budget")
        upper = min(len(remaining), MAX_QUERY_CHARS)
        if count_tokens(remaining[:upper]) > max_tokens:
            low, high = 1, upper
            # Find a fitting source prefix. Verify the chosen window again below:
            # tokenizer lengths need not be strictly monotonic at word boundaries.
            while low < high:
                middle = (low + high + 1) // 2
                if count_tokens(remaining[:middle]) <= max_tokens:
                    low = middle
                else:
                    high = middle - 1
            upper = low
        if upper < len(remaining):
            boundary = max(
                (i + 1 for i, c in enumerate(remaining[:upper]) if c.isspace()), default=0
            )
            if boundary > upper // 2:
                upper = boundary
        window = remaining[:upper].strip()
        if not window or count_tokens(window) > max_tokens:
            raise QueryBudgetError("Requirement cannot fit the query token budget")
        queries.append(window)
        remaining = remaining[upper:].lstrip()
    concepts = " ".join(dict.fromkeys(requirement.technical_concepts))
    if (
        concepts
        and len(queries) < MAX_QUERIES
        and len(concepts) <= MAX_QUERY_CHARS
        and normalized(concepts) not in {normalized(q) for q in queries}
        and count_tokens(concepts) <= max_tokens
    ):
        queries.append(concepts)
    return queries
