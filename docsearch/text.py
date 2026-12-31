"""Text cleaning, tokenizing and stemming.

Tokens are lowercased words made of ASCII letters, digits and underscores.
Underscores stay inside a token, so code terms such as ``__init__`` keep their
exact form. A trailing ``+`` or ``#`` stays with the word so language names
such as ``c++`` and ``c#`` survive tokenizing.

The stemmer is the Porter (1980) stemmer, written here so the project has no
extra dependency. Index and query use the same functions, so a query word
always maps to the same stem that was written to the index.
"""

from __future__ import annotations

import re
from functools import lru_cache

TOKEN_RE = re.compile(r"[a-z0-9_]+(?:[+#]+)?")

# Classic English stop words (NLTK-style list, with contractions).
STOPWORDS = frozenset(
    """
    a about above after again against all am an and any are aren't as at be because
    been before being below between both but by can couldn't did didn't do does
    doesn't doing don't down during each few for from further had hadn't has hasn't
    have haven't having he he'd he'll he's her here here's hers herself him himself
    his how how's i i'd i'll i'm i've if in into is isn't it it's its itself let's
    me more most mustn't my myself no nor not of off on once only or other ought our
    ours ourselves out over own same shan't she she'd she'll she's should shouldn't
    so some such than that that's the their theirs them themselves then there
    there's these they they'd they'll they're they've this those through to too
    under until up very was wasn't we we'd we'll we're we've were weren't what
    what's when when's where where's which while who who's whom why why's with
    won't would wouldn't you you'd you'll you're you've your yours yourself
    yourselves
    """.split()
)


def normalize_text(text: str) -> str:
    """Collapse all whitespace runs to single spaces and strip the ends."""
    if not text:
        return ""
    return " ".join(text.split())


def token_spans(text: str) -> list[tuple[str, int, int]]:
    """Return ``(token, start, end)`` for every token in ``text``.

    Spans index into ``text``. Matching runs on the lowercased copy, which
    keeps the same character offsets for the ASCII text we index.
    """
    lower = text.lower()
    return [(m.group(0), m.start(), m.end()) for m in TOKEN_RE.finditer(lower)]


def tokenize(text: str) -> list[str]:
    """Split text into lowercase tokens, keeping stop words and order."""
    return [t for t, _, _ in token_spans(text)]


# ---------------------------------------------------------------------------
# Porter stemmer
# ---------------------------------------------------------------------------

_VOWELS = frozenset("aeiou")


def _is_cons(word: str, i: int) -> bool:
    ch = word[i]
    if ch in _VOWELS:
        return False
    if ch == "y":
        return i == 0 or not _is_cons(word, i - 1)
    return True


def _measure(stem_word: str) -> int:
    """Count VC sequences (the Porter ``m`` value) in ``stem_word``."""
    n = 0
    i = 0
    length = len(stem_word)
    while i < length and _is_cons(stem_word, i):
        i += 1
    while i < length:
        while i < length and not _is_cons(stem_word, i):
            i += 1
        if i >= length:
            break
        while i < length and _is_cons(stem_word, i):
            i += 1
        n += 1
    return n


def _has_vowel(stem_word: str) -> bool:
    return any(not _is_cons(stem_word, i) for i in range(len(stem_word)))


def _double_cons(word: str) -> bool:
    return len(word) >= 2 and word[-1] == word[-2] and _is_cons(word, len(word) - 1)


def _cvc(word: str) -> bool:
    """True when the word ends consonant-vowel-consonant (not w, x or y)."""
    if len(word) < 3:
        return False
    last = len(word) - 1
    return (
        _is_cons(word, last)
        and not _is_cons(word, last - 1)
        and _is_cons(word, last - 2)
        and word[-1] not in "wxy"
    )


_STEP2 = [
    ("ational", "ate"),
    ("tional", "tion"),
    ("enci", "ence"),
    ("anci", "ance"),
    ("izer", "ize"),
    ("bli", "ble"),
    ("alli", "al"),
    ("entli", "ent"),
    ("eli", "e"),
    ("ousli", "ous"),
    ("ization", "ize"),
    ("ation", "ate"),
    ("ator", "ate"),
    ("alism", "al"),
    ("iveness", "ive"),
    ("fulness", "ful"),
    ("ousness", "ous"),
    ("aliti", "al"),
    ("iviti", "ive"),
    ("biliti", "ble"),
    ("logi", "log"),
]

_STEP3 = [
    ("icate", "ic"),
    ("ative", ""),
    ("alize", "al"),
    ("iciti", "ic"),
    ("ical", "ic"),
    ("ful", ""),
    ("ness", ""),
]

_STEP4 = [
    "al",
    "ance",
    "ence",
    "er",
    "ic",
    "able",
    "ible",
    "ant",
    "ement",
    "ment",
    "ent",
    "ion",
    "ou",
    "ism",
    "ate",
    "iti",
    "ous",
    "ive",
    "ize",
]


def _apply_rules(word: str, rules: list[tuple[str, str]], min_m: int) -> str:
    """Apply the first matching suffix rule; stop if its measure test fails."""
    for suffix, replacement in rules:
        if word.endswith(suffix):
            base = word[: -len(suffix)]
            if _measure(base) > min_m:
                return base + replacement
            return word
    return word


def _porter(word: str) -> str:
    w = word

    # Step 1a
    if w.endswith("sses"):
        w = w[:-2]
    elif w.endswith("ies"):
        w = w[:-2]
    elif w.endswith("ss"):
        pass
    elif w.endswith("s"):
        w = w[:-1]

    # Step 1b
    if w.endswith("eed"):
        base = w[:-3]
        if _measure(base) > 0:
            w = base + "ee"
    else:
        for suffix in ("ed", "ing"):
            if w.endswith(suffix):
                base = w[: -len(suffix)]
                if _has_vowel(base):
                    w = base
                    if w.endswith(("at", "bl", "iz")):
                        w += "e"
                    elif _double_cons(w) and w[-1] not in "lsz":
                        w = w[:-1]
                    elif _measure(w) == 1 and _cvc(w):
                        w += "e"
                break

    # Step 1c
    if w.endswith("y") and _has_vowel(w[:-1]):
        w = w[:-1] + "i"

    # Steps 2 and 3
    w = _apply_rules(w, _STEP2, min_m=0)
    w = _apply_rules(w, _STEP3, min_m=0)

    # Step 4
    for suffix in _STEP4:
        if w.endswith(suffix):
            base = w[: -len(suffix)]
            if _measure(base) > 1:
                if suffix == "ion":
                    if base.endswith(("s", "t")):
                        w = base
                else:
                    w = base
            break

    # Step 5a
    if w.endswith("e"):
        base = w[:-1]
        if _measure(base) > 1 or (_measure(base) == 1 and not _cvc(base)):
            w = base

    # Step 5b
    if _measure(w) > 1 and w.endswith("ll"):
        w = w[:-1]

    return w


@lru_cache(maxsize=65536)
def stem(word: str) -> str:
    """Return the Porter stem of a lowercase word.

    Words that are short or contain non-letters (``c++``, ``3``, ``utf-8``)
    are returned unchanged.
    """
    word = word.lower()
    if len(word) <= 2 or not word.isalpha():
        return word
    return _porter(word)
