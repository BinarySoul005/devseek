"""Autocomplete suggestions from page titles and common index words.

The last word in the typed text is treated as a prefix. Suggestions are full
queries the user can run with one click: either the typed text with the last
word completed from the vocabulary (most common words first), or a page title
that has a word with that prefix.
"""

from __future__ import annotations

import re

from .text import tokenize

_LAST_TOKEN_RE = re.compile(r"([a-z0-9_+#]+)$")
MAX_QUERY_CHARS = 64
MAX_TERM_SUGGESTIONS = 6
MAX_TITLE_SUGGESTIONS = 4


def _clean_title(title: str) -> str:
    return " ".join((title or "").replace("¶", " ").split())


def suggest(index, text: str, limit: int = 8) -> list[dict]:
    """Return ``[{"text", "kind"}]`` suggestions for the typed ``text``."""
    text = (text or "").strip()[:MAX_QUERY_CHARS]
    if not text:
        return []
    match = _LAST_TOKEN_RE.search(text.lower())
    if match is None:
        return []
    prefix = match.group(1)
    base = text[: match.start(1)]
    suggestions: list[dict] = []
    seen: set[str] = set()
    for word in index.suggest_words(prefix, MAX_TERM_SUGGESTIONS):
        full = (base + word).strip()
        key = full.lower()
        if key in seen:
            continue
        seen.add(key)
        suggestions.append({"text": full, "kind": "term"})
    for title in index.suggest_titles(prefix, MAX_TITLE_SUGGESTIONS):
        key = title.lower()
        if key in seen:
            continue
        seen.add(key)
        suggestions.append({"text": title, "kind": "title"})
        if len(suggestions) >= limit:
            break
    return suggestions[:limit]


def title_tokens(title: str) -> set[str]:
    """Lowercase words of a title, used for prefix matching."""
    return set(tokenize(_clean_title(title)))
