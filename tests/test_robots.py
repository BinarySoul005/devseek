"""Tests for robots.txt rules and URL helpers."""

from docsearch.robots import RobotsRules
from docsearch.urls import in_scope, is_skipped_asset, normalize_url


def test_normalize_url_strips_noise():
    assert normalize_url("HTTPS://Docs.Python.org:443/3/tutorial/?utm_source=x#top") == (
        "https://docs.python.org/3/tutorial"
    )
    assert normalize_url("https://fastapi.tiangolo.com/tutorial/") == "https://fastapi.tiangolo.com/tutorial"
    assert normalize_url("https://example.com//a///b/") == "https://example.com/a/b"
    assert normalize_url("https://example.com/") == "https://example.com/"
    assert normalize_url("https://example.com") == "https://example.com/"
    assert normalize_url("unknown") is None
    assert normalize_url("mailto:me@example.com") is None
    assert normalize_url("") is None
    assert normalize_url(None) is None


def test_asset_filter():
    assert is_skipped_asset("https://example.com/logo.png")
    assert is_skipped_asset("https://example.com/_static/screen.css")
    assert is_skipped_asset("https://example.com/archive.zip")
    assert is_skipped_asset("https://example.com/app.js")
    assert not is_skipped_asset("https://example.com/3/library/index.html")
    assert not is_skipped_asset("https://fastapi.tiangolo.com/tutorial/")


def test_scope_check():
    assert in_scope("https://docs.python.org/3/tutorial/classes.html", "docs.python.org", "/3/tutorial", "/3/tutorial/")
    assert in_scope("https://docs.python.org/3/tutorial", "docs.python.org", "/3/tutorial", "/3/tutorial/")
    assert not in_scope("https://docs.python.org/3/library/os.html", "docs.python.org", "/3/tutorial", "/3/tutorial/")
    assert not in_scope("https://example.org/3/tutorial/classes.html", "docs.python.org", "/3/tutorial", "/3/tutorial/")
    assert in_scope("https://www.sqlite.org/lang.html", "www.sqlite.org", "/docs.html", "/")


def test_disallow_and_allow_longest_match():
    rules = RobotsRules("User-agent: *\nDisallow: /private\nAllow: /private/public\nDisallow: /")
    assert not rules.can_fetch("/private/secret")
    assert rules.can_fetch("/private/public/page")
    assert not rules.can_fetch("/other")


def test_wildcards_and_end_anchor():
    rules = RobotsRules("User-agent: *\nDisallow: /*/files/\nDisallow: /*.json$\nDisallow: /search?*")
    assert not rules.can_fetch("/en-US/files/photo")
    assert rules.can_fetch("/en-US/docs/page")
    assert not rules.can_fetch("/data.json")
    assert rules.can_fetch("/data.json.html")
    assert not rules.can_fetch("/search?q=x")
    assert rules.can_fetch("/search")


def test_empty_disallow_allows_all():
    rules = RobotsRules("User-agent: *\nDisallow:\n")
    assert rules.can_fetch("/anything")
    assert rules.crawl_delay() is None


def test_specific_agent_group_beats_star_group():
    text = (
        "User-agent: *\n"
        "Disallow: /\n"
        "\n"
        "User-agent: DocsSearchBot\n"
        "Allow: /\n"
        "Crawl-delay: 2\n"
    )
    ours = RobotsRules(text, token="DocsSearchBot")
    other = RobotsRules(text, token="SomeOtherBot")
    assert ours.can_fetch("/docs/page")
    assert ours.crawl_delay() == 2.0
    assert not other.can_fetch("/docs/page")


def test_crawl_delay_uses_largest_value_for_our_groups():
    text = (
        "User-agent: DocsSearchBot\n"
        "Crawl-delay: 0.5\n"
        "\n"
        "User-agent: docssearchbot\n"
        "Crawl-delay: 3\n"
    )
    assert RobotsRules(text, token="DocsSearchBot").crawl_delay() == 3.0


def test_no_matching_group_allows_everything():
    rules = RobotsRules("User-agent: OtherBot\nDisallow: /\n", token="DocsSearchBot")
    assert rules.can_fetch("/docs/page")
    assert rules.crawl_delay() is None


def test_full_urls_are_accepted():
    rules = RobotsRules("User-agent: *\nDisallow: /api/\n")
    assert not rules.can_fetch("https://example.com/api/v1/users")
    assert rules.can_fetch("https://example.com/docs/intro")
