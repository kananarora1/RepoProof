import re


def identifier_terms(text: str) -> list[str]:
    expanded = re.sub(r"([A-Z]+)([A-Z][a-z])", r"\1 \2", text)
    expanded = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", expanded)
    original = re.findall(r"\w+", text.casefold())
    parts = re.findall(r"[^\W_]+", expanded.casefold())
    return list(dict.fromkeys(original + parts))


def lexical_document(path: str, content: str) -> str:
    return " ".join(identifier_terms(f"{path}\n{content}"))


def lexical_query(text: str) -> str:
    # Quote literal words so identifiers such as OR cannot become query operators.
    return " OR ".join(f'"{term}"' for term in identifier_terms(text))
