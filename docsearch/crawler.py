"""Polite documentation crawler.

The crawler reads robots.txt, fetches allowed pages at a fixed delay per host,
removes duplicate pages by content hash and saves every kept page as one JSON
line. All queue state lives in a small SQLite file, so a stopped crawl can be
resumed with the same command.

Usage::

    python -m docsearch.crawler --seeds data/seeds.json \
        --out data/corpus/pages.jsonl --state data/crawl_state.sqlite \
        --max-pages 700 --delay 0.4
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sqlite3
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urljoin, urlsplit

import httpx
from bs4 import BeautifulSoup

from .robots import DEFAULT_TOKEN, RobotsRules
from .text import normalize_text
from .urls import in_scope, is_skipped_asset, normalize_url

# Change the contact URL to your own repository before a public crawl.
DEFAULT_USER_AGENT = (
    "DocsSearchBot/1.0 (+https://github.com/your-name/devseek; "
    "polite documentation crawler; obeys robots.txt)"
)
REMOVE_SELECTORS = (
    "script", "style", "noscript", "template", "svg", "canvas", "iframe",
    "form", "button", "select", "nav", "footer", "aside",
)
# Site menus, sidebars and tables of contents repeat on every page. They are
# removed from the indexed text so boilerplate does not drown the real content.
# Links inside them are still collected for the crawl frontier.
BOILERPLATE_SELECTORS = (
    "[role='navigation']", "[role='banner']", "[role='contentinfo']", "[role='search']",
    ".menu", ".mainmenu", ".submenu", ".navbar", ".navigation", ".site-nav",
    ".sidebar", ".breadcrumbs", ".breadcrumb", ".toc", "#toc", ".table-of-contents",
)
_CONTROL_CHARS = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


@dataclass
class FetchResult:
    status: int
    text: str = ""
    content_type: str = ""
    url: str = ""
    retry_after: float = 0.0


@dataclass(frozen=True)
class Seed:
    url: str
    host: str
    path: str
    scope: str
    max_pages: int


class HttpFetcher:
    """Fetch pages with httpx, identifying the crawler in every request."""

    def __init__(self, user_agent: str = DEFAULT_USER_AGENT, timeout: float = 15.0, transport=None):
        self.user_agent = user_agent
        self.client = httpx.Client(
            headers={
                "User-Agent": user_agent,
                "Accept": "text/html,application/xhtml+xml;q=0.9,*/*;q=0.1",
            },
            follow_redirects=True,
            timeout=timeout,
            transport=transport,
        )

    def get(self, url: str) -> FetchResult | None:
        try:
            response = self.client.get(url)
        except httpx.HTTPError:
            return None
        content_type = response.headers.get("content-type", "")
        text = response.text if "html" in content_type.lower() or "text/" in content_type.lower() else ""
        retry_after = 0.0
        header = response.headers.get("retry-after", "").strip()
        if header.isdigit():
            retry_after = min(float(header), 120.0)
        return FetchResult(
            status=response.status_code,
            text=text,
            content_type=content_type,
            url=str(response.url),
            retry_after=retry_after,
        )

    def close(self) -> None:
        self.client.close()


def load_seeds(path: str | Path) -> list[Seed]:
    """Read seeds from a JSON file: ``[{"url", "scope", "max_pages"}]``."""
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    seeds: list[Seed] = []
    for item in raw:
        url = normalize_url(item["url"])
        if not url:
            raise ValueError(f"Invalid seed URL: {item.get('url')!r}")
        parts = urlsplit(url)
        scope = item.get("scope")
        if not scope:
            scope = parts.path if parts.path.endswith("/") else parts.path + "/"
        if not scope.startswith("/"):
            scope = "/" + scope
        seeds.append(
            Seed(
                url=url,
                host=parts.hostname or "",
                path=parts.path or "/",
                scope=scope,
                max_pages=int(item.get("max_pages", 100)),
            )
        )
    return seeds


def extract_page(html: str, base_url: str) -> dict | None:
    """Extract title, clean body text and absolute links from an HTML page."""
    if not html or not html.strip():
        return None
    soup = BeautifulSoup(html, "html.parser")

    # Collect links first: sidebars and nav menus are the main way to discover
    # the next pages. They are removed from the text afterwards.
    links: list[str] = []
    for anchor in soup.find_all("a", href=True):
        href = (anchor.get("href") or "").strip()
        if not href or href.startswith(("#", "javascript:", "mailto:", "tel:", "data:")):
            continue
        absolute = normalize_url(urljoin(base_url, href))
        if absolute:
            links.append(absolute)
    links = list(dict.fromkeys(links))

    for tag in soup(REMOVE_SELECTORS):
        tag.decompose()
    for tag in soup.select(", ".join(BOILERPLATE_SELECTORS)):
        if tag.parent is not None:
            tag.decompose()

    root = (
        soup.find("main")
        or soup.find("article")
        or soup.find(attrs={"role": "main"})
        or soup.body
        or soup
    )

    h1 = root.find("h1") or soup.find("h1")
    title = normalize_text(h1.get_text(" ", strip=True)) if h1 else ""
    if not title:
        title_tag = soup.find("title")
        if title_tag:
            title = normalize_text(title_tag.get_text(" ", strip=True))
    if not title:
        title = urlsplit(base_url).path.rstrip("/").rsplit("/", 1)[-1] or base_url

    text = normalize_text(root.get_text(" ", strip=True))
    text = _CONTROL_CHARS.sub("", text)
    if not text:
        return None
    return {"title": title, "text": text, "links": links}


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class Crawler:
    """Breadth-first crawler with robots.txt support, rate limiting and resume."""

    def __init__(
        self,
        seeds: list[Seed],
        out_path: str | Path,
        state_path: str | Path,
        *,
        max_pages: int = 500,
        delay: float = 0.5,
        max_depth: int = 8,
        min_text_length: int = 200,
        max_text_chars: int = 150_000,
        retry_failed: bool = False,
        rate_limit_backoff: float = 10.0,
        agent_token: str = DEFAULT_TOKEN,
        fetcher=None,
        sleep=time.sleep,
        time_func=time.time,
        log=None,
    ):
        self.seeds = seeds
        self.out_path = Path(out_path)
        self.state_path = Path(state_path)
        self.max_pages = max_pages
        self.delay = delay
        self.max_depth = max_depth
        self.min_text_length = min_text_length
        self.max_text_chars = max_text_chars
        self.retry_failed = retry_failed
        self.rate_limit_backoff = rate_limit_backoff
        self.agent_token = agent_token
        self.fetcher = fetcher or HttpFetcher()
        self.sleep = sleep
        self.time = time_func
        self.log = log or (lambda message: None)
        self.conn: sqlite3.Connection | None = None
        self._robots_cache: dict[str, RobotsRules | None] = {}
        self._host_last: dict[str, float] = {}

    # -- state -------------------------------------------------------------

    def _init_state(self) -> None:
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        self.out_path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(self.state_path), isolation_level=None)
        self.conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS queue (
                url TEXT PRIMARY KEY,
                seed TEXT NOT NULL,
                depth INTEGER NOT NULL DEFAULT 0,
                state TEXT NOT NULL DEFAULT 'queued',
                status INTEGER,
                reason TEXT,
                discovered_at TEXT,
                processed_at TEXT
            );
            CREATE TABLE IF NOT EXISTS host_state (
                host TEXT PRIMARY KEY,
                last_request REAL
            );
            CREATE TABLE IF NOT EXISTS host_robots (
                host TEXT PRIMARY KEY,
                body TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS hashes (
                hash TEXT PRIMARY KEY,
                url TEXT NOT NULL
            );
            """
        )

    def _enqueue(self, url: str, seed_url: str, depth: int) -> None:
        self.conn.execute(
            "INSERT OR IGNORE INTO queue (url, seed, depth, state, discovered_at) VALUES (?, ?, ?, 'queued', ?)",
            (url, seed_url, depth, _utc_now()),
        )

    def _set_state(self, url: str, state: str, status: int | None = None, reason: str | None = None) -> None:
        self.conn.execute(
            "UPDATE queue SET state = ?, status = ?, reason = ?, processed_at = ? WHERE url = ?",
            (state, status, reason, _utc_now(), url),
        )

    # -- politeness --------------------------------------------------------

    def _robots_for(self, host: str) -> RobotsRules | None:
        if host in self._robots_cache:
            return self._robots_cache[host]
        row = self.conn.execute("SELECT body FROM host_robots WHERE host = ?", (host,)).fetchone()
        if row is not None:
            rules = RobotsRules(row[0], self.agent_token)
            self._robots_cache[host] = rules
            return rules
        self._note_request(host)
        result = self.fetcher.get(f"https://{host}/robots.txt")
        if result is None:
            return None
        if result.status in (401, 403):
            body = "User-agent: *\nDisallow: /"
        elif result.status >= 500 or result.status == 429:
            return None
        elif result.status >= 400:
            body = ""  # no robots.txt: everything is allowed
        else:
            body = result.text
        self.conn.execute("INSERT OR REPLACE INTO host_robots (host, body) VALUES (?, ?)", (host, body))
        rules = RobotsRules(body, self.agent_token)
        self._robots_cache[host] = rules
        return rules

    def _wait_for_host(self, host: str, delay: float) -> None:
        last = self._host_last.get(host)
        if last is None:
            row = self.conn.execute("SELECT last_request FROM host_state WHERE host = ?", (host,)).fetchone()
            if row is not None and row[0] is not None:
                last = float(row[0])
                self._host_last[host] = last
        if last is not None:
            wait = delay - (self.time() - last)
            if wait > 0:
                self.sleep(wait)

    def _note_request(self, host: str) -> None:
        now = self.time()
        self._host_last[host] = now
        self.conn.execute(
            "INSERT INTO host_state (host, last_request) VALUES (?, ?) "
            "ON CONFLICT(host) DO UPDATE SET last_request = excluded.last_request",
            (host, now),
        )

    # -- main loop ---------------------------------------------------------

    def run(self) -> dict:
        """Crawl until the page budget is used or the queue is empty."""
        self._init_state()
        if self.retry_failed:
            retried = self.conn.execute(
                "UPDATE queue SET state = 'queued', status = NULL, reason = NULL, processed_at = NULL "
                "WHERE state = 'failed'"
            ).rowcount
            if retried:
                self.log(f"Re-queued {retried} failed URLs")
        for seed in self.seeds:
            self._enqueue(seed.url, seed.url, 0)
        seed_by_url = {s.url: s for s in self.seeds}
        counts = {s.url: 0 for s in self.seeds}
        for seed_url, count in self.conn.execute(
            "SELECT seed, COUNT(*) FROM queue WHERE state = 'done' GROUP BY seed"
        ):
            counts[seed_url] = count

        stats = {"written": 0, "skipped": 0, "failed": 0, "duplicates": 0}
        try:
            while stats["written"] < self.max_pages:
                row = self.conn.execute(
                    "SELECT url, seed, depth FROM queue WHERE state = 'queued' ORDER BY rowid LIMIT 1"
                ).fetchone()
                if row is None:
                    break
                url, seed_url, depth = row
                seed = seed_by_url.get(seed_url)
                if seed is None:
                    self._set_state(url, "skipped", reason="unknown seed")
                    continue
                if counts.get(seed_url, 0) >= seed.max_pages:
                    self._set_state(url, "skipped", reason="seed page limit")
                    continue
                host = urlsplit(url).hostname or ""
                rules = self._robots_for(host)
                if rules is None:
                    self._set_state(url, "failed", reason="robots.txt unavailable")
                    stats["failed"] += 1
                    continue
                path = urlsplit(url).path or "/"
                if not rules.can_fetch(path):
                    self._set_state(url, "skipped", reason="disallowed by robots.txt")
                    stats["skipped"] += 1
                    continue
                delay = max(self.delay, rules.crawl_delay() or 0.0)
                self._wait_for_host(host, delay)
                self._note_request(host)

                result = self.fetcher.get(url)
                if result is not None and result.status == 429:
                    # Rate limited: back off as the server asks and try once more.
                    wait = result.retry_after if result.retry_after > 0 else self.rate_limit_backoff
                    self.log(f"rate limited (429) on {url}; waiting {wait:.1f}s before one retry")
                    self.sleep(wait)
                    self._note_request(host)
                    result = self.fetcher.get(url)
                if result is None:
                    self._set_state(url, "failed", reason="network error")
                    stats["failed"] += 1
                    continue
                if result.status != 200:
                    self._set_state(url, "failed", status=result.status, reason=f"http {result.status}")
                    stats["failed"] += 1
                    continue
                content_type = (result.content_type or "").lower()
                if content_type and "html" not in content_type:
                    self._set_state(url, "skipped", status=200, reason="not html")
                    stats["skipped"] += 1
                    continue
                page = extract_page(result.text, result.url or url)
                if page is None or len(page["text"]) < self.min_text_length:
                    self._set_state(url, "skipped", status=200, reason="too little text")
                    stats["skipped"] += 1
                    continue
                text = page["text"][: self.max_text_chars]
                digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
                if self.conn.execute("SELECT 1 FROM hashes WHERE hash = ?", (digest,)).fetchone():
                    self._set_state(url, "duplicate", status=200, reason="duplicate content")
                    stats["duplicates"] += 1
                    continue

                record = {
                    "url": url,
                    "title": page["title"] or url,
                    "text": text,
                    "links": page["links"],
                    "fetched_at": _utc_now(),
                    "content_hash": digest,
                    "status": 200,
                    "seed": seed_url,
                }
                with open(self.out_path, "a", encoding="utf-8") as handle:
                    handle.write(json.dumps(record, ensure_ascii=False) + "\n")
                self.conn.execute("INSERT OR IGNORE INTO hashes (hash, url) VALUES (?, ?)", (digest, url))
                self._set_state(url, "done", status=200)
                counts[seed_url] += 1
                stats["written"] += 1
                self.log(f"[{self.agent_token}] {stats['written']}/{self.max_pages} {url}")

                if depth < self.max_depth and counts[seed_url] < seed.max_pages:
                    for link in page["links"]:
                        if is_skipped_asset(link):
                            continue
                        if not in_scope(link, seed.host, seed.path, seed.scope):
                            continue
                        # Stay on https when the seed is https, even if the page
                        # links to its own host with plain http.
                        if link.startswith("http://") and seed.url.startswith("https://"):
                            link = "https://" + link[len("http://"):]
                        self._enqueue(link, seed_url, depth + 1)
        finally:
            summary = {
                "written_this_run": stats["written"],
                "skipped_this_run": stats["skipped"],
                "failed_this_run": stats["failed"],
                "duplicates_this_run": stats["duplicates"],
            }
            if self.conn is not None:
                for state, count in self.conn.execute("SELECT state, COUNT(*) FROM queue GROUP BY state"):
                    summary[f"queue_{state}"] = count
                summary["queue_left"] = self.conn.execute(
                    "SELECT COUNT(*) FROM queue WHERE state = 'queued'"
                ).fetchone()[0]
                self.conn.close()
                self.conn = None
        return summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Crawl documentation sites into a JSONL corpus.")
    parser.add_argument("--seeds", default="data/seeds.json", help="JSON file with seed URLs")
    parser.add_argument("--out", default="data/corpus/pages.jsonl", help="output JSONL file")
    parser.add_argument("--state", default="data/crawl_state.sqlite", help="crawler state database")
    parser.add_argument("--max-pages", type=int, default=500, help="pages to fetch in this run")
    parser.add_argument("--delay", type=float, default=0.5, help="minimum seconds between requests to one host")
    parser.add_argument("--max-depth", type=int, default=8)
    parser.add_argument("--timeout", type=float, default=15.0)
    parser.add_argument("--user-agent", default=DEFAULT_USER_AGENT)
    parser.add_argument("--reset", action="store_true", help="delete state and output, start from scratch")
    parser.add_argument("--retry-failed", action="store_true", help="put failed URLs back in the queue before resuming")
    args = parser.parse_args(argv)

    out_path = Path(args.out)
    state_path = Path(args.state)
    if args.reset:
        for path in (out_path, state_path):
            if path.exists():
                path.unlink()

    seeds = load_seeds(args.seeds)
    fetcher = HttpFetcher(user_agent=args.user_agent, timeout=args.timeout)
    crawler = Crawler(
        seeds,
        out_path,
        state_path,
        max_pages=args.max_pages,
        delay=args.delay,
        max_depth=args.max_depth,
        retry_failed=args.retry_failed,
        fetcher=fetcher,
        log=lambda message: print(message, flush=True),
    )
    print(f"Starting crawl: {len(seeds)} seeds, budget {args.max_pages} pages", flush=True)
    try:
        summary = crawler.run()
    finally:
        fetcher.close()
    print("Done: " + json.dumps(summary, sort_keys=True), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
