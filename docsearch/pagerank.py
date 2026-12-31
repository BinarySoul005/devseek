"""PageRank over the crawled link graph.

Scores sum to 1.0. Dangling pages (no links to other crawled pages) pass
their score on to all pages, which keeps the sum stable. Links to pages
outside the crawled set are ignored.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping


def compute_pagerank(
    urls: list[str],
    edges: Mapping[str, Iterable[str]],
    damping: float = 0.85,
    iterations: int = 40,
    tol: float = 1e-9,
) -> dict[str, float]:
    """Return ``{url: pagerank}`` for the pages in ``urls``.

    ``edges`` maps a source URL to the URLs it links to. Unknown links,
    duplicate links and self links are ignored.
    """
    n = len(urls)
    if n == 0:
        return {}
    index = {url: i for i, url in enumerate(urls)}
    out: list[list[int]] = [[] for _ in range(n)]
    for src, targets in edges.items():
        i = index.get(src)
        if i is None:
            continue
        seen: set[int] = set()
        for dst in targets:
            j = index.get(dst)
            if j is not None and j != i and j not in seen:
                seen.add(j)
                out[i].append(j)

    rank = [1.0 / n] * n
    dangling = [i for i in range(n) if not out[i]]
    base = (1.0 - damping) / n
    for _ in range(iterations):
        dangling_share = damping * sum(rank[i] for i in dangling) / n
        new_rank = [base + dangling_share] * n
        for i in range(n):
            targets = out[i]
            if targets:
                share = damping * rank[i] / len(targets)
                for j in targets:
                    new_rank[j] += share
        diff = sum(abs(a - b) for a, b in zip(new_rank, rank))
        rank = new_rank
        if diff < tol:
            break
    return {url: rank[i] for i, url in enumerate(urls)}
