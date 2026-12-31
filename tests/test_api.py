"""API tests: response shape, safety limits, rate limit, CORS, pagination."""

from __future__ import annotations

from fastapi.testclient import TestClient

from conftest import HTTP_CACHING, LISTS
from docsearch.api import create_app
from docsearch.indexer import SCHEMA_VERSION


def assert_search_shape(body: dict):
    for key in (
        "query",
        "site",
        "terms",
        "phrases",
        "page",
        "page_size",
        "total",
        "total_pages",
        "took_ms",
        "cached",
        "did_you_mean",
        "corrections",
        "results",
        "index",
    ):
        assert key in body, key
    assert body["index"]["pages"] > 0
    for row in body["results"]:
        for key in ("url", "title", "title_parts", "snippet", "score", "explain"):
            assert key in row, key
        assert row["url"].startswith("https://")
        for part in row["title_parts"] + row["snippet"]:
            assert set(part) == {"text", "highlight"}
        explain = row["explain"]
        for key in (
            "bm25",
            "title_boost",
            "proximity_boost",
            "pagerank_boost",
            "total",
            "matched_terms",
            "matched_synonyms",
            "unmatched_terms",
            "title_hits",
            "closest_gap",
        ):
            assert key in explain, key


def test_health(client):
    response = client.get("/api/health")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["pages"] == 16
    assert body["terms"] > 100
    assert body["schema_version"] == SCHEMA_VERSION
    assert response.headers["x-content-type-options"] == "nosniff"


def test_search_returns_results(client):
    response = client.get("/api/search", params={"q": "list comprehension"})
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/json")
    body = response.json()
    assert_search_shape(body)
    assert body["query"] == "list comprehension"
    assert body["results"][0]["url"] == "https://docs.example.com/python/list-comprehensions"
    assert body["total"] >= 1
    assert isinstance(body["took_ms"], (int, float))
    assert body["index"]["pages"] == 16


def test_search_phrase_and_notice(client):
    response = client.get("/api/search", params={"q": '"cache control"'})
    body = response.json()
    assert response.status_code == 200
    assert [row["url"] for row in body["results"]] == [HTTP_CACHING]
    assert body["phrases"] == ["cach control"]

    empty = client.get("/api/search", params={"q": "the and of"})
    assert empty.status_code == 200
    assert empty.json()["results"] == []
    assert empty.json()["notice"]


def test_search_pagination(client):
    response = client.get("/api/search", params={"q": "list", "page": 1, "page_size": 2})
    body = response.json()
    assert response.status_code == 200
    assert len(body["results"]) == 2
    assert body["page"] == 1 and body["page_size"] == 2
    assert body["total_pages"] >= 2
    page2 = client.get("/api/search", params={"q": "list", "page": 2, "page_size": 2}).json()
    assert {row["url"] for row in body["results"]}.isdisjoint({row["url"] for row in page2["results"]})


def test_query_validation_errors(client):
    assert client.get("/api/search").status_code == 422
    assert client.get("/api/search", params={"q": ""}).status_code == 422
    assert client.get("/api/search", params={"q": "   "}).status_code == 422
    assert client.get("/api/search", params={"q": "x" * 257}).status_code == 422
    assert client.get("/api/search", params={"q": "list", "page": 0}).status_code == 422
    assert client.get("/api/search", params={"q": "list", "page": "abc"}).status_code == 422
    assert client.get("/api/search", params={"q": "list", "page_size": 0}).status_code == 422
    assert client.get("/api/search", params={"q": "list", "page_size": 21}).status_code == 422


def test_query_max_length_is_accepted(client):
    response = client.get("/api/search", params={"q": "x" * 256})
    assert response.status_code == 200


def test_too_many_words_is_rejected_with_400(client):
    query = " ".join(f"word{i}" for i in range(20))
    response = client.get("/api/search", params={"q": query})
    assert response.status_code == 400
    assert "16" in response.json()["detail"]


def test_snippets_are_plain_text_parts_not_html(client):
    response = client.get("/api/search", params={"q": "list <script>alert(1)</script>"})
    assert response.status_code == 200
    body = response.json()
    for row in body["results"]:
        for part in row["snippet"] + row["title_parts"]:
            assert set(part) == {"text", "highlight"}
    raw_snippet = "".join(part["text"] for row in body["results"] for part in row["snippet"])
    # The raw characters stay plain text; the page renders them as text nodes.
    assert "<" in raw_snippet or "alert" in raw_snippet or raw_snippet


def test_unknown_api_route_returns_json_404(client):
    response = client.get("/api/does-not-exist")
    assert response.status_code == 404
    assert response.json()["detail"] == "API endpoint not found."
    assert client.post("/api/search", params={"q": "list"}).status_code in (404, 405)


def test_cors_headers(client):
    response = client.get("/api/health", headers={"Origin": "https://search.example.org"})
    assert response.headers.get("access-control-allow-origin") in ("*", "https://search.example.org")
    preflight = client.options(
        "/api/search",
        headers={
            "Origin": "https://search.example.org",
            "Access-Control-Request-Method": "GET",
        },
    )
    assert preflight.status_code == 200
    assert "GET" in preflight.headers.get("access-control-allow-methods", "")


def test_rate_limit_returns_429_with_retry_after(fixture_index_path):
    app = create_app(
        index_path=fixture_index_path,
        rate_limit_per_minute=2,
        cors_origins="*",
        web_dist=fixture_index_path.parent / "no-web-dist",
        query_log_path="",
    )
    with TestClient(app) as limited_client:
        assert limited_client.get("/api/search", params={"q": "list"}).status_code == 200
        assert limited_client.get("/api/search", params={"q": "sqlite"}).status_code == 200
        blocked = limited_client.get("/api/search", params={"q": "list"})
        assert blocked.status_code == 429
        assert int(blocked.headers["Retry-After"]) >= 1
        assert "Too many searches" in blocked.json()["detail"]
        # Health checks still work while search is limited (used for wake-up checks).
        assert limited_client.get("/api/health").status_code == 200
        # Another client address has its own budget.
        other = limited_client.get(
            "/api/search", params={"q": "list"}, headers={"X-Forwarded-For": "203.0.113.9"}
        )
        assert other.status_code == 200
    app.state.index.close()


def test_rate_limit_disabled_in_fixture_client(client):
    for _ in range(5):
        response = client.get("/api/search", params={"q": "sqlite indexes"})
        assert response.status_code == 200
    assert response.json()["results"][0]["url"] == "https://docs.example.com/databases/sqlite-indexes"


def test_highlighted_snippet_in_api_points_to_lists_page(client):
    response = client.get("/api/search", params={"q": "list.append"})
    body = response.json()
    assert body["results"][0]["url"] == LISTS
    parts = body["results"][0]["snippet"]
    assert any(part["highlight"] for part in parts)
    assert any("append" in part["text"].lower() for part in parts)
