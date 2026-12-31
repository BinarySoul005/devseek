"""A small hand-written synonym list for programming documentation.

Each group lists words that mean the same thing in docs. A query word in one
group is expanded with the other stems in its group at a lower weight (see
``SYNONYM_WEIGHT`` in ``ranking.py``), so a page that uses the other word is
still found, but an exact match ranks higher. Keep the list short and
predictable: it is part of the ranking, so every group is visible here.
"""

from __future__ import annotations

from functools import lru_cache

from .text import stem

SYNONYM_GROUPS: tuple[tuple[str, ...], ...] = (
    ("func", "function", "functions", "method", "methods"),
    ("async", "asynchronous"),
    ("dict", "dictionary", "dictionaries"),
    ("env", "environment", "environments"),
    ("repo", "repository", "repositories"),
    ("config", "configuration", "configure"),
    ("arg", "argument", "arguments", "args"),
    ("param", "parameter", "parameters", "params"),
    ("db", "database", "databases"),
    ("lib", "library", "libraries"),
    ("docs", "documentation", "doc"),
    ("auth", "authentication", "authenticate"),
    ("img", "image", "images"),
    ("util", "utility", "utilities", "utils"),
    ("var", "variable", "variables"),
    ("str", "string", "strings"),
    ("int", "integer", "integers"),
    ("bool", "boolean", "booleans"),
    ("delete", "deletes", "deleted", "remove", "removes", "removed"),
    ("directory", "directories", "folder", "folders"),
    ("error", "errors", "exception", "exceptions"),
)


@lru_cache(maxsize=1)
def _synonym_map() -> dict[str, tuple[str, ...]]:
    groups: dict[str, set[str]] = {}
    for group in SYNONYM_GROUPS:
        stems = {stem(word) for word in group}
        for item in stems:
            groups.setdefault(item, set()).update(stems - {item})
    return {key: tuple(sorted(values)) for key, values in groups.items()}


def synonyms_for(term: str) -> tuple[str, ...]:
    """Return the synonym stems for a stemmed query term."""
    return _synonym_map().get(term, ())
