"""Shared pytest fixtures: a small fixture index built from local pages."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from docsearch.api import create_app
from docsearch.indexer import SearchIndex, build_index

TESTS_DIR = Path(__file__).resolve().parent
ROOT = TESTS_DIR.parent
FIXTURE_CORPUS = TESTS_DIR / "fixtures" / "pages.jsonl"
REAL_INDEX = ROOT / "data" / "index.sqlite"
EVAL_QUERIES = ROOT / "eval" / "queries.json"

# Fixture page URLs used across the tests.
LISTS = "https://docs.example.com/python/lists"
COMPREHENSIONS = "https://docs.example.com/python/list-comprehensions"
DICTIONARIES = "https://docs.example.com/python/dictionaries"
SQLITE_INDEXES = "https://docs.example.com/databases/sqlite-indexes"
HTTP_CACHING = "https://docs.example.com/web/http-caching"
STATUS_CODES = "https://docs.example.com/web/status-codes"
BM25 = "https://docs.example.com/search/bm25"


@pytest.fixture(scope="session")
def fixture_index_path(tmp_path_factory) -> Path:
    out = tmp_path_factory.mktemp("fixture-index") / "index.sqlite"
    build_index(FIXTURE_CORPUS, out)
    return out


@pytest.fixture(scope="session")
def fixture_index(fixture_index_path):
    index = SearchIndex(fixture_index_path)
    yield index
    index.close()


@pytest.fixture()
def client(fixture_index_path):
    app = create_app(
        index_path=fixture_index_path,
        rate_limit_per_minute=0,
        cors_origins="*",
        web_dist=fixture_index_path.parent / "no-web-dist",
        query_log_path="",
    )
    with TestClient(app) as test_client:
        yield test_client
    app.state.index.close()
