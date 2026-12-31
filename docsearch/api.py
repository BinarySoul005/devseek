"""FastAPI application: read-only search API and the built search page.

Endpoints
---------
GET /api/health   service and index status (never rate limited)
GET /api/search   query the index: q, page, page_size, site
GET /api/suggest  autocomplete suggestions for a partial query: q
GET /api/sites    documentation sites in the index, with page counts

Safety:
* ``q`` must be 1 to 256 characters and at most 16 words.
* Searches are rate limited per client (``RATE_LIMIT_PER_MINUTE``, default 60).
* Snippets and titles are returned as plain-text parts, never HTML.

Recent search answers are kept in a small in-memory cache (repeated queries
return faster), and every search is logged without personal data (query,
result count, time taken, cache flag, site filter) to ``QUERY_LOG_PATH``
(default ``data/query_log.jsonl``; set it to ``off`` to disable).

The index is opened read-only, so the service needs no database server and
survives restarts on free hosting that discards local file changes.

Run locally::

    uvicorn docsearch.api:app --host 0.0.0.0 --port 8000
"""

from __future__ import annotations

import os
import threading
import time
from collections import OrderedDict, defaultdict, deque
from pathlib import Path

from fastapi import FastAPI, HTTPException, Query, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from . import __version__
from .indexer import DEFAULT_INDEX, SearchIndex
from .querylog import DEFAULT_LOG_PATH, QueryLogger
from .ranking import DEFAULT_PAGE_SIZE, MAX_PAGE_SIZE, MAX_QUERY_CHARS, QueryError, search
from .suggest import suggest

ROOT = Path(__file__).resolve().parent.parent
WEB_DIST = ROOT / "web" / "dist"
DEFAULT_RATE_LIMIT = 60
RATE_WINDOW_SECONDS = 60.0
MAX_SUGGEST_CHARS = 64
DEFAULT_CACHE_SIZE = 256


class ResultCache:
    """Small in-memory LRU cache for recent search responses."""

    def __init__(self, max_entries: int = DEFAULT_CACHE_SIZE):
        self.max_entries = max_entries
        self._items: OrderedDict[tuple, dict] = OrderedDict()
        self._lock = threading.Lock()
        self.hits = 0
        self.misses = 0

    def get(self, key: tuple) -> dict | None:
        if self.max_entries <= 0:
            return None
        with self._lock:
            value = self._items.get(key)
            if value is None:
                self.misses += 1
                return None
            self._items.move_to_end(key)
            self.hits += 1
            return value

    def put(self, key: tuple, value: dict) -> None:
        if self.max_entries <= 0:
            return
        with self._lock:
            self._items[key] = value
            self._items.move_to_end(key)
            while len(self._items) > self.max_entries:
                self._items.popitem(last=False)

    def stats(self) -> dict:
        with self._lock:
            return {"entries": len(self._items), "hits": self.hits, "misses": self.misses}


