"""Tests for ranking, phrase search, pagination, snippets and explanations."""

from __future__ import annotations

import math

import pytest

from conftest import BM25, COMPREHENSIONS, HTTP_CACHING, LISTS, SQLITE_INDEXES
from docsearch.ranking import (
    MAX_QUERY_TOKENS,
    QueryError,
    highlight_parts,
    make_snippet,
    parse_query,
    search,
)


def result_urls(response: dict) -> list[str]:
    return [row["url"] for row in response["results"]]


def test_bm25_puts_the_best_page_first(fixture_index):
    cases = {
        "list comprehension": COMPREHENSIONS,
        "sql join": "https://docs.example.com/databases/sql-joins",
        "git restore": "https://docs.example.com/git/undo",
        "promise async await": "https://docs.example.com/javascript/promises",
        "BM25 term frequency": BM25,
        "HTTP caching ETag": HTTP_CACHING,
    }
    for query, expected in cases.items():
        response = search(fixture_index, query)
        assert response["results"], query
        assert response["results"][0]["url"] == expected, (query, result_urls(response))


def test_rare_words_count_more_than_common_words(fixture_index):
    # "saturates" appears only in the BM25 page; "the" is a stop word and is dropped.
    response = search(fixture_index, "saturates the")
    assert result_urls(response) == [BM25]


def test_explain_parts_add_up_to_the_score(fixture_index):
    response = search(fixture_index, "cache header")
    assert response["results"]
    for row in response["results"]:
        explain = row["explain"]
        assert set(explain) >= {
            "bm25",
            "title_boost",
            "proximity_boost",
            "pagerank_boost",
            "total",
            "matched_terms",
            "unmatched_terms",
            "title_hits",
            "pagerank",
            "pagerank_normalized",
            "doc_length",
        }
        assert explain["bm25"] > 0
        assert math.isclose(
            explain["bm25"]
            + explain["title_boost"]
            + explain["proximity_boost"]
            + explain["pagerank_boost"],
            explain["total"],
            abs_tol=2e-3,
        )
        assert math.isclose(row["score"], explain["total"], abs_tol=1e-9)


def test_title_boost_raises_scores_and_is_explained(fixture_index):
    with_title = search(fixture_index, "sqlite indexes")
    without_title = search(fixture_index, "sqlite indexes", use_title=False)
    assert with_title["results"][0]["url"] == SQLITE_INDEXES
    top = with_title["results"][0]
    assert top["explain"]["title_boost"] > 0
    assert "index" in top["explain"]["title_hits"]
    assert all(row["explain"]["title_boost"] == 0 for row in without_title["results"])
    assert top["score"] > without_title["results"][0]["score"]


def test_pagerank_boost_is_applied_and_normalized(fixture_index):
    full = search(fixture_index, "http api response")
    plain = search(fixture_index, "http api response", use_pagerank=False)
    assert full["results"]
    norms = [row["explain"]["pagerank_normalized"] for row in full["results"]]
    assert all(0.0 <= value <= 1.0 for value in norms)
    assert max(norms) == pytest.approx(1.0)
    assert all(row["explain"]["pagerank_boost"] > 0 for row in full["results"])
    assert all(row["explain"]["pagerank_boost"] == 0 for row in plain["results"])
    assert full["results"][0]["score"] > plain["results"][0]["score"]


def test_phrase_search_requires_consecutive_positions(fixture_index):
    matches = search(fixture_index, '"cache control"')
    assert result_urls(matches) == [HTTP_CACHING]
    assert matches["phrases"] == ["cach control"]

    reversed_phrase = search(fixture_index, '"control cache"')
    assert reversed_phrase["results"] == []
    assert reversed_phrase["total"] == 0
    assert reversed_phrase["notice"]

    mixed = search(fixture_index, '"list comprehension" python')
    assert mixed["results"]
    comprehension_stem = parse_query("comprehension").terms[0]
    assert comprehension_stem == "comprehens"
    for row in mixed["results"]:
        # Every returned page contains the exact phrase, so both phrase stems match.
        assert "comprehens" in row["explain"]["matched_terms"]
        assert "list" in row["explain"]["matched_terms"]
    assert result_urls(mixed)[0] == COMPREHENSIONS


