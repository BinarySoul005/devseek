"""Query parsing, ranking (BM25 + title boost + proximity + PageRank) and snippets.

Score of a page for a query::

    total = bm25 + title_boost + proximity_boost + pagerank_boost

    bm25            = sum over matched query terms of the BM25 (Okapi) term score
    title_boost     = TITLE_WEIGHT * sum of idf of the query terms found in the title
    proximity_boost = PROXIMITY_WEIGHT * sum over matched term pairs of
                      average idf / (1 + closest distance between the words)
    pagerank_boost  = PAGERANK_WEIGHT * (pagerank / max_pagerank) * sum of idf of matched terms

Words from the hand-written synonym list (``synonyms.py``) enter the query at
``SYNONYM_WEIGHT`` so an exact match outranks a synonym match. Weights were
chosen with a sweep on the 30-query development set in ``eval/queries.json``
(see README). Keep them small: the boosts break ties between pages that
already match in the body; they must not carry a page that barely matches.

Phrases in double quotes are required: a page matches a phrase only when its
terms (after stemming) appear at consecutive positions. Snippets and titles
are returned as lists of plain-text parts with a highlight flag. The client
renders them as text nodes, never as HTML.
"""

from __future__ import annotations

import math
import re
import time
from collections import defaultdict
from dataclasses import dataclass

from .synonyms import synonyms_for
from .text import STOPWORDS, TOKEN_RE, normalize_text, stem, token_spans, tokenize

K1 = 1.2
B = 0.75
TITLE_WEIGHT = 0.4
PAGERANK_WEIGHT = 0.1
PROXIMITY_WEIGHT = 0.1
SYNONYM_WEIGHT = 0.25
MAX_QUERY_TOKENS = 16
MAX_QUERY_CHARS = 256
DEFAULT_PAGE_SIZE = 10
MAX_PAGE_SIZE = 20
SNIPPET_WIDTH = 240
SNIPPET_LEAD = 70

_PHRASE_RE = re.compile(r'"([^"]+)"')


class QueryError(ValueError):
    """The query cannot be run, for example because it has too many words."""


@dataclass(frozen=True)
class ParsedQuery:
    raw: str
    free_terms: tuple[str, ...]      # stemmed free words, unique, no stop words
    free_words: tuple[str, ...]      # raw lowercase words, same order as free_terms
    phrases: tuple[tuple[str, ...], ...]  # each phrase is a tuple of stems
    terms: tuple[str, ...]           # all scoring terms, unique (free, synonyms, phrases)
    synonym_terms: tuple[str, ...]   # stems added through the synonym list
    highlight: frozenset[str]        # stems to highlight in titles and snippets


def parse_query(query: str, *, use_synonyms: bool = True) -> ParsedQuery:
    """Parse a query string into free terms, synonyms and quoted phrases."""
    raw = (query or "").strip()
    tokens = tokenize(raw)
    if len(tokens) > MAX_QUERY_TOKENS:
        raise QueryError(
            f"Query has too many words ({len(tokens)}). The limit is {MAX_QUERY_TOKENS} words."
        )
    phrases: list[tuple[str, ...]] = []
    for match in _PHRASE_RE.findall(raw):
        phrase_tokens = tokenize(match)
        if not phrase_tokens or all(tok in STOPWORDS for tok in phrase_tokens):
            continue
        seq = tuple(stem(tok) for tok in phrase_tokens)
        if seq not in phrases:
            phrases.append(seq)
    rest = _PHRASE_RE.sub(" ", raw)

    free: list[str] = []
    free_words: list[str] = []
    for tok in tokenize(rest):
        if tok in STOPWORDS:
            continue
        s = stem(tok)
        if s not in free:
            free.append(s)
            free_words.append(tok)

    terms: list[str] = list(free)
    synonym_terms: list[str] = []
    if use_synonyms:
        for s in free:
            for syn in synonyms_for(s):
                if syn not in terms and syn not in synonym_terms:
                    synonym_terms.append(syn)
                    terms.append(syn)
    for seq in phrases:
        for s in seq:
            if s not in terms:
                terms.append(s)
    highlight = frozenset(terms)
    return ParsedQuery(
        raw=raw,
        free_terms=tuple(free),
        free_words=tuple(free_words),
        phrases=tuple(phrases),
        terms=tuple(terms),
        synonym_terms=tuple(synonym_terms),
        highlight=highlight,
    )


