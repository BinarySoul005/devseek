"""Relevance evaluation on a labelled query set.

Each query has a list of relevant URLs. Precision at 5 is the share of the
top 5 results that are relevant; MRR@10 is the reciprocal rank of the first
relevant result. The script compares ranking stages so you can show what
title boost, PageRank, proximity ranking and the synonym list add.

Usage::

    python -m docsearch.evaluate --index data/index.sqlite \
        --queries eval/queries.json --table
"""

from __future__ import annotations

import argparse
import json
import statistics
import time
from pathlib import Path

from .indexer import DEFAULT_INDEX, SearchIndex
from .ranking import PAGERANK_WEIGHT, PROXIMITY_WEIGHT, TITLE_WEIGHT, search

MODES: list[tuple[str, dict]] = [
    (
        "BM25 only",
        {"use_title": False, "use_pagerank": False, "use_proximity": False, "use_synonyms": False},
    ),
    (
        "BM25 + title boost",
        {"use_title": True, "use_pagerank": False, "use_proximity": False, "use_synonyms": False},
    ),
    (
        "BM25 + title boost + PageRank",
        {
            "use_title": True,
            "use_pagerank": True,
            "use_proximity": False,
            "use_synonyms": False,
        },
    ),
    (
        "BM25 + title + PageRank + proximity",
        {
            "use_title": True,
            "use_pagerank": True,
            "use_proximity": True,
            "use_synonyms": False,
        },
    ),
    (
        "All: + synonym list",
        {"use_title": True, "use_pagerank": True, "use_proximity": True, "use_synonyms": True},
    ),
]


def load_queries(path: str | Path) -> list[dict]:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    queries = data["queries"] if isinstance(data, dict) else data
    for item in queries:
        if "query" not in item or "relevant" not in item:
            raise ValueError("Each query needs 'query' and 'relevant' fields")
    return queries


def evaluate(
    index: SearchIndex,
    queries: list[dict],
    *,
    use_title: bool = True,
    use_pagerank: bool = True,
    use_proximity: bool = True,
    use_synonyms: bool = True,
    title_weight: float = TITLE_WEIGHT,
    pagerank_weight: float = PAGERANK_WEIGHT,
    proximity_weight: float = PROXIMITY_WEIGHT,
    k: int = 5,
) -> dict:
    """Score the ranking on ``queries`` with precision@k, MRR@10 and recall@k."""
    per_query: list[dict] = []
    for item in queries:
        relevant = set(item["relevant"])
        result = search(
            index,
            item["query"],
            page=1,
            page_size=k,
            use_title=use_title,
            use_pagerank=use_pagerank,
            use_proximity=use_proximity,
            use_synonyms=use_synonyms,
            title_weight=title_weight,
            pagerank_weight=pagerank_weight,
            proximity_weight=proximity_weight,
        )
        urls = [row["url"] for row in result["results"]]
        hits = [url for url in urls if url in relevant]
        rank = next((i + 1 for i, url in enumerate(urls) if url in relevant), None)
        per_query.append(
            {
                "query": item["query"],
                "precision_at_5": len(hits) / k,
                "recall_at_5": len(hits) / len(relevant) if relevant else 0.0,
                "mrr_at_10": 1.0 / rank if rank else 0.0,
                "hits": hits,
                "rank": rank,
                "top": urls,
            }
        )
    n = len(per_query) or 1
    return {
        "n": len(per_query),
        "precision_at_5": sum(row["precision_at_5"] for row in per_query) / n,
        "recall_at_5": sum(row["recall_at_5"] for row in per_query) / n,
        "mrr_at_10": sum(row["mrr_at_10"] for row in per_query) / n,
        "queries": per_query,
    }


def benchmark(index: SearchIndex, queries: list[dict], repeats: int = 10) -> dict:
    """Time the full search call (parse, score, snippets) for every query."""
    timings: list[float] = []
    for _ in range(repeats):
        for item in queries:
            started = time.perf_counter()
            search(index, item["query"], page=1, page_size=10)
            timings.append((time.perf_counter() - started) * 1000.0)
    timings.sort()

    def percentile(fraction: float) -> float:
        position = min(len(timings) - 1, int(round(fraction * (len(timings) - 1))))
        return timings[position]

    return {
        "runs": len(timings),
        "mean_ms": statistics.mean(timings),
        "median_ms": statistics.median(timings),
        "p95_ms": percentile(0.95),
        "max_ms": timings[-1],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Evaluate ranking quality on labelled queries.")
    parser.add_argument("--index", default=str(DEFAULT_INDEX))
    parser.add_argument("--queries", default="eval/queries.json")
    parser.add_argument("--table", action="store_true", help="print a Markdown table of ranking stages")
    parser.add_argument("--details", action="store_true", help="print per-query results for the full model")
    parser.add_argument("--benchmark", type=int, default=0, metavar="REPEATS", help="time queries N times")
    args = parser.parse_args(argv)

    index = SearchIndex(args.index)
    queries = load_queries(args.queries)
    print(f"Index: {index.num_docs} pages, {index.distinct_terms} terms | Queries: {len(queries)}")

    if args.table:
        print()
        print("| Ranking model | Precision@5 | Recall@5 | MRR@10 |")
        print("| --- | ---: | ---: | ---: |")
    for label, options in MODES:
        metrics = evaluate(index, queries, **options)
        if args.table:
            print(
                f"| {label} | {metrics['precision_at_5']:.3f} | "
                f"{metrics['recall_at_5']:.3f} | {metrics['mrr_at_10']:.3f} |"
            )
        else:
            print(
                f"{label:32s} P@5={metrics['precision_at_5']:.3f} "
                f"R@5={metrics['recall_at_5']:.3f} MRR@10={metrics['mrr_at_10']:.3f}"
            )

    if args.details:
        metrics = evaluate(index, queries)
        print()
        for row in metrics["queries"]:
            status = "ok" if row["rank"] == 1 else ("hit" if row["rank"] else "MISS")
            print(f"[{status:4s}] P@5={row['precision_at_5']:.1f} rank={row['rank']}  {row['query']}")
            for url in row["top"]:
                marker = "*" if url in row["hits"] else " "
                print(f"    {marker} {url}")

    if args.benchmark:
        stats = benchmark(index, queries, repeats=args.benchmark)
        print()
        print(
            f"Speed over {stats['runs']} searches: median {stats['median_ms']:.2f} ms, "
            f"p95 {stats['p95_ms']:.2f} ms, max {stats['max_ms']:.2f} ms (mean {stats['mean_ms']:.2f} ms)"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