def test_phrase_may_contain_stop_words(fixture_index):
    response = search(fixture_index, '"range of items"')
    assert response["results"]
    assert response["results"][0]["url"] == LISTS


def test_unknown_phrase_term_returns_no_results(fixture_index):
    response = search(fixture_index, '"quantum entanglement"')
    assert response["results"] == []
    assert response["total"] == 0
    assert response["notice"]


def test_free_terms_and_unmatched_terms(fixture_index):
    response = search(fixture_index, "sqlite zzzzunknown")
    assert response["results"]
    assert response["results"][0]["url"] == SQLITE_INDEXES
    assert response["results"][0]["explain"]["unmatched_terms"] == ["zzzzunknown"]
    assert "sqlite" in response["results"][0]["explain"]["matched_terms"]


def test_no_results_messages(fixture_index):
    unknown = search(fixture_index, "qwertyuiopasdf")
    assert unknown["total"] == 0 and unknown["results"] == [] and unknown["notice"]

    stop_only = search(fixture_index, "the and of to")
    assert stop_only["total"] == 0
    assert "No searchable words" in stop_only["notice"]


def test_pagination(fixture_index):
    first = search(fixture_index, "list", page=1, page_size=2)
    assert first["total"] >= 5
    assert len(first["results"]) == 2
    assert first["total_pages"] == math.ceil(first["total"] / 2)
    second = search(fixture_index, "list", page=2, page_size=2)
    assert len(second["results"]) == 2
    first_urls = set(result_urls(first))
    assert not first_urls & set(result_urls(second))
    # Pages are consistent: the union of page 1 and page 2 keeps the global order.
    everything = search(fixture_index, "list", page=1, page_size=20)
    assert result_urls(everything)[:4] == result_urls(first) + result_urls(second)
    assert everything["total_pages"] == 1

    beyond = search(fixture_index, "list", page=first["total_pages"] + 1, page_size=2)
    assert beyond["results"] == []
    assert beyond["total"] == first["total"]
    assert beyond["notice"]


def test_proximity_boost_rewards_words_that_sit_close(fixture_index):
    response = search(fixture_index, "cache control")
    top = response["results"][0]
    assert top["url"] == HTTP_CACHING
    assert top["explain"]["proximity_boost"] > 0
    assert top["explain"]["closest_gap"] == 1  # "cache control" sits adjacent
    plain = search(fixture_index, "cache control", use_proximity=False)
    assert all(row["explain"]["proximity_boost"] == 0 for row in plain["results"])
    assert all(row["explain"]["closest_gap"] is None for row in plain["results"])
    assert top["score"] > plain["results"][0]["score"]


def test_proximity_score_unit():
    from docsearch.ranking import proximity_score

    adjacent = {"a": (1, [10]), "b": (1, [11])}
    far = {"a": (1, [10]), "b": (1, [90])}
    idfs = {"a": 2.0, "b": 3.0}
    weights = {"a": 1.0, "b": 1.0}
    near_score, near_gap = proximity_score(adjacent, ["a", "b"], idfs, weights, 0.1)
    far_score, far_gap = proximity_score(far, ["a", "b"], idfs, weights, 0.1)
    assert near_gap == 1 and far_gap == 80
    assert near_score > far_score > 0
    single, gap = proximity_score({"a": (1, [10])}, ["a"], idfs, weights, 0.1)
    assert single == 0.0 and gap is None


