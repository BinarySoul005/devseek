"""Tests for PageRank."""

from docsearch.pagerank import compute_pagerank


def test_scores_sum_to_one_and_follow_the_chain():
    ranks = compute_pagerank(
        ["a", "b", "c"],
        {"a": ["b"], "b": ["c"], "c": []},
    )
    assert abs(sum(ranks.values()) - 1.0) < 1e-6
    assert ranks["c"] > ranks["b"] > ranks["a"]


def test_cycle_gives_equal_rank():
    ranks = compute_pagerank(["a", "b", "c"], {"a": ["b"], "b": ["c"], "c": ["a"]})
    assert ranks["a"] == ranks["b"] == ranks["c"]
    assert abs(ranks["a"] - 1 / 3) < 1e-6


def test_more_incoming_links_rank_higher():
    ranks = compute_pagerank(
        ["hub", "x", "y", "p", "a", "b"],
        {
            "hub": ["x", "y"],
            "x": ["p"],
            "y": ["p"],
            "p": ["a", "b"],
            "a": ["hub"],
            "b": ["hub"],
        },
    )
    assert abs(sum(ranks.values()) - 1.0) < 1e-6
    assert ranks["p"] > ranks["x"]
    assert ranks["p"] > ranks["a"]
    assert ranks["a"] == ranks["b"]
    assert ranks["x"] == ranks["y"]


def test_dangling_pages_do_not_lose_score():
    ranks = compute_pagerank(["a", "b"], {"a": ["b"], "b": []})
    assert abs(sum(ranks.values()) - 1.0) < 1e-6
    assert ranks["b"] > ranks["a"]


def test_unknown_duplicate_and_self_links_are_ignored():
    ranks = compute_pagerank(
        ["a", "b"],
        {"a": ["a", "b", "b", "not-crawled"], "b": [], "ghost": ["a"]},
    )
    assert abs(sum(ranks.values()) - 1.0) < 1e-6
    assert ranks["b"] > ranks["a"]


def test_empty_graph():
    assert compute_pagerank([], {}) == {}
