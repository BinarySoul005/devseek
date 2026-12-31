"""Build the inverted index (SQLite) from a crawled JSONL corpus.

The index stores, for every stem, its postings: the page id, term frequency
and the list of positions where the term appears. Positions make phrase
search possible. Page length, title stems, PageRank and document frequency
are stored next to the postings so a query needs no other data source.

The finished file is written to a temporary path and moved into place in one
step. The API opens it read-only, so the file can be deployed with the code.

Usage::

    python -m docsearch.indexer --corpus data/corpus/pages.jsonl --out data/index.sqlite
"""

from __future__ import annotations

import argparse
import bisect
import hashlib
import json
import os
import sqlite3
import threading
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

from .pagerank import compute_pagerank
from .suggest import title_tokens
from .text import STOPWORDS, normalize_text, stem, tokenize
from .typos import SpellIndex
from .urls import normalize_url, site_of

SCHEMA_VERSION = 2
ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CORPUS = ROOT / "data" / "corpus" / "pages.jsonl"
DEFAULT_INDEX = ROOT / "data" / "index.sqlite"

SCHEMA_SQL = """
CREATE TABLE meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE pages (
    id INTEGER PRIMARY KEY,
    url TEXT NOT NULL UNIQUE,
    site TEXT NOT NULL,
    title TEXT NOT NULL,
    text TEXT NOT NULL,
    length INTEGER NOT NULL,
    content_hash TEXT NOT NULL,
    pagerank REAL NOT NULL DEFAULT 0,
    incoming_links INTEGER NOT NULL DEFAULT 0,
    title_terms TEXT NOT NULL
);
CREATE TABLE vocab (
    word TEXT PRIMARY KEY,
    df INTEGER NOT NULL
) WITHOUT ROWID;
CREATE TABLE terms (
    term TEXT PRIMARY KEY,
    df INTEGER NOT NULL,
    cf INTEGER NOT NULL
) WITHOUT ROWID;
CREATE TABLE postings (
    term TEXT NOT NULL,
    page_id INTEGER NOT NULL,
    tf INTEGER NOT NULL,
    positions TEXT NOT NULL,
    PRIMARY KEY (term, page_id)
) WITHOUT ROWID;
"""


def load_pages(corpus_path: str | Path) -> list[dict]:
    """Read a JSONL corpus, drop broken rows and remove duplicate pages."""
    pages: list[dict] = []
    seen_urls: set[str] = set()
    seen_hashes: set[str] = set()
    with open(corpus_path, encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if not line:
                continue
            try:
                record = json.loads(line)
            except json.JSONDecodeError:
                continue
            url = normalize_url(record.get("url"))
            text = normalize_text(record.get("text") or "")
            if not url or not text:
                continue
            title = normalize_text(record.get("title") or "") or url
            digest = record.get("content_hash") or hashlib.sha256(text.encode("utf-8")).hexdigest()
            if url in seen_urls or digest in seen_hashes:
                continue
            seen_urls.add(url)
            seen_hashes.add(digest)
            links = [link for link in (normalize_url(x) for x in record.get("links") or []) if link]
            pages.append({"url": url, "title": title, "text": text, "links": links, "content_hash": digest})
    return pages


def build_index(
    corpus_path: str | Path,
    out_path: str | Path,
    *,
    log=None,
) -> dict:
    """Build the index file and return a small stats dictionary."""
    corpus_path = Path(corpus_path)
    out_path = Path(out_path)
    log = log or (lambda message: None)
    pages = load_pages(corpus_path)
    if not pages:
        raise ValueError(f"No usable pages found in {corpus_path}")
    num_docs = len(pages)

    # PageRank over links between crawled pages.
    urls = [page["url"] for page in pages]
    ranks = compute_pagerank(urls, {page["url"]: page["links"] for page in pages})
    page_ids = {url: i for i, url in enumerate(urls, start=1)}
    incoming = defaultdict(int)
    for page in pages:
        for link in set(page["links"]):
            if link != page["url"] and link in page_ids:
                incoming[link] += 1

    # Postings: term -> page id -> list of positions.
    postings: dict[str, dict[int, list[int]]] = defaultdict(dict)
    word_df: dict[str, int] = defaultdict(int)
    lengths: list[int] = []
    title_terms_list: list[str] = []
    total_tokens = 0
    for page_id, page in enumerate(pages, start=1):
        title_stems = [stem(tok) for tok in tokenize(page["title"]) if tok not in STOPWORDS]
        title_terms_list.append(" ".join(dict.fromkeys(title_stems)))
        # Index the title with the body so title words are always searchable.
        tokens = tokenize(page["title"] + "\n" + page["text"])
        for word in {tok for tok in tokens if tok not in STOPWORDS}:
            word_df[word] += 1
        length = 0
        for position, tok in enumerate(tokens):
            term = stem(tok)
            entry = postings[term].get(page_id)
            if entry is None:
                postings[term][page_id] = [position]
            else:
                entry.append(position)
            if tok not in STOPWORDS:
                length += 1
        length = max(length, 1)
        lengths.append(length)
        total_tokens += length
        if page_id % 100 == 0:
            log(f"indexed {page_id}/{num_docs} pages")

    avgdl = total_tokens / num_docs

    tmp_path = out_path.with_name(out_path.name + ".tmp")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    if tmp_path.exists():
        tmp_path.unlink()
    conn = sqlite3.connect(str(tmp_path))
    try:
        conn.executescript(SCHEMA_SQL)
        conn.executemany(
            "INSERT INTO pages (id, url, site, title, text, length, content_hash, pagerank, incoming_links, title_terms) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [
                (
                    page_id,
                    page["url"],
                    site_of(page["url"]),
                    page["title"],
                    page["text"],
                    lengths[page_id - 1],
                    page["content_hash"],
                    ranks.get(page["url"], 0.0),
                    incoming.get(page["url"], 0),
                    title_terms_list[page_id - 1],
                )
                for page_id, page in enumerate(pages, start=1)
            ],
        )
        vocab_rows = sorted(word_df.items())
        conn.executemany("INSERT INTO vocab (word, df) VALUES (?, ?)", vocab_rows)
        term_rows = []
        posting_rows = []
        for term in sorted(postings):
            docs = postings[term]
            term_rows.append((term, len(docs), sum(len(pos) for pos in docs.values())))
            for page_id, positions in docs.items():
                posting_rows.append((term, page_id, len(positions), ",".join(map(str, positions))))
        conn.executemany("INSERT INTO terms (term, df, cf) VALUES (?, ?, ?)", term_rows)
        conn.executemany("INSERT INTO postings (term, page_id, tf, positions) VALUES (?, ?, ?, ?)", posting_rows)

        meta = {
            "schema_version": SCHEMA_VERSION,
            "built_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "num_docs": num_docs,
            "avgdl": f"{avgdl:.6f}",
            "total_tokens": total_tokens,
            "distinct_terms": len(term_rows),
            "total_postings": len(posting_rows),
        }
        conn.executemany("INSERT INTO meta (key, value) VALUES (?, ?)", [(k, str(v)) for k, v in meta.items()])
        conn.commit()
    finally:
        conn.close()
    os.replace(tmp_path, out_path)

    stats = {
        "pages": num_docs,
        "terms": len(term_rows),
        "postings": len(posting_rows),
        "total_tokens": total_tokens,
        "avgdl": round(avgdl, 2),
        "index_bytes": out_path.stat().st_size,
    }
    log("index built: " + json.dumps(stats, sort_keys=True))
    return stats


