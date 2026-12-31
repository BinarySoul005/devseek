"""Tests for the index builder and the read-only index reader."""

from __future__ import annotations

import json
import math
import sqlite3

import pytest

from conftest import BM25, COMPREHENSIONS, DICTIONARIES, FIXTURE_CORPUS, HTTP_CACHING, LISTS, SQLITE_INDEXES
from docsearch.indexer import SCHEMA_VERSION, SearchIndex, build_index, load_pages
from docsearch.text import stem


def test_load_pages_skips_broken_duplicate_and_invalid_rows(tmp_path):
    corpus = tmp_path / "pages.jsonl"
    good = {"url": "https://docs.example.com/a", "title": "A", "text": "Some useful text here."}
    lines = [
        json.dumps(good),
        "{not valid json",
        json.dumps({**good, "title": "Same URL again"}),
        json.dumps({"url": "https://docs.example.com/b", "title": "B", "text": "Some useful text here."}),
        json.dumps({"url": "https://docs.example.com/c", "title": "C", "text": "   "}),
        json.dumps({"url": "ftp://docs.example.com/d", "title": "D", "text": "Text"}),
        "",
    ]
    corpus.write_text("\n".join(lines), encoding="utf-8")
    pages = load_pages(corpus)
    assert [p["url"] for p in pages] == ["https://docs.example.com/a"]
    assert len(pages[0]["content_hash"]) == 64


def test_fixture_index_has_all_pages(fixture_index):
    assert fixture_index.num_docs == len(load_pages(FIXTURE_CORPUS)) == 16
    assert fixture_index.avgdl > 0
    assert fixture_index.total_tokens > 0
    assert fixture_index.distinct_terms > 100
    assert fixture_index.schema_version == SCHEMA_VERSION
    assert fixture_index.built_at.endswith("Z")


def test_postings_store_frequency_and_positions(fixture_index):
    assert fixture_index.doc_freq("append") == 1
    assert fixture_index.doc_freq("zzzzneverappears") == 0
    assert fixture_index.postings("zzzzneverappears") == []

    rows = fixture_index.postings(stem("indexes"))
    assert len(rows) >= 1
    for page_id, tf, positions in rows:
        assert tf == len(positions)
        assert positions == sorted(positions)
        assert all(isinstance(pos, int) for pos in positions)

    # "Cache" followed by "Control" is at consecutive positions in the caching page.
    cache_stem = stem("cache")
    meta = fixture_index.pages([pid for pid, _, _ in fixture_index.postings(cache_stem)])
    caching_ids = [pid for pid, row in meta.items() if row["url"] == HTTP_CACHING]
    assert len(caching_ids) == 1
    caching_id = caching_ids[0]
    postings = {
        term: {pid: (tf, pos) for pid, tf, pos in fixture_index.postings(term)}
        for term in (cache_stem, stem("control"))
    }
    cache_positions = postings[cache_stem][caching_id][1]
    control_positions = postings[stem("control")][caching_id][1]
    assert any(pos + 1 in control_positions for pos in cache_positions)


def test_title_terms_are_stored_and_searchable_including_title_only_words(fixture_index):
    comprehension_stem = stem("comprehensions")
    meta = fixture_index.pages([pid for pid, _, _ in fixture_index.postings(comprehension_stem)])
    row = next(r for r in meta.values() if r["url"] == COMPREHENSIONS)
    # The plural in the title stems to the same form as the singular in the body.
    assert comprehension_stem == stem("comprehension") == "comprehens"
    assert comprehension_stem in row["title_terms"].split()
    assert "list" in row["title_terms"].split()
    assert DICTIONARIES.endswith("/python/dictionaries")
    assert fixture_index.doc_freq(stem("comprehension")) >= 2


def test_vocab_and_site_are_stored(fixture_index):
    assert fixture_index.vocab_df("comprehension") >= 1
    assert fixture_index.vocab_df("comprehensions") >= 1
    assert fixture_index.vocab_df("zzzznope") == 0
    meta = fixture_index.pages([pid for pid, _, _ in fixture_index.postings(stem("comprehension"))])
    assert meta and all(row["site"] == "docs.example.com" for row in meta.values())
    assert fixture_index.sites() == [("docs.example.com", 16)]


def test_pagerank_and_incoming_links_are_stored(fixture_index):
    conn = sqlite3.connect(fixture_index.path.resolve().as_uri() + "?mode=ro", uri=True)
    try:
        rows = conn.execute("SELECT url, pagerank, incoming_links, length FROM pages").fetchall()
    finally:
        conn.close()
    assert abs(sum(row[1] for row in rows) - 1.0) < 1e-6
    by_url = {url: (rank, incoming, length) for url, rank, incoming, length in rows}
    assert by_url["https://docs.example.com/web/rest-api"][1] == 5
    assert max(r[2] for r in rows) == by_url["https://docs.example.com/web/rest-api"][1]
    assert by_url["https://docs.example.com/web/rest-api"][0] > 1 / len(rows)
    assert all(rank > 0 for rank, _, _ in by_url.values())
    assert by_url[LISTS][2] > 0 and by_url[SQLITE_INDEXES][2] > 0 and by_url[BM25][2] > 0
    assert math.isclose(fixture_index.max_pagerank, max(row[1] for row in rows), rel_tol=1e-9)


def test_index_is_opened_read_only(fixture_index):
    with pytest.raises(sqlite3.OperationalError):
        fixture_index._conn.execute("DELETE FROM pages")


def test_build_index_replaces_file_and_leaves_no_temp_file(tmp_path):
    out = tmp_path / "index.sqlite"
    out.write_bytes(b"old junk")
    stats = build_index(FIXTURE_CORPUS, out)
    assert stats["pages"] == 16
    assert out.read_bytes()[:15] == b"SQLite format 3"
    assert not list(tmp_path.glob("*.tmp"))
    # Rebuild a second time over the existing file.
    stats2 = build_index(FIXTURE_CORPUS, out)
    assert stats2["pages"] == 16
    index = SearchIndex(out)
    assert index.num_docs == 16
    index.close()


def test_build_index_rejects_empty_corpus(tmp_path):
    corpus = tmp_path / "empty.jsonl"
    corpus.write_text("", encoding="utf-8")
    with pytest.raises(ValueError):
        build_index(corpus, tmp_path / "index.sqlite")


def test_search_index_errors(tmp_path):
    with pytest.raises(FileNotFoundError):
        SearchIndex(tmp_path / "missing.sqlite")

    bad = tmp_path / "bad.sqlite"
    conn = sqlite3.connect(str(bad))
    conn.execute("CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
    conn.execute("INSERT INTO meta VALUES ('schema_version', '999')")
    conn.commit()
    conn.close()
    with pytest.raises(ValueError, match="schema version"):
        SearchIndex(bad)