class RateLimiter:
    """Sliding-window limiter: at most ``limit`` calls per key in 60 seconds."""

    def __init__(self, limit_per_minute: int, now=time.monotonic):
        self.limit = limit_per_minute
        self.now = now
        self._hits: dict[str, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def check(self, key: str) -> tuple[bool, int]:
        """Return ``(allowed, retry_after_seconds)`` and record the call."""
        if self.limit <= 0:
            return True, 0
        now = self.now()
        with self._lock:
            hits = self._hits[key]
            while hits and now - hits[0] >= RATE_WINDOW_SECONDS:
                hits.popleft()
            if len(hits) >= self.limit:
                retry = max(1, int(RATE_WINDOW_SECONDS - (now - hits[0])) + 1)
                return False, retry
            hits.append(now)
            if len(self._hits) > 5000:
                self._prune(now)
            return True, 0

    def _prune(self, now: float) -> None:
        stale = [key for key, hits in self._hits.items() if not hits or now - hits[-1] >= RATE_WINDOW_SECONDS]
        for key in stale:
            del self._hits[key]


def _client_key(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


def create_app(
    index_path: str | Path | None = None,
    rate_limit_per_minute: int | None = None,
    cors_origins: str | None = None,
    web_dist: str | Path | None = None,
    query_log_path: str | Path | None = None,
    cache_size: int = DEFAULT_CACHE_SIZE,
) -> FastAPI:
    """Build the FastAPI app. Arguments override the environment variables."""
    index_file = Path(
        index_path or os.environ.get("INDEX_PATH") or DEFAULT_INDEX
    )
    if rate_limit_per_minute is None:
        rate_limit_per_minute = int(os.environ.get("RATE_LIMIT_PER_MINUTE", str(DEFAULT_RATE_LIMIT)))
    if cors_origins is None:
        cors_origins = os.environ.get("CORS_ORIGINS", "*")
    origins = [origin.strip() for origin in cors_origins.split(",") if origin.strip()]
    if query_log_path is None:
        query_log_path = os.environ.get("QUERY_LOG_PATH", str(DEFAULT_LOG_PATH))
    log_file = str(query_log_path).strip()
    query_logger = None if log_file.lower() in ("", "off", "none") else QueryLogger(log_file)

    index = SearchIndex(index_file)
    limiter = RateLimiter(rate_limit_per_minute)
    suggest_limiter = RateLimiter(rate_limit_per_minute * 5 if rate_limit_per_minute > 0 else 0)
    cache = ResultCache(cache_size)

    app = FastAPI(
        title="DevSeek API",
        description="Search API for programming documentation.",
        version=__version__,
        docs_url="/api/docs",
        redoc_url=None,
        openapi_url="/api/openapi.json",
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=origins,
        allow_credentials=False,
        allow_methods=["GET"],
        allow_headers=["*"],
    )
    app.state.index = index

    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        if request.url.path.startswith("/api/"):
            response.headers.setdefault("Cache-Control", "no-store")
        return response

    @app.get("/api/health")
    def health() -> dict:
        return {
            "status": "ok",
            "version": __version__,
            "pages": index.num_docs,
            "terms": index.distinct_terms,
            "built_at": index.built_at,
            "schema_version": index.schema_version,
            "rate_limit_per_minute": limiter.limit,
            "cache": cache.stats(),
        }

    @app.get("/api/sites")
    def api_sites() -> dict:
        return {
            "sites": [{"site": site, "pages": pages} for site, pages in index.sites()],
            "pages": index.num_docs,
        }

    @app.get("/api/suggest", response_model=None)
    def api_suggest(
        request: Request,
        q: str = Query(..., min_length=1, max_length=MAX_SUGGEST_CHARS, description="Partial query"),
    ) -> dict | JSONResponse:
        allowed, retry_after = suggest_limiter.check(_client_key(request))
        if not allowed:
            return JSONResponse(
                status_code=429,
                content={"detail": "Too many suggestion requests. Please wait a moment."},
                headers={"Retry-After": str(retry_after)},
            )
        text = q.strip()
        return {"query": text, "suggestions": suggest(index, text) if text else []}

    @app.get("/api/search", response_model=None)
    def api_search(
        request: Request,
        response: Response,
        q: str = Query(..., min_length=1, max_length=MAX_QUERY_CHARS, description="Search query"),
        page: int = Query(1, ge=1, le=1000, description="Page number, starting at 1"),
        page_size: int = Query(
            DEFAULT_PAGE_SIZE, ge=1, le=MAX_PAGE_SIZE, description="Results per page (max 20)"
        ),
        site: str | None = Query(None, max_length=100, description="Only pages from this documentation site"),
    ) -> dict | JSONResponse:
        allowed, retry_after = limiter.check(_client_key(request))
        if not allowed:
            return JSONResponse(
                status_code=429,
                content={"detail": "Too many searches. Please wait a moment and try again."},
                headers={"Retry-After": str(retry_after)},
            )
        query = q.strip()
        if not query:
            raise HTTPException(status_code=422, detail="Query must contain at least one word.")
        site_filter = (site or "").strip().lower() or None
        cache_key = (query, page, page_size, site_filter)
        started = time.perf_counter()
        cached = cache.get(cache_key)
        if cached is not None:
            result = {
                **cached,
                "cached": True,
                "took_ms": round((time.perf_counter() - started) * 1000, 2),
            }
        else:
            try:
                result = search(index, query, page=page, page_size=page_size, site=site_filter)
            except QueryError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            result["cached"] = False
            cache.put(cache_key, dict(result))
        if query_logger is not None:
            query_logger.log(
                query,
                result["total"],
                result["took_ms"],
                cached=result["cached"],
                site=site_filter,
            )
        result["index"] = {
            "pages": index.num_docs,
            "built_at": index.built_at,
            "version": __version__,
        }
        return result

    @app.api_route("/api/{rest:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE"], response_model=None)
    def api_not_found(rest: str) -> JSONResponse:
        return JSONResponse(status_code=404, content={"detail": "API endpoint not found."})

    dist = Path(web_dist) if web_dist is not None else WEB_DIST
    if Path(dist).is_dir():
        app.mount("/", StaticFiles(directory=str(dist), html=True), name="web")

    return app


def __getattr__(name: str):
    # Build the default app on first access so importing this module for
    # tests does not need an index file on disk.
    if name == "app":
        global app
        app = create_app()
        return app
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
