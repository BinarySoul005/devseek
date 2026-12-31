"""Query log without personal data, and a zero-result report.

Every search appends one JSON line with the query, the number of results, the
time taken, whether the answer came from the cache and the optional site
filter. No IP address, user agent or other client detail is written.

Usage::

    python -m docsearch.querylog --path data/query_log.jsonl --zero
"""

from __future__ import annotations

import argparse
import json
import threading
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_LOG_PATH = ROOT / "data" / "query_log.jsonl"


class QueryLogger:
    """Append-only JSONL query log. Write errors never break a search."""

    def __init__(self, path: str | Path):
        self.path = Path(path)
        self._lock = threading.Lock()

    def log(
        self,
        query: str,
        total: int,
        took_ms: float,
        *,
        cached: bool = False,
        site: str | None = None,
    ) -> dict:
        entry = {
            "ts": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "query": query,
            "total": int(total),
            "took_ms": round(float(took_ms), 2),
            "cached": bool(cached),
        }
        if site:
            entry["site"] = site
        line = json.dumps(entry, ensure_ascii=False)
        try:
            with self._lock:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                with open(self.path, "a", encoding="utf-8") as handle:
                    handle.write(line + "\n")
        except OSError:
            pass
        return entry


def read_log(path: str | Path) -> list[dict]:
    """Read log entries; skip blank or broken lines."""
    entries: list[dict] = []
    log_path = Path(path)
    if not log_path.is_file():
        return entries
    with open(log_path, encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if not line:
                continue
            try:
                entry = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(entry, dict) and "query" in entry:
                entries.append(entry)
    return entries


def zero_result_queries(path: str | Path) -> list[tuple[str, int]]:
    """Return ``(query, count)`` for logged queries that found nothing."""
    counts = Counter(entry["query"] for entry in read_log(path) if entry.get("total", 0) == 0)
    return sorted(counts.items(), key=lambda item: (-item[1], item[0].lower()))


def summarize(path: str | Path) -> dict:
    entries = read_log(path)
    queries = Counter(entry["query"] for entry in entries)
    times = [float(entry["took_ms"]) for entry in entries if "took_ms" in entry]
    return {
        "searches": len(entries),
        "unique_queries": len(queries),
        "zero_result_searches": sum(1 for entry in entries if entry.get("total", 0) == 0),
        "cache_hits": sum(1 for entry in entries if entry.get("cached")),
        "mean_took_ms": round(sum(times) / len(times), 2) if times else 0.0,
        "top_queries": queries.most_common(10),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Report on the search query log (no personal data).")
    parser.add_argument("--path", default=str(DEFAULT_LOG_PATH))
    parser.add_argument("--zero", action="store_true", help="list queries that found nothing")
    args = parser.parse_args(argv)

    if args.zero:
        rows = zero_result_queries(args.path)
        if not rows:
            print("No zero-result queries in the log.")
            return 0
        print("| Query | Searches |")
        print("| --- | ---: |")
        for query, count in rows:
            print(f"| {query.replace('|', '/')} | {count} |")
        return 0

    summary = summarize(args.path)
    print(f"Searches: {summary['searches']} ({summary['unique_queries']} unique queries)")
    print(f"Zero-result searches: {summary['zero_result_searches']}")
    print(f"Cache hits: {summary['cache_hits']}")
    print(f"Mean time: {summary['mean_took_ms']} ms")
    if summary["top_queries"]:
        print("Top queries:")
        for query, count in summary["top_queries"]:
            print(f"  {count:4d}  {query}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
