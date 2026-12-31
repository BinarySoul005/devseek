# DevSeek — programming documentation search

DevSeek is a small search engine for programming documentation. A polite crawler
reads real documentation sites, an indexer builds its own inverted index with word
positions in a single SQLite file, and a FastAPI service ranks pages with BM25, a title
boost, word proximity and PageRank, plus a short synonym list. A React search page
shows snippets, highlights, pagination, exact-phrase search, autocomplete, site
filters, “Did you mean” typo fixes and a **“Why this result?”** toggle that explains
every score. Recent searches are cached in memory and every search is logged without
personal data; a scheduled GitHub Actions workflow re-crawls and rebuilds the index
each week.

It runs on free services only: Vercel for the API (one FastAPI function) and the
static page, with Render as a documented alternative, and GitHub Actions for checks
and the weekly refresh. There is no database server: the finished index is a
read-only file shipped with the API.

| | |
| --- | --- |
| **Live demo** | Page: https://devseek-web.vercel.app · API: https://devseek-api.vercel.app/api/health |
| **Demo video** | [Play the demo](https://github.com/user-attachments/assets/7a06f118-9438-4012-90f2-7e47ff68de56) — 30 s, 1080p, no sound: home, autocomplete, results, “Why this result?”, dark theme and phone layout. The file is also in [docs/devseek-demo.mp4](docs/devseek-demo.mp4). |
| **Index** | 561 pages from 12 documentation sites, 34,149 terms, 254,166 postings, 24.7 MB, built 2026-12-24 |
| **Tests** | 101 tests pass in about 13 s (pytest), including 30 labelled relevance queries |
| **Relevance** | Precision@5 0.280, Recall@5 0.900, MRR@10 0.918 on 30 labelled queries (27 of 30 at rank 1) |
| **Speed** | Median 51 ms, p95 101 ms per search on the shipped index (300 timed searches); cached repeats 0.01 ms |

![DevSeek search results for “list comprehension” with the Why this result panel open](docs/screenshot-results.png)

*Results for `list comprehension` in the light theme, with the score breakdown open (BM25, title boost, word proximity, PageRank). The header button switches to the dark theme, shown in [dark theme](docs/screenshot-dark.png). More: [start page](docs/screenshot-home.png) · [autocomplete](docs/screenshot-autocomplete.png) · [phone layout](docs/screenshot-phone.png).*

**Demo video** — 30 s, 1080p, no sound: home, autocomplete, results, “Why this result?”, dark theme and phone layout. Press play to watch it here.

https://github.com/user-attachments/assets/7a06f118-9438-4012-90f2-7e47ff68de56

## Contents

- [The problem](#the-problem)
- [Stack](#stack)
- [Quickstart](#quickstart)
- [Rebuild the index](#rebuild-the-index)
- [Ranking](#ranking)
- [Relevance evaluation](#relevance-evaluation)
- [Speed](#speed)
- [Real engine features](#real-engine-features)
- [Scaling the index](#scaling-the-index)
- [API reference](#api-reference)
- [Safety and crawling manners](#safety-and-crawling-manners)
- [Search page](#search-page)
- [Tests and CI](#tests-and-ci)
- [Deploy on Render (free)](#deploy-on-render-free)
- [Repository layout](#repository-layout)
- [Plan coverage](#plan-coverage)
- [Scope: what is left out](#scope-what-is-left-out)
- [Lessons](#lessons)
- [Next steps](#next-steps)

## The problem

Search over a few documentation sites usually means a paid search service or a search
library. This project asks a narrower question: can a small crawler, an inverted index
written by hand and two ranking signals give useful, explainable results on a free
plan? It also has to show *why* a page ranked, because “trust me, BM25” is not a
portfolio argument. The result is one SQLite file, one small API and one static page,
all free to host.

## How it works

```mermaid
flowchart LR
    subgraph Local["Your computer or weekly GitHub Actions job"]
        S["data/seeds.json"] --> C["Crawler<br/>robots.txt, per-host delay,<br/>resume, content dedupe"]
        C --> J["pages.jsonl<br/>one page per line"]
        J --> I["Indexer<br/>clean text, tokenize,<br/>Porter stem, positions,<br/>PageRank, sites, vocabulary"]
        I --> DB["data/index.sqlite<br/>inverted index, page meta, vocab"]
    end
    subgraph Live["Render free plan"]
        DB -. "deployed with the code" .-> API["FastAPI<br/>read-only index<br/>BM25 + title + proximity + PageRank<br/>synonyms, typo fix, autocomplete,<br/>site filter, cache, query log"]
        WEB["React + Vite page<br/>snippets, highlights, pagination,<br/>phrases, suggestions, site filters,<br/>Why this result"] -- "GET /api/search, /api/suggest, /api/sites" --> API
    end
    U["You"] --> WEB
    C -- "HTTPS, identifies itself" --> D["Documentation sites"]
    R["refresh.yml<br/>weekly schedule"] -.-> C
```

1. **Crawler** — reads `robots.txt`, fetches allowed pages at a polite rate per host,
   keeps only pages in each seed's path scope, removes duplicate content by hash and
   saves queue state to SQLite so a stopped crawl resumes where it left off.
2. **Indexer** — cleans the text, splits it into words (code terms such as `__init__`
   and `c++` stay whole), applies the Porter stemmer and records every position where a
   stem appears. It also computes PageRank over the link graph between crawled pages
   and stores each page's documentation site and a `vocab` table of raw words with
   page counts (for typo correction and autocomplete). The result is one SQLite file.
3. **API** — opens the index read-only. A query is tokenized the same way, expanded
   with the synonym list, scored and returned with plain-text snippet parts and an
   explanation of the score. Unknown query words are checked against the index
   vocabulary for a one-letter typo fix; a 256-entry LRU cache answers repeated
   searches in memory; each search appends one line (query, result count, time, cache
   flag, site filter) to the query log.
4. **Search page** — renders results as text nodes with `<mark>` highlights, so page
   content can never inject HTML. It adds autocomplete suggestions (Arrow keys and
   Enter), site filter tabs, a light and dark theme toggle, a “Did you mean” link, and
   handles loading, empty, error and the case where the free server is waking up.
5. **Weekly refresh** — `.github/workflows/refresh.yml` runs every Monday: a polite
   crawl with the same settings, a rebuild of `data/index.sqlite`, and a commit. Render
   deploys the new commit automatically.

The live site never crawls and never writes to the index. That is what makes free
hosting work: Render's free web service sleeps after 15 minutes without traffic, takes
about a minute to wake and discards local file changes. A read-only index survives all
three. The page shows a **“Waking up the search server…”** message when a request takes
longer than 2.5 seconds. The cache lives in memory and the query log is a local file
that the free host discards on restart, so neither fights the read-only index.

## Stack

| Need | Choice |
| --- | --- |
| Crawler | Python 3.12, httpx, BeautifulSoup |
| Index storage | SQLite file, built by our own code |
| Search API | FastAPI + Uvicorn |
| Search page | React 18 + Vite 6 (static build) |
| Automation | GitHub Actions (`pytest`, Vite build, weekly index refresh) |
| Hosting | Render free web service + Render static site (`render.yaml`) |
| Tests | pytest (unit, API, crawler and relevance checks) |

## Quickstart

Requirements: Python 3.12+, Node 20+ (only for the search page).

```bash
python -m venv .venv
source .venv/bin/activate            # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt   # runtime + pytest

# The finished index is included, so the API starts right away.
uvicorn docsearch.api:app --host 0.0.0.0 --port 8000
```

Open <http://127.0.0.1:8000/api/health> and <http://127.0.0.1:8000/api/search?q=list+comprehension>.
For interactive API docs, open <http://127.0.0.1:8000/api/docs>.

To work on the search page with hot reload:

```bash
cd web
npm install
npm run dev            # http://127.0.0.1:5173, /api is proxied to port 8000
```

Or build the page and let FastAPI serve it from one port (what a single Render web
service does):

```bash
cd web && npm run build && cd ..
uvicorn docsearch.api:app --port 8000   # http://127.0.0.1:8000/
```

## Rebuild the index

The corpus in `data/seeds.json` covers 14 documentation areas. Each seed has a path
scope and a page cap so the crawl stays small and balanced.

```bash
# 1. Crawl (about 6–8 minutes for ~560 pages at 0.3 s between requests per host)
python -m docsearch.crawler \
  --seeds data/seeds.json \
  --out data/corpus/pages.jsonl \
  --state data/crawl_state.sqlite \
  --max-pages 700 --delay 0.3

# 2. Resume after a stop (same command without --reset continues from the queue)
python -m docsearch.crawler --seeds data/seeds.json \
  --out data/corpus/pages.jsonl --state data/crawl_state.sqlite --max-pages 700

# 2b. Retry URLs that failed (for example after a host rate-limited the crawl)
python -m docsearch.crawler --seeds data/seeds.json \
  --out data/corpus/pages.jsonl --state data/crawl_state.sqlite \
  --max-pages 700 --delay 1.5 --retry-failed

# 3. Build the index from the corpus
python -m docsearch.indexer --corpus data/corpus/pages.jsonl --out data/index.sqlite
```

Seed file format:

```json
{"url": "https://docs.python.org/3/tutorial/", "scope": "/3/tutorial/", "max_pages": 30}
```

To crawl a different site, add a seed, delete `data/crawl_state.sqlite` (or pass
`--reset`) and run the two commands again. Change the contact URL in
`DEFAULT_USER_AGENT` in `docsearch/crawler.py` before a public crawl.

The index is written to a temporary file and moved into place in one step, so the
running API never sees a half-built index. Besides postings, pages and PageRank, the
file stores each page's documentation site and a `vocab` table of raw words with page
counts (used for typo correction and autocomplete). Bump `SCHEMA_VERSION` (now 2) in
`docsearch/indexer.py` if the table layout changes; the API refuses to open an index
with a different version.

Notes from building the shipped index:

- Django's documentation answered `429 Too Many Requests` at 0.3 s between requests.
  The crawler waited as `Retry-After` asked and retried once; the remaining pages were
  fetched in a resume run at 1.5 s, and one page skipped by its seed cap (`topics/db/models`)
  was added with a one-page seed.
- `pages.jsonl` and the crawler state are local build files and are not committed;
  `data/index.sqlite` is committed because the API deploys with it.
- The shipped index was rebuilt after the tokenizer change that keeps code terms such
  as `__init__`, `__all__` and `__array_ufunc__` whole. A search for `__init__` now finds
  the 102 pages that contain that exact term (it used to match any “init” word).

## Ranking

```
total = bm25 + title_boost + proximity_boost + pagerank_boost

bm25            = Σ over matched query words of  idf(t) · tf·(k1+1) / (tf + k1·(1 − b + b·dl/avgdl))
title_boost     = 0.4 · Σ idf(t) for matched words that also appear in the page title
proximity_boost = 0.1 · Σ over pairs of matched words of  average idf / (1 + closest distance)
pagerank_boost  = 0.1 · (pagerank / max_pagerank) · Σ idf(t) for matched words
```

| Part | Meaning |
| --- | --- |
| BM25 (`k1 = 1.2`, `b = 0.75`) | Rare words count more (`idf = ln(1 + (N − df + 0.5)/(df + 0.5))`). Word frequency saturates, and long pages are normalised by length. |
| Title boost (weight 0.4) | Words in the page `<h1>` count extra. Title words are also indexed with the body, so a query can always find them. |
| Word proximity (weight 0.1) | Each pair of matched query words adds `average idf / (1 + distance)`, where distance is the smallest gap between one occurrence of each word. Adjacent words (distance 1) count most. Needs word positions, so multi-word queries decode them from the index. |
| PageRank boost (weight 0.1) | Pages linked from many crawled pages get a small lift. Scores are normalised so the top page gets 1.0; the boost is scaled by the `idf` of the matched words, so it cannot carry a page that barely matches. |
| PageRank | Computed over the link graph between crawled pages only (damping 0.85, dangling pages pass their score on, max 40 iterations). |
| Phrase search | Words in `"double quotes"` must appear at consecutive token positions after stemming. Phrases are required, not just boosted. |
| Synonyms | 21 hand-written groups in `docsearch/synonyms.py`, such as `func` ↔ `function` ↔ `method`, `async` ↔ `asynchronous`, `db` ↔ `database`, `docs` ↔ `documentation`, `delete` ↔ `remove`, `error` ↔ `exception`. A synonym enters the query at weight 0.25, so an exact match ranks above a page that only has the synonym. |

The boosts are deliberately small: they break ties between pages that already match in
the body, and they are not allowed to override BM25. The values come from sweeps on
the 30 evaluation queries (see below).

A query is tokenized with the same regex and Porter stemmer used at index time. Stop
words are dropped from free words but kept inside quoted phrases, so `"range of items"`
works. Every result carries an `explain` object with the four score parts, matched and
unmatched words, synonym matches, title hits, closest word distance, PageRank and
document length. The **“Why this result?”** toggle on the search page shows it as bars
and plain language.

## Relevance evaluation

`eval/queries.json` holds **30 labelled queries** across Python, FastAPI, Flask, React,
SQLite, pandas, NumPy, Pydantic, Django, pytest, Vite and MDN. Each query lists the
pages that answer it, chosen by reading the pages. Two queries use quoted phrases.

Metrics for the top 5 results:

- **Precision@5** — share of the top 5 results that are labelled relevant. Most queries
  have only one correct page, so 0.20 is the best possible score for them; the ceiling
  for this label set is **0.320**.
- **Recall@5** — share of the labelled pages that appear in the top 5.
- **MRR@10** — reciprocal rank of the first relevant page.

### Before and after: what each ranking signal adds

| Ranking model | Precision@5 | Recall@5 | MRR@10 |
| --- | ---: | ---: | ---: |
| BM25 only | 0.273 | 0.867 | 0.809 |
| BM25 + title boost (0.4) | 0.280 | 0.900 | 0.913 |
| BM25 + title boost (0.4) + PageRank (0.1) | 0.280 | 0.900 | 0.913 |
| + proximity (0.1) | 0.280 | 0.900 | 0.915 |
| All: + synonym list (0.25) | 0.280 | 0.900 | 0.918 |

What changes between the rows:

- **BM25 alone** puts a relevant page at rank 1 for 22 of 30 queries, and finds one in
  the top 5 for 28. It misses `react passing props component` and `"create index"
  sqlite` completely, ranks `django models making queries` at 3 and `pydantic
  validators` at 5.
- **Title boost** lifts MRR@10 from 0.809 to 0.913, Precision@5 from 0.273 to 0.280 and
  Recall@5 from 0.867 to 0.900. Five queries move to rank 1: `flask blueprints views`
  (2 → 1), `react state component memory` (2 → 1), `react passing props component`
  (outside the top 5 → 1, because its title matches the question), `django models making
  queries` (3 → 1) and `django user authentication` (2 → 1). `"create index" sqlite`
  enters the top 5 at rank 5. Title boost costs two places: `sqlite window functions`
  4 → 5 and `pydantic validators` 5 → outside, because every Pydantic title ends with
  the site brand (“… | Pydantic Validation”).
- **PageRank** (weight 0.1) leaves the mean scores and every top-5 rank on these 30
  queries unchanged: after the title boost, no two pages change places. It still adds a
  small, bounded lift to well-linked pages (the Flask page in the API sample gets
  +0.049), and it stays because the plan asks for it and it costs almost nothing. On a
  561-page corpus with one clear answer per query, links are too sparse to carry more.
- **Proximity** (weight 0.1) moves `sqlite window functions` from rank 5 to 4 and raises
  MRR@10 from 0.913 to 0.915. On that query the top page (sqlite.org's index page) goes
  from score 9.382 to 9.451: proximity adds 0.069 because its closest matched words sit
  1 token apart. The other 29 queries keep their top-5 ranks; scores of multi-word
  queries change. This row records the score change before and after, as the plan asks.
- **Synonym list** (weight 0.25) moves `sqlite window functions` from rank 4 to 3: the
  relevant window-functions page matches the synonym `method` for “functions”. MRR@10
  rises from 0.915 to 0.918. Synonyms also let `func` find pages about functions, `db`
  find pages about databases and `delete` find pages about removing rows.
- **Final model**: 27 of 30 queries have a relevant page at rank 1; 29 of 30 have one in
  the top 5. Remaining weak spots:
  - `pydantic validators` (no relevant page in the top 5): every Pydantic page title
    carries the site brand (“… | Pydantic Validation”), so the title boost lifts the
    “Why use Pydantic Validation?” page over the actual “Validators” page.
  - `"create index" sqlite` (rank 5) and `sqlite window functions` (rank 3): on
    sqlite.org the short home and sitemap pages name every feature, and length
    normalisation rewards them over the dedicated pages.

Caveat: the weights were picked with sweeps on this same 30-query set (title 0.0–1.2,
PageRank 0.0–0.5, proximity 0.0–0.4, synonym weight 0.0–0.5). Treat the table as a
development-set before/after on one fixed label set, not as a held-out benchmark. In the
earlier sweeps, larger weights scored worse: title 0.8 with PageRank 0.3 gave MRR@10
0.873, title 1.2 gave 0.890, and PageRank 0.5 with title 0.4 gave 0.868. For proximity,
0.05 changes no rank and 0.3 with no synonyms gives the same 0.918 as 0.1.

Reproduce:

```bash
python -m docsearch.evaluate --index data/index.sqlite --queries eval/queries.json --table
python -m docsearch.evaluate --index data/index.sqlite --queries eval/queries.json --details
```

`pytest` runs the same queries in `tests/test_relevance.py` and fails if mean
Precision@5, mean MRR@10, the count of queries finding a relevant page in the top 5, or
the before/after ordering drops below its floor.

## Speed

Measured with `python -m docsearch.evaluate --benchmark 10` on the shipped index
(561 pages, 24.7 MB). That is the full search call in the API process: parse, SQLite
lookups, scoring, sorting, snippet building and highlighting.

```
Speed over 300 searches: median 51.17 ms, p95 101.37 ms, max 121.61 ms (mean 54.53 ms)
```

All 30 evaluation queries stay well under 200 ms. Three choices keep it there:

- Postings are read as `(page_id, term_frequency)` pairs. Word positions are decoded
  only for words inside a quoted phrase and, for proximity ranking, for the terms of
  multi-word queries. Adding proximity raised the median from about 41 ms to about
  51 ms.
- Snippet windows use a two-pointer scan over match positions, so a word that appears
  thousands of times on a long page costs linear time, not quadratic. (This one fix cut
  the slowest query from about 600 ms to under 100 ms.)
- Recent answers are cached in memory: a repeated search returned in 0.01 ms (`took_ms`
  in the API response) where the first call took 74 ms; `cached: true` marks the replay
  and the page shows `· cached`. The cache holds 256 entries per process.

The new features cost little: autocomplete answered three prefixes in 13.6 ms total
(about 4.5 ms each); a search with a misspelled word took 0.7 ms once the typo
dictionary was built. The first search with an unknown word builds that dictionary from
31,583 index words once (about 0.6 s), then the server answers in under a millisecond.

The first request after a sleep is different: Render takes about a minute to wake a
free service, which is why the page shows the waking message instead of an error.

## Real engine features

Phase 10 of the plan adds eight features after the core search works. All eight are
built and free to run.

| Feature | How it works | Try it |
| --- | --- | --- |
| Typo correction | `docsearch/typos.py` builds a SymSpell-style delete-signature dictionary from the index's own `vocab` table. An unknown query word is matched to vocabulary words one edit away (missing, extra, swapped or wrong letter), ranked by distance then page frequency. `search()` returns `did_you_mean` and `corrections`; the page shows a “Did you mean …?” link. | `/api/search?q=python+list+comprehnsion` → `did_you_mean: "python list comprehension"` |
| Autocomplete | `docsearch/suggest.py` completes the last typed word from the index vocabulary (most common words first, code terms such as `__init__` included) and suggests page titles with a matching word. `/api/suggest?q=…` serves it; the page shows a list below the box with Arrow Up/Down, Enter, Escape and mouse/tap. | `/api/suggest?q=sqlite+ind` → `sqlite index`, `sqlite indices`, … |
| Synonyms | `docsearch/synonyms.py` holds 21 hand-written groups, e.g. `func`/`function`/`method`, `async`/`asynchronous`, `dict`/`dictionary`, `env`/`environment`, `repo`/`repository`, `db`/`database`, `docs`/`documentation`, `auth`/`authentication`, `delete`/`remove`, `error`/`exception`. Synonym stems enter the query at weight 0.25, so both words find the same pages and an exact match still ranks higher. | search `func` → 487 pages, matched through the synonym `function` |
| Proximity ranking | `proximity_score()` in `docsearch/ranking.py` uses word positions to reward pages where matched query words sit close together: each pair adds `average idf / (1 + closest distance)`, times weight 0.1. The “Why this result?” panel shows it as a fourth bar with the closest distance. | score change and before/after table above: `sqlite window functions` rank 5 → 4, MRR@10 0.913 → 0.915 |
| Filters by documentation site | `/api/sites` lists the 12 sites with page counts. `GET /api/search?site=react.dev` restricts results; the page shows one-click site tabs above the results and keeps the choice in the URL (`?q=state&site=react.dev`). The index stores a `site` column per page. | search `state`, then click `react.dev` → 38 results, all on react.dev |
| Fresh index | `.github/workflows/refresh.yml` runs every Monday (and on demand): polite re-crawl, rebuild `data/index.sqlite`, commit it; Render deploys the new commit automatically. GitHub disables scheduled workflows in a public repository after 60 days without activity; run the workflow by hand if that happens. | Actions tab → “Refresh index” → “Run workflow” |
| Caching | `ResultCache` in `docsearch/api.py` is a 256-entry in-memory LRU keyed by query, page, page size and site. A hit returns in 0.01 ms with `cached: true`; `/api/health` reports entries, hits and misses. | request the same search twice |
| Search logging | `docsearch/querylog.py` appends one JSON line per search: time (UTC), query, result count, time taken, cache flag and site filter. It writes no IP address, user agent or other client detail. `python -m docsearch.querylog --zero` lists queries that found nothing. Path: `QUERY_LOG_PATH` (default `data/query_log.jsonl`, `off` disables). The log is ignored by git and disappears on Render restart; point it at a mounted disk or an external log sink to keep it. | `python -m docsearch.querylog --zero` |

All eight features are covered by `tests/test_engine_features.py`, `tests/test_ranking.py`
and `tests/test_api.py`.

## Scaling the index

The shipped file is one SQLite database with 561 pages and 24.7 MB. One file and one
process are enough for that size, and a free 512 MB service holds the metadata and the
postings for one query easily. If the crawl grew to millions of pages, the index would
not fit on one free instance, and the work would split like this:

- **Shards by site.** Each documentation site is independent, so the crawler can write
  one corpus and one index file per site (or per group of sites). Queries run against
  every shard in parallel, and the results merge by score. BM25 needs global statistics
  for fair scores, so each shard stores its own document count and average length, and
  a small coordinator turns them into global `idf` values (two-phase scoring: first
  collect candidates with local stats, then rescore the top 100 pages with global
  stats).
- **Shards by term when one site is too big.** Hash the stem to one of N shards
  (`hash(stem) % N`). A query reads one shard per query word; multi-word queries fan
  out the same way. Each shard is itself a SQLite file with the same `terms`, `postings`
  and `pages` tables, so the ranking code changes very little.
- **Split reads from writes.** Crawling and indexing stay offline (or in the weekly
  Actions job). The live service only reads finished shard files, which keeps the free,
  read-only hosting model.
- **Keep file sizes in check.** Postings already store term frequency separately from
  positions; on a much larger corpus, positions can be compressed (delta encoding and
  varints) or kept in a separate table loaded only for phrase and proximity queries.
- **Bottlenecks to watch.** The slowest part of a large index is decoding positions for
  common words and moving the shard files to the server. Caching frequent queries and
  limiting the fan-out to the shards that contain at least one query term keep the mean
  latency low.

At the current size none of this is needed: one file, one process, one free service.

## API reference

Base URL: `VITE_API_URL` for the page, or the same origin. All responses are JSON.

### `GET /api/health`

Never rate limited. Used by the page to show the index status and to wait for a waking
server.

```json
{
  "status": "ok",
  "version": "1.0.0",
  "pages": 561,
  "terms": 34149,
  "built_at": "2026-12-24T23:55:40Z",
  "schema_version": 2,
  "rate_limit_per_minute": 60,
  "cache": {"entries": 0, "hits": 0, "misses": 0}
}
```

### `GET /api/search`

| Parameter | Type | Default | Rules |
| --- | --- | --- | --- |
| `q` | string | required | 1–256 characters, at most 16 words; `"quoted phrases"` allowed |
| `page` | integer | `1` | 1–1000 |
| `page_size` | integer | `10` | 1–20 |
| `site` | string | none | Only pages from this documentation site, e.g. `react.dev`; max 100 characters |

Real response (cut to the first result) for
`GET /api/search?q=%22application+factory%22+flask&page_size=2`:

```json
{
  "query": "\"application factory\" flask",
  "site": null,
  "terms": ["flask", "applic", "factori"],
  "phrases": ["applic factori"],
  "page": 1,
  "page_size": 2,
  "total": 12,
  "total_pages": 6,
  "took_ms": 13.82,
  "cached": false,
  "did_you_mean": null,
  "corrections": {},
  "notice": null,
  "results": [
    {
      "url": "https://flask.palletsprojects.com/en/stable/patterns/appfactories",
      "title": "Application Factories ¶",
      "title_parts": [
        {"text": "Application", "highlight": true},
        {"text": " ", "highlight": false},
        {"text": "Factories", "highlight": true},
        {"text": " ¶", "highlight": false}
      ],
      "snippet": [
        {"text": "…", "highlight": false},
        {"text": "Flask", "highlight": true},
        {"text": " Extension Development . Using ", "highlight": false},
        {"text": "Applications", "highlight": true},
        {"text": " ¶ To run such an ", "highlight": false},
        {"text": "application", "highlight": true},
        {"text": ", you can use the ", "highlight": false},
        {"text": "flask", "highlight": true},
        {"text": " command: $ ", "highlight": false},
        {"text": "flask", "highlight": true},
        {"text": " --app hello run ", "highlight": false},
        {"text": "Flask", "highlight": true},
        {"text": " will automatically detect the ", "highlight": false},
        {"text": "factory", "highlight": true},
        {"text": " if it is named create_app", "highlight": false},
        {"text": "…", "highlight": false}
      ],
      "score": 12.4589,
      "explain": {
        "bm25": 11.0571,
        "title_boost": 1.1731,
        "proximity_boost": 0.1797,
        "pagerank_boost": 0.049,
        "total": 12.4589,
        "matched_terms": ["flask", "applic", "factori"],
        "matched_synonyms": [],
        "unmatched_terms": [],
        "title_hits": ["applic", "factori"],
        "idf_sum": 5.23,
        "pagerank": 0.001096,
        "pagerank_normalized": 0.0936,
        "incoming_links": 7,
        "doc_length": 324,
        "title_weight": 0.4,
        "pagerank_weight": 0.1,
        "proximity_weight": 0.1,
        "closest_gap": 1
      }
    }
  ],
  "index": {"pages": 561, "built_at": "2026-12-24T23:55:40Z", "version": "1.0.0"}
}
```

- `title_parts` and `snippet` are lists of `{text, highlight}` objects. They contain
  plain text only. The page renders them as text nodes and wraps highlighted parts in
  `<mark>`; it never uses `dangerouslySetInnerHTML`.
- `notice` explains empty results: no searchable words, words not in the index, a phrase
  that matched nothing, a page number past the end, or a site filter that matched no
  page.
- Terms in `terms`, `matched_terms` and `title_hits` are stems (`applic`, `factori` for
  “application”, “factories”).
- `site` is the active site filter (or `null`); `cached` is `true` when the answer came
  from the in-memory cache; `did_you_mean` is the query with one-letter typos fixed (or
  `null`); `corrections` maps each fixed word to its replacement.
- `explain.proximity_boost` is the word-proximity part of the score and
  `explain.closest_gap` is the smallest distance between two matched query words (or
  `null` when fewer than two terms matched). `explain.matched_synonyms` lists stems that
  matched only through the synonym list.

| Status | When |
| --- | --- |
| `200` | Results (possibly zero, with `notice`) |
| `400` | More than 16 words: `{"detail": "Query has too many words (20). The limit is 16 words."}` |
| `422` | Missing or empty `q`, `q` longer than 256 characters, bad `page` or `page_size`, or a `site` longer than 100 characters |
| `429` | Rate limit hit; includes `Retry-After` in seconds |
| `404` | Unknown `/api/...` path |

`/api/suggest` has its own rate limit of five times the search limit (300 requests per
minute by default) and returns the same `429` shape.

### `GET /api/suggest`

Autocomplete for the search box. `q` is 1–64 characters; the last word is treated as a
prefix and completed from the index vocabulary (most common words first, code terms
such as `__init__` included), then matching page titles are added. Returns up to eight
suggestions as full queries the user can run.

| Parameter | Type | Default | Rules |
| --- | --- | --- | --- |
| `q` | string | required | 1–64 characters |

Real response for `GET /api/suggest?q=sqlite+ind`:

```json
{
  "query": "sqlite ind",
  "suggestions": [
    {"text": "sqlite index", "kind": "term"},
    {"text": "sqlite individual", "kind": "term"},
    {"text": "sqlite indicates", "kind": "term"},
    {"text": "sqlite indicate", "kind": "term"},
    {"text": "sqlite indicating", "kind": "term"},
    {"text": "sqlite indices", "kind": "term"},
    {"text": "Index", "kind": "title"},
    {"text": "Indexed collections", "kind": "title"}
  ]
}
```

`kind` is `term` for a completed word (the typed words plus the completion) or `title`
for a page title.

### `GET /api/sites`

Documentation sites in the index, largest first. Used for the filter tabs.

```json
{
  "sites": [
    {"site": "docs.python.org", "pages": 112},
    {"site": "docs.djangoproject.com", "pages": 60},
    {"site": "flask.palletsprojects.com", "pages": 55}
  ],
  "pages": 561
}
```

(The example shows the first three of 12 sites; `pages` is the total page count.)

Interactive docs: `/api/docs` (OpenAPI at `/api/openapi.json`).

## Safety and crawling manners

**Crawling**

- Every request sends `DocsSearchBot/1.0 (+…; polite documentation crawler; obeys robots.txt)`.
- `robots.txt` is downloaded once per host, cached, and parsed with `*`, `$`, Allow and
  Disallow rules. The longest matching rule wins; a rule group for `DocsSearchBot` wins
  over `*`. `Crawl-delay` is honoured when it is larger than our own delay.
- One request at a time, with a minimum delay per host (0.3 s for the shipped crawl).
- If a host answers `429 Too Many Requests`, the crawler waits for `Retry-After` (or
  10 s when the header is missing), records the request and tries that URL once more.
  URLs that still fail stay in the state file and can be retried with `--retry-failed`.
- If `robots.txt` cannot be fetched (5xx or network error), pages on that host are
  skipped, not guessed. A 401 or 403 on `robots.txt` means "disallow everything".
- Only pages inside a seed's host and path scope are queued. Assets (images, CSS, JS,
  PDFs, archives, code files) are never queued. Links to the same host that use plain
  `http://` are upgraded to `https://` when the seed is `https://`.
- Duplicate pages are dropped by SHA-256 of the cleaned title and text, even when the
  URLs differ.
- Site menus, sidebars, tables of contents, scripts, forms and footers are removed from
  the indexed text, so boilerplate does not drown real content. Their links are still
  used to discover pages.
- Sites are public documentation with open terms. Only HTML pages are read; nothing is
  posted. The index stores cleaned text for snippets, not full copies for
  redistribution. Check a site's terms before adding its seed.

**API and page**

- Query length: 1–256 characters and at most 16 words (checked on the server).
  Autocomplete accepts 1–64 characters; the site filter accepts at most 100.
- Rate limit: 60 searches per minute per client address (`RATE_LIMIT_PER_MINUTE`,
  sliding window, returns 429 with `Retry-After`). Autocomplete has its own budget of
  five times that limit. Health checks and `/api/sites` are not limited.
- Snippets and titles are plain-text parts, never HTML. User input is rendered by React
  as text. Queries are echoed in JSON, not in HTML.
- CORS allows GET from the origins in `CORS_ORIGINS` (default `*` because the API is
  read-only and public; set it to your static site URL in production).
- Security headers: `X-Content-Type-Options: nosniff`, `Referrer-Policy`,
  `Cache-Control: no-store` on API responses.
- The index is opened with SQLite `mode=ro` (read-only). The API has no write endpoint.
- Page text from the crawler is cut at 150,000 characters.
- Query log: one JSON line per search with the query, result count, time taken, cache
  flag and site filter (`QUERY_LOG_PATH`, default `data/query_log.jsonl`; set it to
  `off` to disable). It writes no IP address, user agent or other client detail. The
  file is ignored by git and is lost when a free Render instance restarts.
- Rate-limit counters, cached answers and cache counters live in memory and reset on
  restart. A cache entry holds only the search result, never client data, so one
  client's cached answer is safe to serve to another.

## Search page

- Search box with `/` shortcut, Escape to clear or blur, a clear button, and example
  queries. Queries live in the URL (`?q=…&page=2&site=react.dev`), so results can be
  shared and the back/forward buttons work.
- **Autocomplete**: after two typed characters the box shows up to eight suggestions –
  word completions from the index vocabulary first, then matching page titles, each
  labelled `Word` or `Page`. Arrow Up/Down move, Enter accepts, Escape closes, and a
  click or tap runs the suggestion. Requests are debounced (140 ms) and cancelled when
  typing continues.
- **“Did you mean …?”**: when a query word is one letter away from a word in the index,
  a link above the results (or a button in the empty state) runs the corrected query.
- **Site filters**: a row of site tabs built from `/api/sites` shows each documentation
  site with its page count; one click narrows the results, the active tab is pressed,
  has an accent underline, and the choice stays in the URL.
- Results: a plain list split by thin rules, each with a highlighted title, readable
  URL, highlighted snippet built from a 240-character window around the best mix of
  query words, and the total score. A cached answer shows `· cached` next to the time.
- **“Why this result?”** opens a panel with four bars (BM25, title boost, word
  proximity with the closest distance, PageRank boost), the formula, the matched and
  missing words, words matched through synonyms, title matches, normalized PageRank
  and page length.
- Pagination with previous/next and numbered pages; the result count and server time
  are shown above the list.
- Clear states: first-load hero, loading skeleton, “waking up” card, error card with a
  retry button, and an empty state with tips, a “Did you mean” button and a “Show all
  sites” button when a site filter is active. The header badge shows whether the server
  is awake, waking or offline and how many pages are indexed.
- **Light and dark theme**: the header toggle (moon or sun icon) switches the theme.
  The first visit follows the system setting, the choice is saved in `localStorage`,
  and an inline script sets the theme before the first paint, so there is no flash.
  Colors are CSS variables in one stylesheet; the focus ring, health colors and
  highlight colors change with the theme.
- Accessibility: landmarks, a skip link, a labelled search form, `aria-live` status
  messages, combobox/listbox roles with `aria-activedescendant` on the suggestions,
  `aria-pressed` on the site tabs and the theme toggle, `aria-expanded` on the why
  toggle, `aria-current` on the current page, visible focus rings, and reduced-motion
  support.
- Works on phones: single column, full-width search button, wrapped pagination and
  wrapping site tabs.

## Tests and CI

```bash
python -m pytest -q
```

101 tests pass in about 13 seconds on the shipped index and fixture corpus.

| File | Tests | Covers |
| --- | ---: | --- |
| `tests/test_text.py` | 9 | Cleaning, tokenizer (code terms such as `__init__` and `c++`), stop words, Porter stemmer cases |
| `tests/test_robots.py` | 10 | robots.txt rules (wildcards, `$`, Allow/Disallow precedence, token groups, crawl-delay), URL normalization, scope, asset filter |
| `tests/test_pagerank.py` | 6 | Chain and cycle scores, dangling pages, ignored links |
| `tests/test_crawler.py` | 16 | Fake fetcher and clock: robots, rate limit, crawl-delay, 429 back-off and retry, `--retry-failed`, scope, content dedupe, resume, seed cap, menu removal, self-identifying User-Agent, http→https upgrade |
| `tests/test_indexer.py` | 10 | Corpus loading, positions, title terms, stored PageRank, site and vocabulary, read-only open, schema checks, atomic rebuild |
| `tests/test_ranking.py` | 21 | BM25 order, explain sums, title boost, PageRank boost, proximity score and unit, synonyms, typo fix, phrase adjacency, stop words in phrases, pagination, snippet windows, highlighting, plain-text parts |
| `tests/test_api.py` | 13 | Response shape, validation (422/400), rate limit (429), CORS, 404, XSS-safe snippet parts |
| `tests/test_engine_features.py` | 9 | Typo dictionary and edit distance, autocomplete, `/api/suggest` and `/api/sites`, typo and site filter through the API, cache hits and disabling, query log, zero-result report |
| `tests/test_relevance.py` | 7 | 30 labelled queries on the shipped index: mean P@5, MRR@10, top-5 hit floor, ranking stages do not regress, typo/synonym/site features on the real index |

`.github/workflows/ci.yml` runs the tests and prints the relevance table on every push,
then builds the search page with `npm ci && npm run build`. `.github/workflows/refresh.yml`
crawls, rebuilds and commits the index every Monday (or on demand), which starts a
Render deploy.

## Deploy on Vercel (free)

Vercel hosts the page as a static Vite site and the API as one FastAPI function.
Use two projects from the same repository, because the page and the API have
different root directories.

Live: page https://devseek-web.vercel.app, API https://devseek-api.vercel.app.

| Project | Root Directory | Framework | Environment variables |
| --- | --- | --- | --- |
| `devseek-api` | repository root | FastAPI (auto-detected from `app.py` and `requirements.txt`) | `QUERY_LOG_PATH=off`; `CORS_ORIGINS=https://devseek-web.vercel.app` |
| `devseek-web` | `web` in the Vercel dashboard | Vite (auto-detected) | `VITE_API_URL=https://devseek-api.vercel.app` (no trailing slash) |

Steps (dashboard, with the repository linked in Vercel):

1. Push the repository to GitHub and merge it into the branch you deploy (usually `main`).
2. In Vercel: **Add New → Project**, pick the repository, leave Root Directory empty,
   and deploy. `app.py` is the entrypoint; `vercel.json` adds `data/index.sqlite` to
   the function and removes tests, docs and the page from the bundle. Open
   `https://<api-project>.vercel.app/api/health` and check for `"status": "ok"`.
3. In Vercel: **Add New → Project**, pick the same repository, set Root Directory to
   `web`, and set `VITE_API_URL` to the API URL from step 2 in Production and Preview.
   Deploy, then open the page URL and run a search.
4. Put the page URL in the **Live demo** link at the top of this README.

Steps (Vercel CLI, no Git connection needed):

```bash
npm i -g vercel
vercel login
# API: run in the repository root
vercel link --yes --project devseek-api
vercel deploy --prod --yes
# Page: run in the web folder, with the project Root Directory left empty
cd web
vercel link --yes --project devseek-web
vercel deploy --prod --yes
```

Set the env vars in the Vercel dashboard (or when you create the project with the
API). The live projects were deployed this way from a terminal with `VERCEL_TOKEN`.

Notes:

- Vercel Functions have a read-only filesystem and no shared disk. The index is
  opened read-only, so this is fine. Keep `QUERY_LOG_PATH=off`; a log written to
  the function disk is lost when the instance stops. The result cache and rate-limit
  counters are per instance, so the rate limit is approximate across instances.
- `VITE_API_URL` is built into the page. Change it only by editing the variable and
  redeploying the web project.
- Preview deployments use different host names. Set `CORS_ORIGINS` to `*` while you
  test them, or add each preview URL. Use the exact production origin, with no
  trailing slash, for the final setup.
- The first request to a new function instance opens the 24.7 MB index and can take
  a few seconds. Later requests on the same instance are fast.
- The live projects are not linked to GitHub yet, because the Vercel account has no
  GitHub login connection. Pushes do not start a Vercel deploy. Run
  `vercel deploy --prod --yes` again in the repository root (API) or in `web`
  (page) after a change, or add the GitHub connection and link the projects to get
  deploys on push. The web project does not need a new build unless the page code,
  logo or `VITE_API_URL` changes.
- Vercel's Hobby plan is for personal, non-commercial projects. A portfolio fits.

## Deploy on Render (free)

`render.yaml` is a Blueprint with two free services:

| Service | Type | What it does |
| --- | --- | --- |
| `devseek-api` | Web service (Python) | `pip install -r requirements.txt`, then `uvicorn docsearch.api:app --host 0.0.0.0 --port $PORT`. Serves `/api/*` and health check `/api/health`. |
| `devseek-web` | Static site | `cd web && npm ci && npm run build`, publishes `web/dist`, sets `VITE_API_URL` to the API URL. |

Steps:

1. Push this repository to GitHub.
2. In Render: **New → Blueprint**, pick the repository. Render reads `render.yaml`.
3. If the names `devseek-api` / `devseek-web` are taken, change them and update
   `CORS_ORIGINS` (API) and `VITE_API_URL` (static site) to match.
4. Wait for both deploys. Open the static site URL, then put it in the **Live demo**
   link at the top of this README.

Notes:

- The API serves the committed `data/index.sqlite` (561 pages, 24.7 MB). No build step
  and no database are needed. Pushing a new index means rebuilding it locally (or
  letting the weekly refresh workflow do it) and committing it; Render deploys the new
  commit.
- The free API sleeps after 15 minutes without traffic. The first search shows the
  waking card and runs when the server answers. The header badge keeps checking
  `/api/health` while it waits.
- Prefer one service? Delete the static site from `render.yaml`, set `CORS_ORIGINS` to
  the API's own URL, and set `VITE_API_URL` to the API URL. After `npm run build`,
  FastAPI serves `web/dist` at `/` by itself. The Render build command becomes
  `pip install -r requirements.txt && cd web && npm ci && npm run build`.
- The query log is written to `data/query_log.jsonl` inside the free instance and is
  lost on restart; it is not committed. Cached answers and rate-limit counters live in
  memory. Set `QUERY_LOG_PATH` to `off` to disable logging.
- Memory: the API holds the candidate page metadata, the vocabulary dictionary (about
  31,600 words), the typo dictionary built on first use and the 256-entry result cache,
  so the free 512 MB instance is more than enough.
- Other free hosts (Fly.io, Koyeb, GitHub Pages + any API host) work the same way: host
  `web/dist` as a static site, set `VITE_API_URL`, and set `CORS_ORIGINS` on the API.

## Repository layout

```
docsearch/
  text.py        cleaning, tokenizer, Porter stemmer, stop words
  urls.py        URL normalization, site name, scope checks, asset filter
  robots.py      robots.txt parser (Allow/Disallow, *, $, Crawl-delay)
  crawler.py     queue, robots, rate limit, resume, extraction, dedupe
  pagerank.py    PageRank over crawled links
  indexer.py     SQLite index builder (postings, positions, vocab, sites), read-only reader
  typos.py       SymSpell-style typo correction from the index vocabulary
  synonyms.py    hand-written synonym groups
  suggest.py     autocomplete from vocabulary words and page titles
  ranking.py     query parser, BM25 + boosts, phrases, synonyms, proximity, snippets, explain
  api.py         FastAPI app, result cache, rate limiter, suggest/sites/search, static mount
  querylog.py    query log without personal data, zero-result report
  evaluate.py    Precision@5 / Recall@5 / MRR@10, ranking stages, benchmark
data/
  seeds.json     seed URLs with path scope and page cap
  index.sqlite   finished read-only index shipped with the API (schema 2)
  query_log.jsonl  runtime query log (local, ignored by git)
  corpus/        crawled pages (pages.jsonl, rebuilt locally, not committed)
eval/
  queries.json   30 labelled queries with relevant URLs
tests/           pytest suite and a small fixture corpus
web/             React + Vite search page
.github/workflows/ci.yml       tests and web build
.github/workflows/refresh.yml  weekly crawl, rebuild and commit of the index
render.yaml
requirements.txt, requirements-dev.txt
```

## Plan coverage

Against the 46-item build checklist in the updated plan (phases 1–10):

| Phase | Items | Status |
| --- | ---: | --- |
| 1. Setup | 4 | Tools, folders and the seed/config file are done. A public GitHub repository and first push need your GitHub account. |
| 2. Crawler | 6 | Fetch, queue, robots.txt, rate limit, dedupe, error handling and resume are done and tested. The shipped crawl holds 561 pages; the checklist says “up to about 5,000 pages”. Raise `max_pages` in `data/seeds.json` and re-run the crawler to grow it. |
| 3. Index | 4 | Tokenizing, stemming, code terms (`__init__`, `c++`), positions, SQLite storage, titles, URLs, lengths and snippet text are done. |
| 4. Ranking | 5 | 30 labelled queries, BM25, title boost, PageRank and phrase search are done; proximity and synonyms from phase 10 are also in. |
| 5. API | 3 | FastAPI search endpoint with pagination, snippets, score breakdown, query length limit and rate limit are done. |
| 6. Web page | 4 | Search box, results, highlighting, pagination, why-this-result toggle, loading/waking/empty/error states, phone layout and keyboard use are done. |
| 7. Quality | 4 | 101 tests pass, snippets are plain text, typical search is 51 ms median (under 200 ms). GitHub Actions is written but has not run yet; it runs on the first push. |
| 8. Deploy | 4 | The index ships with the API and `render.yaml` is ready. The Render deploy and the sleep/wake test need your Render account. |
| 9. Portfolio | 4 | README case study, architecture diagram, screenshots, relevance table and before/after scores are done. The demo video and the portfolio entry are yours to record and add. |
| 10. Real engine | 8 | All eight features are done: typo correction, autocomplete, synonyms, proximity ranking, site filters, weekly refresh workflow, cache and query log. |

38 of the 46 items are done in the repository. The 8 open items are: push to a public
GitHub repository, run a full crawl up to about 5,000 pages, see GitHub Actions green,
deploy the API, deploy the static page, test after the free instance sleeps, record the
demo video and add the project to your portfolio. The push, Actions and Render items
need your GitHub and Render accounts; the crawl-size item needs a longer crawl (raise
the page caps in `data/seeds.json`); the video and portfolio entry are yours.

The longer development checklist PDF adds later roadmap items. Two frontend items
from it are also in place: the `/` keyboard shortcut and the dark/light theme. The
other items on that list (search history, an advanced search panel, sort options and
the rest of the phases) are not built.

## Scope: what is left out

This project intentionally leaves out the parts that would need servers, accounts or
paid services:

- **Whole-web crawling** — the crawl is limited to 14 documentation areas and 561
  indexed pages with path scopes and caps. The indexer itself has no fixed limit.
- **Ready-made search engines** — no Elasticsearch, no Lucene, no search library and no
  spell-check package. The inverted index, BM25, PageRank, proximity, phrase matching,
  snippets, synonym list, autocomplete and the SymSpell-style typo dictionary are
  written here.
- **Personalization, accounts, ads** — nobody logs in. The query log keeps only the
  query text, result count, time, cache flag and site filter: no personal data.
- **Large AI models** — no semantic search or answer generation. Matching is lexical
  (stems and a small hand-written synonym list), which is predictable, fast and fully
  explainable.
- **A database server** — the index is a file. Rebuilding means crawling and indexing
  offline (or in the weekly Actions job), then shipping the file.
- **Multi-machine scale** — the shipped service is one process and one SQLite file.
  [Scaling the index](#scaling-the-index) explains how the index would split if it
  grew.

## Lessons

- **Snippets needed the most work.** Fetching the text of 10 pages is cheap, but a long
  page can contain a common word thousands of times. Picking the window with a
  two-pointer scan over match positions cut the slowest query from about 600 ms to under
  100 ms.
- **On a small corpus, the title beats PageRank.** The page title is a strong and honest
  signal. PageRank still gets a small weight, but it changed no top-5 order on the 30
  test queries: with 561 pages, links are too sparse to rank on their own.
- **Politeness is not optional.** Django's documentation answered `429 Too Many
  Requests` during the first crawl. The crawler now waits for `Retry-After` and retries
  once; a slower resume run fetched the rest.
- **Free hosting shapes the design.** A read-only index file and a waking message are
  simpler than a database server, and they survive a free plan that sleeps and discards
  local file changes.
- **Small weights win.** Boosts should break ties between pages that already match in
  the body. Every larger weight scored worse on the labelled queries: vicinity adds
  0.069 to a score around 9.4 and moves one query up one place; synonyms at weight 0.25
  move it one more place.
- **Typo fixes should use your own words.** A delete-signature dictionary built from the
  index vocabulary covers 31,583 words and needs no third-party spell checker. It is
  built once in about 0.6 s on the first misspelled search; later fixes take under a
  millisecond.
- **Logging without personal data is enough.** Query, result count and time show what
  people look for and where the index fails, with nothing to leak. `--zero` turns the
  log into a list of gaps to fill.

## Next steps

- Allow two-edit typo corrections (the current dictionary catches one edit) and rank
  corrections by how often the word appears near the rest of the query.
- Grow the synonym list from clicked results, and compare it on the same 30 queries.
- Blend the page address (URL words) into the title signal or down-weight site-brand
  words in titles; both remaining misses come from brand titles outranking specific
  pages.
- Add a field-weighted BM25F instead of a separate title boost, and compare on the same
  30 queries.
- Expand the label set to 100 queries, keep a held-out split, and tune weights on the
  development split only. Add nDCG@10 so graded relevance can be scored.
- Keep the query log across restarts (a mounted disk or an external sink) and build a
  small report from `docsearch.querylog --zero`.

## License

MIT — see [LICENSE](LICENSE). Crawled page text belongs to the documentation sites
listed in `data/seeds.json`.