class SearchIndex:
    """Read-only view of a finished index file. Safe to share between threads."""

    def __init__(self, path: str | Path):
        self.path = Path(path)
        if not self.path.is_file():
            raise FileNotFoundError(
                f"Index file not found: {self.path}. Build it with: python -m docsearch.indexer"
            )
        uri = self.path.resolve().as_uri() + "?mode=ro"
        self._conn = sqlite3.connect(uri, uri=True, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._lock = threading.Lock()
        meta = {row["key"]: row["value"] for row in self._conn.execute("SELECT key, value FROM meta")}
        version = int(meta.get("schema_version", 0))
        if version != SCHEMA_VERSION:
            raise ValueError(
                f"Index schema version {version} does not match expected {SCHEMA_VERSION}. Rebuild the index."
            )
        self.schema_version = version
        self.num_docs = int(meta["num_docs"])
        self.avgdl = float(meta["avgdl"])
        self.built_at = meta.get("built_at", "")
        self.total_tokens = int(meta.get("total_tokens", 0))
        self.distinct_terms = int(meta.get("distinct_terms", 0))
        row = self._conn.execute("SELECT COALESCE(MAX(pagerank), 0) AS m FROM pages").fetchone()
        self.max_pagerank = float(row["m"]) or 1.0
        self._vocab: dict[str, int] | None = None
        self._vocab_alpha: list[str] | None = None
        self._spell: SpellIndex | None = None
        self._sites: list[tuple[str, int]] | None = None
        self._titles: list[tuple[str, set[str]]] | None = None

    def close(self) -> None:
        self._conn.close()

    def page_urls(self) -> list[str]:
        """Return the URL of every page in the index."""
        with self._lock:
            rows = self._conn.execute("SELECT url FROM pages").fetchall()
        return [row["url"] for row in rows]

    def sites(self) -> list[tuple[str, int]]:
        """Return ``(site, page_count)`` pairs, largest site first."""
        if self._sites is None:
            with self._lock:
                rows = self._conn.execute(
                    "SELECT site, COUNT(*) AS pages FROM pages GROUP BY site "
                    "ORDER BY pages DESC, site"
                ).fetchall()
            self._sites = [(row["site"], int(row["pages"])) for row in rows]
        return list(self._sites)

    def _load_vocab(self) -> dict[str, int]:
        if self._vocab is None:
            with self._lock:
                rows = self._conn.execute("SELECT word, df FROM vocab").fetchall()
            self._vocab = {row["word"]: int(row["df"]) for row in rows}
        return self._vocab

    def vocab_df(self, word: str) -> int:
        """Number of pages that contain the raw (unstemmed) ``word``."""
        return self._load_vocab().get(word, 0)

    def correct_word(self, word: str) -> str | None:
        """Return a typo correction from the index vocabulary, or ``None``."""
        if self._spell is None:
            self._spell = SpellIndex(self._load_vocab())
        return self._spell.correct(word)

    def suggest_words(self, prefix: str, limit: int) -> list[str]:
        """Return vocabulary words that start with ``prefix``, most common first."""
        prefix = (prefix or "").lower()
        if not prefix or limit <= 0:
            return []
        vocab = self._load_vocab()
        if self._vocab_alpha is None:
            self._vocab_alpha = sorted(vocab)
        start = bisect.bisect_left(self._vocab_alpha, prefix)
        found: list[tuple[int, int, str]] = []
        for index in range(start, len(self._vocab_alpha)):
            word = self._vocab_alpha[index]
            if not word.startswith(prefix):
                break
            if word == prefix or len(word) < 2:
                continue
            df = vocab[word]
            # Common words first; code terms (with _ + #) stay eligible at df 1.
            if df < 2 and not any(mark in word for mark in "_+#"):
                continue
            found.append((-df, len(word), word))
        found.sort()
        return [word for _, _, word in found[:limit]]

    def suggest_titles(self, prefix: str, limit: int) -> list[str]:
        """Return page titles with a word that starts with ``prefix``."""
        prefix = (prefix or "").lower()
        if not prefix or limit <= 0:
            return []
        if self._titles is None:
            with self._lock:
                rows = self._conn.execute("SELECT title FROM pages").fetchall()
            titles: list[tuple[str, set[str]]] = []
            for row in rows:
                title = " ".join((row["title"] or "").replace("¶", " ").split())
                if title:
                    titles.append((title, title_tokens(title)))
            self._titles = titles
        matches = [
            (len(title), title)
            for title, words in self._titles
            if any(word.startswith(prefix) for word in words)
        ]
        matches.sort()
        return [title for _, title in matches[:limit]]

    def doc_freq(self, term: str) -> int:
        with self._lock:
            row = self._conn.execute("SELECT df FROM terms WHERE term = ?", (term,)).fetchone()
        return int(row["df"]) if row else 0

    def postings(self, term: str) -> list[tuple[int, int, list[int]]]:
        """Return ``(page_id, term_frequency, positions)`` rows for one stem."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT page_id, tf, positions FROM postings WHERE term = ?", (term,)
            ).fetchall()
        out = []
        for row in rows:
            positions = [int(x) for x in row["positions"].split(",") if x]
            out.append((int(row["page_id"]), int(row["tf"]), positions))
        return out

    def postings_tf(self, term: str) -> list[tuple[int, int]]:
        """Return ``(page_id, term_frequency)`` rows without decoding positions.

        Scoring needs only frequencies; positions are decoded just for phrase
        queries, which keeps common-word searches fast.
        """
        with self._lock:
            rows = self._conn.execute(
                "SELECT page_id, tf FROM postings WHERE term = ?", (term,)
            ).fetchall()
        return [(int(row["page_id"]), int(row["tf"])) for row in rows]

    def pages(self, ids: list[int]) -> dict[int, dict]:
        """Return page metadata (without full text) keyed by page id."""
        if not ids:
            return {}
        result: dict[int, dict] = {}
        with self._lock:
            for start in range(0, len(ids), 500):
                chunk = ids[start : start + 500]
                placeholders = ",".join("?" * len(chunk))
                rows = self._conn.execute(
                    "SELECT id, url, site, title, length, pagerank, incoming_links, title_terms "
                    f"FROM pages WHERE id IN ({placeholders})",
                    chunk,
                ).fetchall()
                for row in rows:
                    result[int(row["id"])] = dict(row)
        return result

    def texts(self, ids: list[int]) -> dict[int, str]:
        """Return the cleaned body text for the given page ids."""
        if not ids:
            return {}
        result: dict[int, str] = {}
        with self._lock:
            placeholders = ",".join("?" * len(ids))
            rows = self._conn.execute(
                f"SELECT id, text FROM pages WHERE id IN ({placeholders})", ids
            ).fetchall()
        for row in rows:
            result[int(row["id"])] = row["text"]
        return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build the search index from a JSONL corpus.")
    parser.add_argument("--corpus", default=str(DEFAULT_CORPUS))
    parser.add_argument("--out", default=str(DEFAULT_INDEX))
    args = parser.parse_args(argv)
    stats = build_index(args.corpus, args.out, log=lambda message: print(message, flush=True))
    print(f"Wrote {args.out} ({stats['index_bytes'] / 1_048_576:.1f} MB)", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
