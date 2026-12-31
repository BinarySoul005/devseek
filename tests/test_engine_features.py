"""Tests for typo correction, autocomplete, filters, cache and query log."""

from __future__ import annotations

from fastapi.testclient import TestClient

from conftest import COMPREHENSIONS, SQLITE_INDEXES
from docsearch.api import create_app
from docsearch.querylog import QueryLogger, main as querylog_main, read_log, summarize, zero_result_queries
from docsearch.suggest import suggest
from docsearch.typos import SpellIndex, edit_distance


def make_app(fixture_index_path, tmp_path, **options):
    return create_app(
        index_path=fixture_index_path,
        rate_limit_per_minute=0,
        cors_origins="*",
        web_dist=fixture_index_path.parent / "no-web-dist",
        query_log_path=tmp_path / "queries.jsonl",
        **options,
    )


def test_edit_distance_and_spell_index():
    assert edit_distance("pthon", "python") == 1
    assert edit_distance("recat", "react") == 1  # adjacent swap
    assert edit_distance("list", "python", 1) == 2

    spell = SpellIndex(
        {"python": 10, "dictionary": 5, "index": 4, "component": 8, "list": 9, "rare": 1}
    )
    assert spell.correct("pthon") == "python"
    assert spell.correct("dictionry") == "dictionary"
    assert spell.correct("indx") == "index"
    assert spell.correct("componet") == "component"
    assert spell.correct("raer") == "rare"  # swapped letters
    assert spell.correct("list") is None
    assert spell.correct("zzzzzz") is None


def test_suggest_completes_words_and_titles(fixture_index):
    items = suggest(fixture_index, "list comp")
    texts = [item["text"] for item in items]
    assert all(set(item) == {"text", "kind"} for item in items)
    assert any(text.lower() == "list comprehensions" for text in texts)

    completion = suggest(fixture_index, "comp")
    assert {item["kind"] for item in completion} == {"term", "title"}
    assert "List Comprehensions" in [item["text"] for item in completion]
    assert suggest(fixture_index, "   ") == []
    assert suggest(fixture_index, "zzzz") == []


def test_suggest_and_sites_endpoints(client):
    response = client.get("/api/suggest", params={"q": "comp"})
    assert response.status_code == 200
    body = response.json()
    assert body["query"] == "comp"
    assert body["suggestions"]
    assert "List Comprehensions" in [item["text"] for item in body["suggestions"]]

    assert client.get("/api/suggest").status_code == 422
    assert client.get("/api/suggest", params={"q": ""}).status_code == 422
    assert client.get("/api/suggest", params={"q": "x" * 65}).status_code == 422

    sites = client.get("/api/sites").json()
    assert sites["sites"] == [{"site": "docs.example.com", "pages": 16}]
    assert sites["pages"] == 16


def test_typo_correction_through_api(client):
    response = client.get("/api/search", params={"q": "sqlite indx"})
    assert response.status_code == 200
    body = response.json()
    assert body["did_you_mean"] == "sqlite index"
    assert body["corrections"] == {"indx": "index"}
    assert body["results"][0]["url"] == SQLITE_INDEXES


def test_site_filter_through_api(client):
    filtered = client.get("/api/search", params={"q": "list", "site": "docs.example.com"}).json()
    assert filtered["site"] == "docs.example.com"
    assert filtered["results"]
    assert all(row["url"].startswith("https://docs.example.com/") for row in filtered["results"])

    empty = client.get("/api/search", params={"q": "list", "site": "other.example.com"}).json()
    assert empty["total"] == 0
    assert empty["results"] == []
    assert "other.example.com" in empty["notice"]
    assert client.get("/api/search", params={"q": "list", "site": "x" * 101}).status_code == 422


def test_search_cache_and_query_log(fixture_index_path, tmp_path):
    app = make_app(fixture_index_path, tmp_path)
    log_path = tmp_path / "queries.jsonl"
    with TestClient(app) as test_client:
        first = test_client.get("/api/search", params={"q": "list comprehension"}).json()
        assert first["cached"] is False
        second = test_client.get("/api/search", params={"q": "list comprehension"}).json()
        assert second["cached"] is True
        assert [row["url"] for row in second["results"]] == [row["url"] for row in first["results"]]
        assert second["results"][0]["url"] == COMPREHENSIONS

        other_site = test_client.get(
            "/api/search", params={"q": "list comprehension", "site": "other.example.com"}
        ).json()
        assert other_site["cached"] is False
        assert other_site["total"] == 0

        empty = test_client.get("/api/search", params={"q": "quantum entanglement"}).json()
        assert empty["total"] == 0

        health = test_client.get("/api/health").json()
        assert health["cache"]["hits"] >= 1
        assert health["cache"]["entries"] >= 2
    app.state.index.close()

    entries = read_log(log_path)
    assert len(entries) == 4
    assert entries[0]["query"] == "list comprehension"
    assert entries[0]["total"] >= 1
    assert entries[0]["cached"] is False
    assert entries[1]["cached"] is True
    assert set(entries[0]) <= {"ts", "query", "total", "took_ms", "cached", "site"}
    assert entries[2]["site"] == "other.example.com"
    # The log holds no personal data: no address, user agent or headers.
    raw = log_path.read_text(encoding="utf-8")
    assert "127.0.0.1" not in raw and "testclient" not in raw.lower()

    assert zero_result_queries(log_path) == [("list comprehension", 1), ("quantum entanglement", 1)]
    summary = summarize(log_path)
    assert summary["searches"] == 4
    assert summary["zero_result_searches"] == 2
    assert summary["cache_hits"] == 1


def test_cache_can_be_disabled(fixture_index_path, tmp_path):
    app = make_app(fixture_index_path, tmp_path, cache_size=0)
    with TestClient(app) as test_client:
        assert test_client.get("/api/search", params={"q": "list"}).json()["cached"] is False
        assert test_client.get("/api/search", params={"q": "list"}).json()["cached"] is False
    app.state.index.close()


def test_query_logger_and_zero_result_report(tmp_path, capsys):
    path = tmp_path / "q.jsonl"
    logger = QueryLogger(path)
    entry = logger.log("react state", 12, 4.25)
    assert entry["query"] == "react state" and entry["total"] == 12
    assert set(entry) == {"ts", "query", "total", "took_ms", "cached"}
    logger.log("zzzz", 0, 1.0)
    logger.log("zzzz", 0, 0.8, site="react.dev")
    logger.log("react state", 12, 0.2, cached=True)

    assert zero_result_queries(path) == [("zzzz", 2)]
    assert querylog_main(["--path", str(path), "--zero"]) == 0
    out = capsys.readouterr().out
    assert "zzzz" in out and "| 2 |" in out

    assert querylog_main(["--path", str(path)]) == 0
    out = capsys.readouterr().out
    assert "Zero-result searches: 2" in out
    assert "Cache hits: 1" in out


def test_query_logger_creates_missing_folder(tmp_path):
    path = tmp_path / "nested" / "logs" / "queries.jsonl"
    QueryLogger(path).log("list", 3, 2.0)
    assert read_log(path)[0]["query"] == "list"
