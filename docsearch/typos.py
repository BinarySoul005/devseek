"""SymSpell-style typo correction over words from the project's own index.

The vocabulary comes from the ``vocab`` table of the index (words with their
page frequency). At build time every word gets a one-delete signature; a
misspelled query word is looked up through its own one-delete signatures, so a
single missing, extra, swapped or wrong letter is found without scanning the
whole dictionary. Candidates are checked with a real edit distance (with
transpositions) and ranked by distance, then by page frequency (common words
win ties).
"""

from __future__ import annotations

import re

_WORD_RE = re.compile(r"^[a-z0-9_+#]+$")
MAX_EDIT_DISTANCE = 1
MIN_WORD_LENGTH = 3


def edit_distance(a: str, b: str, max_distance: int = MAX_EDIT_DISTANCE) -> int:
    """Optimal string alignment distance (Levenshtein plus adjacent swaps)."""
    if abs(len(a) - len(b)) > max_distance:
        return max_distance + 1
    prev2: list[int] = []
    prev = list(range(len(b) + 1))
    for i in range(1, len(a) + 1):
        cur = [i] + [0] * len(b)
        for j in range(1, len(b) + 1):
            cost = 0 if a[i - 1] == b[j - 1] else 1
            cur[j] = min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + cost)
            if (
                i > 1
                and j > 1
                and a[i - 1] == b[j - 2]
                and a[i - 2] == b[j - 1]
                and prev2[j - 2] + 1 < cur[j]
            ):
                cur[j] = prev2[j - 2] + 1
        prev2, prev = prev, cur
    return prev[-1]


class SpellIndex:
    """Delete-signature dictionary that suggests one correction per word."""

    def __init__(self, word_df: dict[str, int], max_distance: int = MAX_EDIT_DISTANCE):
        self.word_df = word_df
        self.max_distance = max_distance
        self._deletes: dict[str, list[str]] = {}
        for word, df in word_df.items():
            if df < 1 or len(word) < MIN_WORD_LENGTH or not _WORD_RE.match(word):
                continue
            self._deletes.setdefault(word, []).append(word)
            for i in range(len(word)):
                key = word[:i] + word[i + 1 :]
                self._deletes.setdefault(key, []).append(word)

    def correct(self, word: str) -> str | None:
        """Return the best correction for an unknown ``word``, or ``None``."""
        word = (word or "").lower()
        if not word or word in self.word_df:
            return None
        keys = {word}
        for i in range(len(word)):
            keys.add(word[:i] + word[i + 1 :])
        seen: set[str] = set()
        best: tuple[tuple[int, int, int, str], str] | None = None
        for key in keys:
            for candidate in self._deletes.get(key, ()):
                if candidate == word or candidate in seen:
                    continue
                seen.add(candidate)
                distance = edit_distance(word, candidate, self.max_distance)
                if distance > self.max_distance:
                    continue
                rank = (distance, -self.word_df.get(candidate, 0), abs(len(candidate) - len(word)), candidate)
                if best is None or rank < best[0]:
                    best = (rank, candidate)
        return best[1] if best else None
