"""Crawler tests: robots.txt, rate limit, scope, dedupe, resume, extraction."""

from __future__ import annotations

import json
import sqlite3
from urllib.parse import urlsplit

import httpx
import pytest

from docsearch.crawler import (
    DEFAULT_USER_AGENT,
    Crawler,
    FetchResult,
    HttpFetcher,
    Seed,
    extract_page,
)

BODY = (
    "Documentation pages explain a topic in enough detail for a reader to follow along. "
    "This paragraph is long enough that the crawler keeps the page and stores its text "
    "in the corpus for the indexer. "
)


def page_html(title: str, body: str = BODY, links=()) -> str:
    anchors = "".join(f'<a href="{href}">link</a>' for href in links)
    return (
        f"<html><head><title>{title} | Example Docs</title></head><body>"
        f"<nav>Home About Career</nav>"
        f"<main><h1>{title}</h1><p>{body}</p>{anchors}</main>"
        f"<script>var secret = 'scripttext';</script>"
        f"<footer>footer text</footer></body></html>"
    )


class FakeClock:
    def __init__(self, start: float = 1000.0):
        self.now = start
        self.sleeps: list[float] = []

    def time(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds


class FakeFetcher:
    """Serves canned pages and records the clock time of every request."""

    def __init__(self, pages: dict, robots: dict | None = None, clock: FakeClock | None = None):
        self.pages = pages
        self.robots = dict(robots or {})
        self.clock = clock
        self.requests: list[tuple[str, float | None]] = []

    def get(self, url: str) -> FetchResult | None:
        now = self.clock.time() if self.clock else None
        self.requests.append((url, now))
        parts = urlsplit(url)
        if parts.path == "/robots.txt":
            body = self.robots.get(parts.hostname)
            if body is None:
                return FetchResult(404, "", "text/plain", url)
            return FetchResult(200, body, "text/plain", url)
        item = self.pages.get(url)
        if item is None:
            return FetchResult(404, "missing", "text/html", url)
        if isinstance(item, FetchResult):
            return item
        return FetchResult(200, item, "text/html", url)

    def page_requests(self) -> list[tuple[str, float | None]]:
        return [r for r in self.requests if not r[0].endswith("/robots.txt")]


def make_seed(max_pages: int = 20) -> Seed:
    return Seed(
        url="https://example.com/docs",
        host="example.com",
        path="/docs",
        scope="/docs/",
        max_pages=max_pages,
    )


def read_jsonl(path) -> list[dict]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def queue_states(state_path) -> dict[str, dict]:
    conn = sqlite3.connect(str(state_path))
    conn.row_factory = sqlite3.Row
    try:
        rows = conn.execute("SELECT url, state, reason FROM queue").fetchall()
        return {row["url"]: dict(row) for row in rows}
    finally:
        conn.close()


def test_extract_page_reads_main_content_title_and_links():
    html = (
        "<html><head><title>Fallback title</title></head><body>"
        "<nav>Navigation links</nav>"
        "<main><h1>Real Title</h1><p>Main text here.</p>"
        '<a href="/docs/next">Next</a><a href="other.html#part">Other</a>'
        '<a href="/docs/next">Again</a><a href="javascript:void(0)">Bad</a>'
        "<script>alert(1)</script></main><footer>Footer words</footer></body></html>"
    )
    page = extract_page(html, "https://example.com/docs/page")
    assert page is not None
    assert page["title"] == "Real Title"
    assert "Main text here." in page["text"]
    assert "Navigation links" not in page["text"]
    assert "alert" not in page["text"]
    assert "Footer words" not in page["text"]
    assert page["links"] == ["https://example.com/docs/next", "https://example.com/docs/other.html"]


def test_extract_page_drops_menus_from_text_but_keeps_their_links():
    html = (
        "<html><body>"
        '<div class="menu mainmenu"><a href="/docs/guide">Guide</a><a href="/docs/api">API</a></div>'
        '<div class="sidebar"><a href="/docs/side">Side</a>Sidebar words</div>'
        "<div class=fancy><h1>Window Functions</h1><p>Real content about windows.</p></div>"
        "</body></html>"
    )
    page = extract_page(html, "https://example.com/docs/window")
    assert page["title"] == "Window Functions"
    assert page["text"] == "Window Functions Real content about windows."
    assert "Guide" not in page["text"] and "Sidebar words" not in page["text"]
    assert page["links"] == [
        "https://example.com/docs/guide",
        "https://example.com/docs/api",
        "https://example.com/docs/side",
    ]


def test_extract_page_uses_title_tag_and_article_fallback():
    html = "<html><head><title>Doc Title</title></head><body><article><p>Some body text.</p></article></body></html>"
    page = extract_page(html, "https://example.com/docs/page")
    assert page["title"] == "Doc Title"
    assert page["text"] == "Some body text."
    assert extract_page("", "https://example.com") is None


def test_http_fetcher_identifies_itself():
    seen: dict[str, str] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["user-agent"] = request.headers.get("user-agent", "")
        return httpx.Response(200, text="<html><body>ok</body></html>", headers={"content-type": "text/html"})

    fetcher = HttpFetcher(user_agent="DocsSearchBot/1.0 (+https://example.org/bot)", transport=httpx.MockTransport(handler))
    result = fetcher.get("https://example.com/docs")
    fetcher.close()
    assert result is not None and result.status == 200
    assert seen["user-agent"] == "DocsSearchBot/1.0 (+https://example.org/bot)"
    assert DEFAULT_USER_AGENT.startswith("DocsSearchBot/1.0")
    assert "https://" in DEFAULT_USER_AGENT


def test_crawler_follows_robots_scope_and_dedupes(tmp_path):
    base = "https://example.com"
    text_a = BODY + " Alpha page has its own words. " * 2
    links_a = [
        "/docs/b", "/docs/spam", "/docs/a/", "/docs/a#part", "/docs/a?x=1",
        "/docs/binary", "/docs/error", "/docs/thin",
    ]
    pages = {
        f"{base}/docs": page_html(
            "Docs Home",
            body=BODY + " Home page words. " * 2,
            links=["/docs/a", "/docs/private", "/docs/image.png", "/outside", "https://other.com/x", "mailto:a@b.c"],
        ),
        f"{base}/docs/a": page_html("Page A", body=text_a, links=links_a),
        f"{base}/docs/b": page_html("Page B", body=BODY + " Beta page has different words. " * 2),
        f"{base}/docs/spam": page_html(
            "Page A", body=text_a, links=links_a
        ),  # same title, text and anchors as page A
        f"{base}/docs/private": page_html("Private Page", body=BODY + " Private page words. " * 2),
        f"{base}/docs/binary": FetchResult(200, "not html", "application/pdf", f"{base}/docs/binary"),
        f"{base}/docs/error": FetchResult(500, "oops", "text/html", f"{base}/docs/error"),
        f"{base}/docs/thin": "<html><body><main><h1>Thin</h1><p>Too short.</p></main></body></html>",
    }
    robots = {"example.com": "User-agent: *\nDisallow: /docs/private\n"}
    fetcher = FakeFetcher(pages, robots)
    out = tmp_path / "pages.jsonl"
    state_path = tmp_path / "state.sqlite"

    crawler = Crawler([make_seed()], out, state_path, max_pages=20, delay=0.1, fetcher=fetcher)
    stats = crawler.run()

    records = read_jsonl(out)
    urls = [r["url"] for r in records]
    assert urls == [f"{base}/docs", f"{base}/docs/a", f"{base}/docs/b"]
    assert len(urls) == len(set(urls))
    assert stats["written_this_run"] == 3
    assert stats["duplicates_this_run"] == 1

    first = records[0]
    assert first["title"] == "Docs Home"
    assert "scripttext" not in first["text"]
    assert "footer text" not in first["text"]
    assert "https://example.com/docs/a" in first["links"]
    assert len(first["content_hash"]) == 64
    assert first["status"] == 200

    states = queue_states(state_path)
    assert states[f"{base}/docs/private"]["state"] == "skipped"
    assert states[f"{base}/docs/private"]["reason"] == "disallowed by robots.txt"
    assert states[f"{base}/docs/spam"]["state"] == "duplicate"
    assert states[f"{base}/docs/binary"]["state"] == "skipped"
    assert states[f"{base}/docs/error"]["state"] == "failed"
    assert states[f"{base}/docs/thin"]["state"] == "skipped"
    # Out-of-scope and asset URLs are never queued.
    assert f"{base}/docs/image.png" not in states
    assert f"{base}/outside" not in states
    assert "https://other.com/x" not in states

    requested = [url for url, _ in fetcher.page_requests()]
    assert f"{base}/docs/private" not in requested
    assert requested.count(f"{base}/docs/a") == 1  # slash, fragment and query variants merged


def test_crawler_upgrades_http_links_on_https_seeds(tmp_path):
    base = "https://example.com"
    pages = {
        f"{base}/docs": page_html("Docs Home", links=["http://example.com/docs/a"]),
        f"{base}/docs/a": page_html("Page A", body=BODY + " Alpha page text. " * 2),
    }
    fetcher = FakeFetcher(pages)
    out = tmp_path / "pages.jsonl"
    crawler = Crawler([make_seed()], out, tmp_path / "state.sqlite", max_pages=10, delay=0.0, fetcher=fetcher)
    crawler.run()
    assert [r["url"] for r in read_jsonl(out)] == [f"{base}/docs", f"{base}/docs/a"]
    assert [url for url, _ in fetcher.page_requests()] == [f"{base}/docs", f"{base}/docs/a"]


def test_crawler_waits_between_requests_to_same_host(tmp_path):
    base = "https://example.com"
    pages = {
        f"{base}/docs": page_html("Docs Home", links=["/docs/a"]),
        f"{base}/docs/a": page_html("Page A", body=BODY + " Alpha page text. " * 2, links=["/docs/b"]),
        f"{base}/docs/b": page_html("Page B", body=BODY + " Beta page text. " * 2),
    }
    clock = FakeClock()
    fetcher = FakeFetcher(pages, clock=clock)
    crawler = Crawler(
        [make_seed()],
        tmp_path / "pages.jsonl",
        tmp_path / "state.sqlite",
        max_pages=10,
        delay=0.5,
        fetcher=fetcher,
        sleep=clock.sleep,
        time_func=clock.time,
    )
    crawler.run()
    times = [t for _, t in fetcher.page_requests()]
    assert len(times) == 3
    for earlier, later in zip(times, times[1:]):
        assert later - earlier >= 0.5 - 1e-9
    assert clock.sleeps, "crawler must sleep to keep the rate"


def test_crawler_honors_crawl_delay_from_robots(tmp_path):
    base = "https://example.com"
    pages = {
        f"{base}/docs": page_html("Docs Home", links=["/docs/a"]),
        f"{base}/docs/a": page_html("Page A", body=BODY + " Alpha page text. " * 2),
    }
    clock = FakeClock()
    fetcher = FakeFetcher(pages, robots={"example.com": "User-agent: *\nAllow: /\nCrawl-delay: 2\n"}, clock=clock)
    crawler = Crawler(
        [make_seed()],
        tmp_path / "pages.jsonl",
        tmp_path / "state.sqlite",
        max_pages=10,
        delay=0.1,
        fetcher=fetcher,
        sleep=clock.sleep,
        time_func=clock.time,
    )
    crawler.run()
    times = [t for _, t in fetcher.page_requests()]
    assert len(times) == 2
    assert times[1] - times[0] >= 2.0 - 1e-9


def test_crawler_resumes_without_fetching_pages_twice(tmp_path):
    base = "https://example.com"
    pages = {
        f"{base}/docs": page_html("Docs Home", links=["/docs/a"]),
        f"{base}/docs/a": page_html("Page A", body=BODY + " Alpha page text. " * 2, links=["/docs/b"]),
        f"{base}/docs/b": page_html("Page B", body=BODY + " Beta page text. " * 2),
    }
    fetcher = FakeFetcher(pages)
    out = tmp_path / "pages.jsonl"
    state_path = tmp_path / "state.sqlite"

    first = Crawler([make_seed()], out, state_path, max_pages=1, delay=0.0, fetcher=fetcher)
    first_stats = first.run()
    assert first_stats["written_this_run"] == 1
    assert first_stats["queue_left"] >= 1

    second = Crawler([make_seed()], out, state_path, max_pages=10, delay=0.0, fetcher=fetcher)
    second_stats = second.run()
    assert second_stats["written_this_run"] == 2

    records = read_jsonl(out)
    assert [r["url"] for r in records] == [f"{base}/docs", f"{base}/docs/a", f"{base}/docs/b"]
    requested = [url for url, _ in fetcher.page_requests()]
    assert requested.count(f"{base}/docs/a") == 1
    assert requested.count(f"{base}/docs") == 1
    all_requested = [url for url, _ in fetcher.requests]
    assert all_requested.count(f"{base}/robots.txt") == 1  # robots.txt is cached in the state file
    assert second_stats["queue_left"] == 0


def test_crawler_stops_adding_links_at_seed_page_limit(tmp_path):
    base = "https://example.com"
    pages = {
        f"{base}/docs": page_html("Docs Home", links=["/docs/a", "/docs/b"]),
        f"{base}/docs/a": page_html("Page A"),
        f"{base}/docs/b": page_html("Page B"),
    }
    fetcher = FakeFetcher(pages)
    crawler = Crawler([make_seed(max_pages=1)], tmp_path / "pages.jsonl", tmp_path / "state.sqlite", max_pages=10, delay=0.0, fetcher=fetcher)
    stats = crawler.run()
    assert stats["written_this_run"] == 1
    assert len(read_jsonl(tmp_path / "pages.jsonl")) == 1


def test_crawler_backs_off_and_retries_once_on_429(tmp_path):
    base = "https://example.com"

    class RateLimitedOnceFetcher(FakeFetcher):
        def __init__(self, pages, robots, clock):
            super().__init__(pages, robots, clock)
            self.limited = False

        def get(self, url):
            if url == f"{base}/docs" and not self.limited:
                self.limited = True
                self.requests.append((url, self.clock.time()))
                return FetchResult(429, "slow down", "text/html", url, retry_after=4.0)
            return super().get(url)

    pages = {f"{base}/docs": page_html("Docs Home")}
    clock = FakeClock()
    fetcher = RateLimitedOnceFetcher(pages, robots={"example.com": "User-agent: *\nAllow: /\n"}, clock=clock)
    out = tmp_path / "pages.jsonl"
    crawler = Crawler(
        [make_seed()],
        out,
        tmp_path / "state.sqlite",
        max_pages=5,
        delay=0.1,
        fetcher=fetcher,
        sleep=clock.sleep,
        time_func=clock.time,
    )
    stats = crawler.run()
    assert stats["written_this_run"] == 1
    assert len(read_jsonl(out)) == 1
    assert fetcher.limited
    assert 4.0 in clock.sleeps
    docs_requests = [t for url, t in fetcher.requests if url == f"{base}/docs"]
    assert len(docs_requests) == 2 and docs_requests[1] - docs_requests[0] >= 4.0 - 1e-9


def test_crawler_retry_failed_requeues_errors(tmp_path):
    base = "https://example.com"

    class FlakyFetcher(FakeFetcher):
        def __init__(self, pages, robots):
            super().__init__(pages, robots)
            self.fail = True

        def get(self, url):
            if self.fail and url == f"{base}/docs":
                self.requests.append((url, None))
                return FetchResult(503, "down", "text/html", url)
            return super().get(url)

    pages = {f"{base}/docs": page_html("Docs Home")}
    fetcher = FlakyFetcher(pages, robots={"example.com": "User-agent: *\nAllow: /\n"})
    out = tmp_path / "pages.jsonl"
    state = tmp_path / "state.sqlite"
    first = Crawler([make_seed()], out, state, max_pages=5, delay=0.0, fetcher=fetcher)
    assert first.run()["failed_this_run"] == 1
    assert queue_states(state)[f"{base}/docs"]["state"] == "failed"

    # A plain resume leaves failed URLs alone.
    plain = Crawler([make_seed()], out, state, max_pages=5, delay=0.0, fetcher=fetcher)
    assert plain.run()["written_this_run"] == 0

    fetcher.fail = False
    retry = Crawler([make_seed()], out, state, max_pages=5, delay=0.0, retry_failed=True, fetcher=fetcher)
    assert retry.run()["written_this_run"] == 1
    assert queue_states(state)[f"{base}/docs"]["state"] == "done"


def test_crawler_skips_when_robots_is_unreachable(tmp_path):
    base = "https://example.com"
    pages = {f"{base}/docs": page_html("Docs Home")}

    class FailingRobotsFetcher(FakeFetcher):
        def get(self, url):
            if url.endswith("/robots.txt"):
                return FetchResult(503, "", "text/plain", url)
            return super().get(url)

    fetcher = FailingRobotsFetcher(pages, robots={"example.com": "User-agent: *\nAllow: /\n"})
    crawler = Crawler([make_seed()], tmp_path / "pages.jsonl", tmp_path / "state.sqlite", max_pages=5, delay=0.0, fetcher=fetcher)
    stats = crawler.run()
    assert stats["written_this_run"] == 0
    assert stats["failed_this_run"] == 1
    assert queue_states(tmp_path / "state.sqlite")[f"{base}/docs"]["reason"] == "robots.txt unavailable"


@pytest.mark.parametrize(
    "url,expected",
    [
        ("https://example.com/docs", "https://example.com/docs"),
        ("https://example.com/docs/", "https://example.com/docs"),
        ("https://example.com/docs#top", "https://example.com/docs"),
    ],
)
def test_seed_normalization(url, expected):
    from docsearch.urls import normalize_url

    assert normalize_url(url) == expected