def _rewrite_query(raw: str, corrections: dict[str, str]) -> str:
    """Return ``raw`` with each misspelled word replaced by its correction."""
    parts: list[str] = []
    position = 0
    for token, start, end in token_spans(raw):
        fix = corrections.get(token)
        if fix is None:
            continue
        parts.append(raw[position:start])
        parts.append(fix)
        position = end
    parts.append(raw[position:])
    return "".join(parts)


# ---------------------------------------------------------------------------
# Highlighting and snippets
# ---------------------------------------------------------------------------


def _match_spans(text: str, stems: frozenset[str] | set[str]) -> list[tuple[int, int]]:
    spans: list[tuple[int, int]] = []
    lower = text.lower()
    for match in TOKEN_RE.finditer(lower):
        if stem(match.group(0)) in stems:
            spans.append((match.start(), match.end()))
    return spans


def highlight_parts(text: str, stems: frozenset[str] | set[str]) -> list[dict]:
    """Split ``text`` into plain parts, marking words whose stem is in ``stems``."""
    if not text:
        return [{"text": "", "highlight": False}]
    parts: list[dict] = []
    position = 0
    for start, end in _match_spans(text, stems):
        if start < position:
            continue
        if start > position:
            parts.append({"text": text[position:start], "highlight": False})
        parts.append({"text": text[start:end], "highlight": True})
        position = end
    if position < len(text):
        parts.append({"text": text[position:], "highlight": False})
    return parts or [{"text": text, "highlight": False}]


def make_snippet(
    text: str,
    stems: frozenset[str] | set[str],
    width: int = SNIPPET_WIDTH,
    lead: int = SNIPPET_LEAD,
) -> list[dict]:
    """Return a short window of ``text`` around the best matches as plain parts."""
    text = normalize_text(text)
    if not text:
        return [{"text": "", "highlight": False}]
    matches: list[tuple[int, int, str]] = []
    lower = text.lower()
    for match in TOKEN_RE.finditer(lower):
        token = match.group(0)
        token_stem = stem(token)
        if token_stem in stems:
            matches.append((match.start(), match.end(), token_stem))
    if not matches:
        end = min(len(text), width)
        if end < len(text):
            space = text.rfind(" ", 0, end)
            if space > 0:
                end = space
        return [{"text": text[:end] + ("…" if end < len(text) else ""), "highlight": False}]

    # Pick the window that covers the most different query words. A two-pointer
    # scan keeps this linear in the number of matches, even on long pages where
    # a common word appears thousands of times.
    best_start = max(0, matches[0][0] - lead)
    best_key: tuple[int, int, int] | None = None
    counts: dict[str, int] = {}
    left = 0
    right = 0
    total_matches = len(matches)
    for match_start, _, _ in matches:
        window_start = max(0, match_start - lead)
        window_end = window_start + width
        while right < total_matches and matches[right][0] < window_end:
            stem_in = matches[right][2]
            counts[stem_in] = counts.get(stem_in, 0) + 1
            right += 1
        while left < right and matches[left][0] < window_start:
            stem_out = matches[left][2]
            counts[stem_out] -= 1
            if counts[stem_out] == 0:
                del counts[stem_out]
            left += 1
        key = (len(counts), right - left, -match_start)
        if best_key is None or key > best_key:
            best_key = key
            best_start = window_start
    start = best_start
    if start > 0:
        space = text.rfind(" ", 0, start + 1)
        if space != -1 and start - space < 30:
            start = space + 1
    end = min(len(text), start + width)
    if end < len(text):
        space = text.rfind(" ", start, end)
        if space > start:
            end = space
    prefix = "…" if start > 0 else ""
    suffix = "…" if end < len(text) else ""
    parts = highlight_parts(text[start:end], stems)
    if prefix:
        parts.insert(0, {"text": prefix, "highlight": False})
    if suffix:
        parts.append({"text": suffix, "highlight": False})
    return parts