def test_synonyms_expand_a_query_word(fixture_index):
    parsed = parse_query("func")
    assert parsed.free_terms == ("func",)
    assert "func" in parsed.terms and "function" in parsed.terms
    assert parsed.synonym_terms
    plain = parse_query("func", use_synonyms=False)
    assert plain.terms == ("func",)

    # The fixture has no page with "func", but many with "function".
    response = search(fixture_index, "func")
    assert response["results"]
    assert not response["did_you_mean"]
    top = response["results"][0]
    assert "function" in top["explain"]["matched_synonyms"]
    without = search(fixture_index, "func", use_synonyms=False)
    assert without["results"] == []


def test_typo_correction_offers_a_fix(fixture_index):
    response = search(fixture_index, "comprehnsion")
    assert response["total"] == 0
    assert response["did_you_mean"] == "comprehension"
    assert response["corrections"] == {"comprehnsion": "comprehension"}
    fixed = search(fixture_index, response["did_you_mean"])
    assert result_urls(fixed)[0] == COMPREHENSIONS


def test_parse_query_limits_and_stop_words():
    parsed = parse_query('"List Comprehension" and Python')
    assert parsed.free_terms == ("python",)
    assert parsed.phrases == (("list", "comprehens"),)
    assert parsed.terms == ("python", "list", "comprehens")
    assert parsed.highlight == frozenset({"python", "list", "comprehens"})

    assert parse_query("the of").terms == ()
    too_long = " ".join(f"word{i}" for i in range(MAX_QUERY_TOKENS + 1))
    with pytest.raises(QueryError, match=str(MAX_QUERY_TOKENS)):
        parse_query(too_long)
    assert parse_query(" ".join(f"word{i}" for i in range(MAX_QUERY_TOKENS))).terms


def test_snippets_highlight_query_words_as_plain_parts(fixture_index):
    response = search(fixture_index, "etag validation")
    top = response["results"][0]
    assert top["url"] == HTTP_CACHING
    parts = top["snippet"]
    assert parts and all(set(part) == {"text", "highlight"} for part in parts)
    joined = "".join(part["text"] for part in parts)
    assert len(joined) <= 260
    highlighted = [part["text"].lower() for part in parts if part["highlight"]]
    assert highlighted
    assert set(highlighted) <= {"etag", "validation", "valid"}
    assert {"etag", "validation"} <= set(highlighted)
    assert "etag" in joined.lower() and "validation" in joined.lower()


def test_title_parts_highlight_matches(fixture_index):
    response = search(fixture_index, "python list")
    top = next(row for row in response["results"] if row["url"] == LISTS)
    title_parts = top["title_parts"]
    assert "".join(part["text"] for part in title_parts) == "Python Lists"
    assert any(part["highlight"] and part["text"] == "Python" for part in title_parts)
    assert any(part["highlight"] and part["text"] == "Lists" for part in title_parts)


def test_highlight_parts_keeps_text_intact_even_with_html():
    text = "Use <b>bold</b> & <script>alert(1)</script> with lists"
    parts = highlight_parts(text, {"list"})
    assert "".join(part["text"] for part in parts) == text
    highlighted = [part["text"] for part in parts if part["highlight"]]
    assert highlighted == ["lists"]
    assert all(set(part) == {"text", "highlight"} for part in parts)


def test_make_snippet_without_match_truncates_on_word_boundary():
    text = "alpha beta gamma delta epsilon zeta eta theta iota kappa lambda mu nu xi omicron pi"
    parts = make_snippet(text, {"zzz"}, width=30)
    assert len(parts) == 1
    assert parts[0]["highlight"] is False
    assert parts[0]["text"].endswith("…")
    assert len(parts[0]["text"]) <= 31
    assert make_snippet("", {"list"}) == [{"text": "", "highlight": False}]


def test_make_snippet_window_contains_the_best_match():
    filler = "filler words that carry no meaning at all " * 12
    text = filler + "the unique keyword appears here with more context " + filler
    parts = make_snippet(text, {"keyword", "context"}, width=160)
    joined = "".join(part["text"] for part in parts)
    assert "keyword" in joined
    assert joined.startswith("…") and joined.endswith("…")
    assert any(part["highlight"] and part["text"] == "keyword" for part in parts)
