"""Relevance checks: 30 labelled queries scored against the shipped index.

Precision@5 is the share of the top 5 results that are labelled relevant for
the query. Because many queries have only one or two correct pages, the best
possible Precision@5 for a single-page query is 0.20.

The thresholds guard against regressions. Raise them only together with the
ranking code, never to hide a drop.
"""

from __future__ import annotations

import pytest

from conftest import EVAL_QUERIES, REAL_INDEX
from docsearch.evaluate import evaluate, load_queries
from docsearch.indexer import SearchIndex
from docsearch.ranking import MAX_QUERY_TOKENS, parse_query, search, tokenize

# Regression floors for eval/queries.json on data/index.sqlite.
# The achieved scores on the shipped index are shown by the evaluate script
# and in the README; keep these floors below them.
MIN_MEAN_PRECISION_AT_5 = 0.25
MIN_MEAN_MRR_AT_10 = 0.85
MIN_QUERIES_HIT_IN_TOP_5 = 28  # of 30; the shipped index hits 29


@pytest.fixture(scope="module")
def real_index():
    if not REAL_INDEX.is_file():
        pytest.fail(
            "data/index.sqlite is missing. Build it with: python -m docsearch.indexer"
        )
    index = SearchIndex(REAL_INDEX)
    yield index
    index.close()


@pytest.fixture(scope="module")
def queries():
    return load_queries(EVAL_QUERIES)


def test_there_are_30_labelled_queries(real_index, queries):
    assert len(queries) == 30
    indexed_urls = set(real_index.page_urls())
    for item in queries:
        assert item["query"].strip()
        assert item["relevant"], item["query"]
        assert len(tokenize(item["query"])) <= MAX_QUERY_TOKENS
        for url in item["relevant"]:
            assert url in indexed_urls, f"Labelled URL is not in the index: {url}"
        parse_query(item["query"])


def test_mean_precision_at_5(real_index, queries):
    metrics = evaluate(real_index, queries)
    assert metrics["n"] == 30
    assert metrics["precision_at_5"] >= MIN_MEAN_PRECISION_AT_5, (
        f"Mean P@5 {metrics['precision_at_5']:.3f} is below {MIN_MEAN_PRECISION_AT_5}"
    )


def test_mean_mrr_at_10(real_index, queries):
    metrics = evaluate(real_index, queries)
    assert metrics["mrr_at_10"] >= MIN_MEAN_MRR_AT_10


def test_most_queries_find_a_relevant_page_in_the_top_5(real_index, queries):
    metrics = evaluate(real_index, queries)
    misses = [row["query"] for row in metrics["queries"] if row["rank"] is None]
    assert len(misses) <= len(queries) - MIN_QUERIES_HIT_IN_TOP_5, (
        f"Too many queries without a relevant page in the top 5: {misses}"
    )


def test_title_boost_and_pagerank_do_not_hurt_relevance(real_index, queries):
    bm25_only = evaluate(
        real_index, queries, use_title=False, use_pagerank=False, use_proximity=False, use_synonyms=False
    )
    with_title = evaluate(
        real_index, queries, use_title=True, use_pagerank=False, use_proximity=False, use_synonyms=False
    )
    full = evaluate(
        real_index, queries, use_title=True, use_pagerank=True, use_proximity=False, use_synonyms=False
    )
    with_proximity = evaluate(real_index, queries, use_synonyms=False)
    with_synonyms = evaluate(real_index, queries)
    # Each added signal should keep or raise mean precision and MRR.
    stages = [bm25_only, with_title, full, with_proximity, with_synonyms]
    for before, after in zip(stages, stages[1:]):
        assert after["precision_at_5"] >= before["precision_at_5"] - 1e-9
        assert after["mrr_at_10"] >= before["mrr_at_10"] - 1e-9
    assert with_proximity["mrr_at_10"] > full["mrr_at_10"]


def test_real_index_typo_synonym_and_site_features(real_index):
    assert len(real_index.sites()) == 12
    assert sum(pages for _, pages in real_index.sites()) == real_index.num_docs

    typo = search(real_index, "pthon list comprehnsion")
    assert typo["did_you_mean"] == "python list comprehension"
    assert typo["total"] > 0

    synonym = search(real_index, "func")
    assert synonym["results"]
    assert any(row["explain"]["matched_synonyms"] for row in synonym["results"])

    filtered = search(real_index, "state", site="react.dev")
    assert filtered["results"]
    assert all(row["url"].startswith("https://react.dev/") for row in filtered["results"])
    other = search(real_index, "state", site="example.invalid")
    assert other["total"] == 0 and "example.invalid" in other["notice"]


def test_phrase_queries_keep_their_exact_phrase_row(real_index, queries):
    for item in queries:
        if '"' not in item["query"]:
            continue
        metrics = evaluate(real_index, [item])
        row = metrics["queries"][0]
        assert row["rank"] is not None and row["rank"] <= 5, item["query"]