# ---------------------------------------------------------------------------
# Scoring
# ---------------------------------------------------------------------------


def idf(num_docs: int, doc_freq: int) -> float:
    """BM25 idf, always positive (Lucene-style smoothed form)."""
    return math.log(1.0 + (num_docs - doc_freq + 0.5) / (doc_freq + 0.5))


def bm25_term(tf: int, dl: int, avgdl: float, term_idf: float, k1: float = K1, b: float = B) -> float:
    """BM25 contribution of one query term in one document."""
    denominator = tf + k1 * (1.0 - b + b * dl / max(avgdl, 1e-9))
    return term_idf * (tf * (k1 + 1.0)) / denominator


def phrase_matches(sequence: tuple[str, ...], doc_terms: dict[str, tuple[int, list[int] | None]]) -> bool:
    """True when the phrase stems occur at consecutive positions in the document."""
    first = doc_terms.get(sequence[0])
    if first is None or first[1] is None:
        return False
    if len(sequence) == 1:
        return bool(first[1])
    other_sets = []
    for term in sequence[1:]:
        entry = doc_terms.get(term)
        if entry is None or entry[1] is None:
            return False
        other_sets.append(set(entry[1]))
    for position in first[1]:
        if all((position + i + 1) in positions for i, positions in enumerate(other_sets)):
            return True
    return False


def _closest_distance(first: list[int], second: list[int]) -> int | None:
    """Smallest distance between any position in ``first`` and any in ``second``."""
    i = 0
    j = 0
    best: int | None = None
    while i < len(first) and j < len(second):
        distance = abs(first[i] - second[j])
        if best is None or distance < best:
            best = distance
        if first[i] < second[j]:
            i += 1
        else:
            j += 1
    return best


def proximity_score(
    doc_terms: dict[str, tuple[int, list[int] | None]],
    matched_terms: list[str],
    idfs: dict[str, float],
    weights: dict[str, float],
    proximity_weight: float = PROXIMITY_WEIGHT,
) -> tuple[float, int | None]:
    """Reward pages where query words sit close together.

    Returns ``(boost, closest_distance)``. Each pair of matched terms adds
    ``average idf / (1 + distance)``, where distance is the smallest gap between
    one occurrence of each word. Adjacent words (distance 1) count most.
    """
    usable = [term for term in matched_terms if doc_terms[term][1]]
    if len(usable) < 2:
        return 0.0, None
    total = 0.0
    closest: int | None = None
    for i, first in enumerate(usable):
        for second in usable[i + 1 :]:
            distance = _closest_distance(doc_terms[first][1], doc_terms[second][1])
            if distance is None:
                continue
            if closest is None or distance < closest:
                closest = distance
            total += (
                (idfs[first] + idfs[second]) / 2.0
                * weights[first]
                * weights[second]
                / (1.0 + distance)
            )
    return proximity_weight * total, closest


