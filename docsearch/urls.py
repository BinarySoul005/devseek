"""URL helpers shared by the crawler, the indexer and PageRank."""

from __future__ import annotations

import re
from urllib.parse import urlsplit, urlunsplit

SKIP_EXTENSIONS = (
    ".png", ".jpg", ".jpeg", ".gif", ".svg", ".webp", ".ico", ".bmp", ".tif",
    ".css", ".js", ".mjs", ".map", ".json", ".xml", ".rss", ".atom", ".ics",
    ".pdf", ".zip", ".gz", ".tgz", ".bz2", ".xz", ".tar", ".whl", ".egg",
    ".txt", ".py", ".pyi", ".ipynb", ".rst", ".md", ".woff", ".woff2", ".ttf",
    ".eot", ".otf", ".mp4", ".webm", ".mp3", ".wav", ".ogg", ".epub", ".exe",
    ".dmg", ".msi", ".deb", ".rpm",
)

_MULTI_SLASH = re.compile(r"/{2,}")


def normalize_url(url: str | None) -> str | None:
    """Return a canonical absolute http(s) URL, or None if it is not usable.

    Normalization: lowercase scheme and host, drop default ports, drop the
    fragment and query string (documentation pages are identified by path),
    collapse repeated slashes and drop a trailing slash except on the root.
    """
    if not url:
        return None
    url = url.strip()
    if not url:
        return None
    try:
        parts = urlsplit(url)
    except ValueError:
        return None
    scheme = parts.scheme.lower()
    if scheme not in ("http", "https"):
        return None
    host = (parts.hostname or "").lower()
    if not host:
        return None
    try:
        port = parts.port
    except ValueError:
        return None
    if port in (80, 443) or port is None:
        netloc = host
    else:
        netloc = f"{host}:{port}"
    path = _MULTI_SLASH.sub("/", parts.path or "/")
    if not path.startswith("/"):
        path = "/" + path
    if len(path) > 1:
        path = path.rstrip("/") or "/"
    return urlunsplit((scheme, netloc, path, "", ""))


def site_of(url: str) -> str:
    """Return the documentation site (host without a leading ``www.``)."""
    host = (urlsplit(url).hostname or "").lower()
    return host[4:] if host.startswith("www.") else host


def is_skipped_asset(url: str) -> bool:
    """True for links to images, archives, code files and other non-page assets."""
    path = urlsplit(url).path.lower()
    return path.endswith(SKIP_EXTENSIONS)


def in_scope(url: str, seed_host: str, seed_path: str, seed_scope: str) -> bool:
    """True when ``url`` belongs to the seed's host and path scope.

    ``seed_path`` is the seed's normalized path; ``seed_scope`` is the path
    prefix (usually a directory ending in ``/``) shared by its pages.
    """
    parts = urlsplit(url)
    if (parts.hostname or "").lower() != seed_host:
        return False
    path = parts.path or "/"
    return path == seed_path or path.startswith(seed_scope)