def search(
    index,
    query: str,
    page: int = 1,
    page_size: int = DEFAULT_PAGE_SIZE,
    *,
    use_title: bool = True,
    use_pagerank: bool = True,
    use_proximity: bool = True,
    use_synonyms: bool = True,
    title_weight: float = TITLE_WEIGHT,
    pagerank_weight: float = PAGERANK_WEIGHT,
    proximity_weight: float = PROXIMITY_WEIGHT,
    k1: float = K1,
    b: float = B,
    site: str | None = None,
) -> dict:
    """Run a query against a :class:`~docsearch.indexer.SearchIndex`.

    Returns a JSON-serializable dict with paginated results. Each result has
    plain-text ``title_parts`` and ``snippet`` parts and an ``explain`` object
    with the score parts. ``site`` restricts results to one documentation site.
    """
    started = time.perf_counter()
    parsed = parse_query(query, use_synonyms=use_synonyms)
    site = (site or "").strip().lower() or None
    num_docs = index.num_docs
    avgdl = index.avgdl or 1.0

    response = {
        "query": parsed.raw,
        "site": site,
        "terms": list(parsed.terms),
        "phrases": [" ".join(seq) for seq in parsed.phrases],
        "page": page,
        "page_size": page_size,
        "total": 0,
        "total_pages": 0,
        "took_ms": 0.0,
        "cached": False,
        "did_you_mean": None,
        "corrections": {},
        "notice": None,
        "results": [],
    }
    if not parsed.terms:
        response["notice"] = "No searchable words in the query. Try words like “list” or “index”."
        response["took_ms"] = round((time.perf_counter() - started) * 1000, 2)
        return response

    # Fetch document frequency, idf and postings for every query term.
    # Positions are decoded for quoted phrase words and, when proximity ranking
    # is on and the query has two or more terms, for every term.
    phrase_terms = {term for sequence in parsed.phrases for term in sequence}
    with_positions = {
        term
        for term in parsed.terms
        if term in phrase_terms or (use_proximity and len(parsed.terms) >= 2)
    }
    idfs: dict[str, float] = {}
    postings: dict[str, list[tuple[int, int, list[int] | None]]] = {}
    unmatched_terms: list[str] = []
    for term in parsed.terms:
        df = index.doc_freq(term)
        if df == 0:
            unmatched_terms.append(term)
            continue
        idfs[term] = idf(num_docs, df)
        if term in with_positions:
            postings[term] = index.postings(term)
        else:
            postings[term] = [(page_id, tf, None) for page_id, tf in index.postings_tf(term)]

    # Typo correction: look up misspelled free words in the index vocabulary.
    corrections: dict[str, str] = {}
    for term, word in zip(parsed.free_terms, parsed.free_words):
        if index.doc_freq(term) > 0:
            continue
        if use_synonyms and any(index.doc_freq(syn) > 0 for syn in synonyms_for(term)):
            continue
        fix = index.correct_word(word)
        if fix and fix != word:
            corrections[word] = fix
    if corrections:
        response["corrections"] = corrections
        response["did_you_mean"] = _rewrite_query(parsed.raw, corrections)

    if not postings:
        response["notice"] = "No pages contain these words. Try fewer or more common words."
        response["took_ms"] = round((time.perf_counter() - started) * 1000, 2)
        return response

    # Collect candidates: page id -> {term: (tf, positions or None)}.
    candidates: dict[int, dict[str, tuple[int, list[int] | None]]] = defaultdict(dict)
    for term, rows in postings.items():
        for page_id, tf, positions in rows:
            candidates[page_id][term] = (tf, positions)

    # A quoted phrase is required: keep only pages where it matches.
    for sequence in parsed.phrases:
        if any(term not in postings for term in sequence):
            candidates = {}
            break
        candidates = {
            page_id: doc_terms
            for page_id, doc_terms in candidates.items()
            if phrase_matches(sequence, doc_terms)
        }
    if not candidates:
        response["notice"] = "No pages match all parts of the query. Try removing quotes or words."
        response["took_ms"] = round((time.perf_counter() - started) * 1000, 2)
        return response

    original_terms = set(parsed.free_terms) | phrase_terms
    weights = {term: 1.0 for term in parsed.terms}
    for term in parsed.synonym_terms:
        if term not in original_terms:
            weights[term] = SYNONYM_WEIGHT
    synonym_only = {term for term in parsed.synonym_terms if term not in original_terms}

    page_meta = index.pages(list(candidates))
    scored: list[dict] = []
    for page_id, doc_terms in candidates.items():
        meta = page_meta.get(page_id)
        if meta is None:
            continue
        if site and meta.get("site") != site:
            continue
        dl = max(int(meta["length"]), 1)
        bm25_score = 0.0
        matched_terms: list[str] = []
        weighted_idf_sum = 0.0
        for term in parsed.terms:
            entry = doc_terms.get(term)
            if entry is None:
                continue
            weight = weights[term]
            bm25_score += weight * bm25_term(entry[0], dl, avgdl, idfs[term], k1, b)
            matched_terms.append(term)
            weighted_idf_sum += weight * idfs[term]
        if not matched_terms:
            continue
        title_stems = set((meta["title_terms"] or "").split())
        title_hits = [term for term in matched_terms if term in title_stems]
        norm_pr = (float(meta["pagerank"]) / index.max_pagerank) if index.max_pagerank > 0 else 0.0
        title_boost = (
            title_weight * sum(weights[term] * idfs[term] for term in title_hits) if use_title else 0.0
        )
        if use_proximity:
            proximity_boost, closest_gap = proximity_score(
                doc_terms, matched_terms, idfs, weights, proximity_weight
            )
        else:
            proximity_boost, closest_gap = 0.0, None
        pagerank_boost = pagerank_weight * norm_pr * weighted_idf_sum if use_pagerank else 0.0
        total = bm25_score + title_boost + proximity_boost + pagerank_boost
        scored.append(
            {
                "id": page_id,
                "url": meta["url"],
                "title": meta["title"],
                "score": total,
                "norm_pagerank": norm_pr,
                "explain": {
                    "bm25": round(bm25_score, 4),
                    "title_boost": round(title_boost, 4),
                    "proximity_boost": round(proximity_boost, 4),
                    "pagerank_boost": round(pagerank_boost, 4),
                    "total": round(total, 4),
                    "matched_terms": matched_terms,
                    "matched_synonyms": [term for term in matched_terms if term in synonym_only],
                    "unmatched_terms": unmatched_terms,
                    "title_hits": title_hits,
                    "idf_sum": round(weighted_idf_sum, 4),
                    "pagerank": round(float(meta["pagerank"]), 6),
                    "pagerank_normalized": round(norm_pr, 4),
                    "incoming_links": int(meta["incoming_links"]),
                    "doc_length": dl,
                    "title_weight": title_weight if use_title else 0.0,
                    "pagerank_weight": pagerank_weight if use_pagerank else 0.0,
                    "proximity_weight": proximity_weight if use_proximity else 0.0,
                    "closest_gap": closest_gap,
                },
            }
        )

    if not scored:
        response["notice"] = (
            f"No pages from {site} match the query. Try all sites."
            if site
            else "No pages match the query."
        )
        response["took_ms"] = round((time.perf_counter() - started) * 1000, 2)
        return response

    scored.sort(key=lambda item: (-item["score"], -item["norm_pagerank"], item["url"]))
    total = len(scored)
    total_pages = math.ceil(total / page_size)
    start = (page - 1) * page_size
    page_items = scored[start : start + page_size]

    texts = index.texts([item["id"] for item in page_items])
    results = []
    for item in page_items:
        body = texts.get(item["id"]) or item["title"]
        results.append(
            {
                "url": item["url"],
                "title": item["title"],
                "title_parts": highlight_parts(item["title"], parsed.highlight),
                "snippet": make_snippet(body, parsed.highlight),
                "score": round(item["score"], 4),
                "explain": item["explain"],
            }
        )

    response.update(
        {
            "total": total,
            "total_pages": total_pages,
            "results": results,
            "took_ms": round((time.perf_counter() - started) * 1000, 2),
            "notice": None if page_items else f"Page {page} is past the last page of results.",
        }
    )
    return response
