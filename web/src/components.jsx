// Presentational components for the search page.
// Titles and snippets arrive as plain-text parts and are rendered as text
// nodes with <mark> for highlights, so page content can never inject HTML.

import { useEffect, useState } from 'react'
import { isWakeError } from './api.js'

export function Logo() {
  return (
    <svg className="logo" viewBox="0 0 24 24" width="22" height="22" aria-hidden="true" focusable="false">
      <circle cx="10.5" cy="10.5" r="6.25" fill="none" stroke="currentColor" strokeWidth="2" />
      <line x1="15.2" y1="15.2" x2="20.5" y2="20.5" stroke="currentColor" strokeWidth="2" strokeLinecap="round" />
      <circle className="logo-dot" cx="10.5" cy="10.5" r="1.9" />
    </svg>
  )
}

export function ThemeToggle({ theme, onToggle }) {
  const dark = theme === 'dark'
  return (
    <button
      type="button"
      className="theme-toggle"
      onClick={onToggle}
      aria-label="Dark mode"
      aria-pressed={dark}
      title={dark ? 'Switch to light theme' : 'Switch to dark theme'}
    >
      {dark ? (
        <svg viewBox="0 0 24 24" width="18" height="18" aria-hidden="true" focusable="false">
          <circle cx="12" cy="12" r="4.2" fill="none" stroke="currentColor" strokeWidth="1.8" />
          <path
            d="M12 2.5v2.2M12 19.3v2.2M2.5 12h2.2M19.3 12h2.2M5.3 5.3l1.6 1.6M17.1 17.1l1.6 1.6M18.7 5.3l-1.6 1.6M6.9 17.1l-1.6 1.6"
            fill="none"
            stroke="currentColor"
            strokeWidth="1.8"
            strokeLinecap="round"
          />
        </svg>
      ) : (
        <svg viewBox="0 0 24 24" width="18" height="18" aria-hidden="true" focusable="false">
          <path
            d="M20.5 14.2A8.6 8.6 0 0 1 9.8 3.5a8.6 8.6 0 1 0 10.7 10.7Z"
            fill="none"
            stroke="currentColor"
            strokeWidth="1.8"
            strokeLinejoin="round"
          />
        </svg>
      )}
    </button>
  )
}

export function Highlighted({ parts }) {
  return parts.map((part, index) =>
    part.highlight ? <mark key={index}>{part.text}</mark> : <span key={index}>{part.text}</span>,
  )
}

export function HealthBadge({ health }) {
  const labels = {
    checking: ['Checking server…', 'checking', 'Contacting the search server.'],
    awake: [
      `${health.data?.pages?.toLocaleString() ?? 0} pages indexed`,
      'awake',
      health.data?.built_at ? `Index built ${formatLongDate(health.data.built_at)}` : undefined,
    ],
    waking: ['Server waking up…', 'waking', 'The free server sleeps when idle and takes about a minute to wake.'],
    error: ['Server offline', 'error', 'The search server did not answer.'],
  }
  const [label, kind, title] = labels[health.state] || labels.checking
  return (
    <span className={`health health--${kind}`} title={title}>
      <span className="health-dot" aria-hidden="true" />
      <span>{label}</span>
    </span>
  )
}

export function Hero({ examples, onPick, pageCount }) {
  const scope = pageCount ? `${pageCount.toLocaleString()} documentation pages` : 'a focused set of documentation pages'
  return (
    <section className="hero" aria-labelledby="hero-title">
      <p className="eyebrow">Programming documentation search</p>
      <h1 id="hero-title">
        Find the right docs page.
        <span className="hero-sub">See why it ranked.</span>
      </h1>
      <p className="lead">
        DevSeek searches {scope} with its own index: BM25 relevance, title and proximity boosts,
        and PageRank from links between pages. Plus exact phrases, typo fixes, autocomplete and
        site filters.
      </p>
      <div className="examples" aria-label="Example searches">
        <span className="examples-label">Try</span>
        {examples.map((example) => (
          <button key={example} type="button" className="example" onClick={() => onPick(example)}>
            {example}
          </button>
        ))}
      </div>
    </section>
  )
}

export function SearchBar({ inputRef, value, onChange, onSubmit, onSuggestionPick, suggestions = [], compact }) {
  const [activeIndex, setActiveIndex] = useState(-1)
  const [dismissed, setDismissed] = useState(false)

  useEffect(() => {
    setActiveIndex(-1)
    setDismissed(false)
  }, [suggestions])

  const listOpen = !dismissed && suggestions.length > 0

  const pick = (text) => {
    setDismissed(true)
    setActiveIndex(-1)
    ;(onSuggestionPick || onSubmit)(text)
  }

  const handleSubmit = (event) => {
    event.preventDefault()
    onSubmit(value)
  }

  const handleKeyDown = (event) => {
    if (event.key === 'Escape') {
      if (listOpen) {
        setDismissed(true)
        setActiveIndex(-1)
      } else if (value) {
        onChange('')
      } else {
        event.currentTarget.blur()
      }
    } else if (event.key === 'ArrowDown' && listOpen) {
      event.preventDefault()
      setActiveIndex((current) => (current + 1) % suggestions.length)
    } else if (event.key === 'ArrowUp' && listOpen) {
      event.preventDefault()
      setActiveIndex((current) => (current <= 0 ? suggestions.length - 1 : current - 1))
    } else if (event.key === 'Enter' && listOpen && activeIndex >= 0 && activeIndex < suggestions.length) {
      event.preventDefault()
      pick(suggestions[activeIndex].text)
    }
  }

  return (
    <form className={`search-form${compact ? ' search-form--compact' : ''}`} role="search" onSubmit={handleSubmit}>
      <label className="sr-only" htmlFor="search-input">
        Search the documentation
      </label>
      <div className="search-row">
        <div className="search-field">
          <svg className="search-icon" viewBox="0 0 24 24" width="20" height="20" aria-hidden="true" focusable="false">
            <circle cx="11" cy="11" r="6.5" fill="none" stroke="currentColor" strokeWidth="2" />
            <line x1="16" y1="16" x2="21" y2="21" stroke="currentColor" strokeWidth="2" strokeLinecap="round" />
          </svg>
          <input
            id="search-input"
            ref={inputRef}
            type="search"
            name="q"
            value={value}
            onChange={(event) => onChange(event.target.value)}
            onKeyDown={handleKeyDown}
            placeholder="Search documentation…"
            maxLength={256}
            autoComplete="off"
            autoCapitalize="off"
            autoCorrect="off"
            spellCheck="false"
            enterKeyHint="search"
            role="combobox"
            aria-expanded={listOpen}
            aria-controls="search-suggestions"
            aria-autocomplete="list"
            aria-activedescendant={listOpen && activeIndex >= 0 ? `suggestion-${activeIndex}` : undefined}
            aria-describedby="search-hint"
          />
          {value ? (
            <button
              type="button"
              className="clear-button"
              aria-label="Clear search"
              onClick={() => {
                onChange('')
                inputRef.current?.focus()
              }}
            >
              <svg viewBox="0 0 24 24" width="16" height="16" aria-hidden="true" focusable="false">
                <line x1="6" y1="6" x2="18" y2="18" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" />
                <line x1="18" y1="6" x2="6" y2="18" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" />
              </svg>
            </button>
          ) : (
            <kbd className="slash-hint" aria-hidden="true">
              /
            </kbd>
          )}
        </div>
        <button type="submit" className="search-button">
          Search
        </button>
      </div>
      {listOpen ? (
        <ul className="suggestions" id="search-suggestions" role="listbox" aria-label="Search suggestions">
          {suggestions.map((item, index) => (
            <li
              key={`${item.kind}-${item.text}`}
              id={`suggestion-${index}`}
              role="option"
              aria-selected={index === activeIndex}
              className={`suggestion${index === activeIndex ? ' suggestion--active' : ''}`}
              onMouseDown={(event) => event.preventDefault()}
              onMouseEnter={() => setActiveIndex(index)}
              onClick={() => pick(item.text)}
            >
              <span className={`suggestion-kind suggestion-kind--${item.kind}`}>
                {item.kind === 'title' ? 'Page' : 'Word'}
              </span>
              <span className="suggestion-text">{item.text}</span>
            </li>
          ))}
        </ul>
      ) : null}
      <p id="search-hint" className="search-hint">
        Put words in &quot;double quotes&quot; for an exact phrase. Press <kbd>/</kbd> to focus the
        search box. Up to 16 words per search.
      </p>
    </form>
  )
}

export function SiteFilters({ sites, site, onPick }) {
  if (!sites || sites.length <= 1) return null
  return (
    <div className="site-filters" role="group" aria-label="Filter results by documentation site">
      <span className="site-filters-label">Site</span>
      <button
        type="button"
        className={`site-chip${!site ? ' site-chip--active' : ''}`}
        aria-pressed={!site}
        onClick={() => onPick('')}
      >
        All
      </button>
      {sites.map((item) => (
        <button
          key={item.site}
          type="button"
          className={`site-chip${site === item.site ? ' site-chip--active' : ''}`}
          aria-pressed={site === item.site}
          title={`${item.pages} indexed ${item.pages === 1 ? 'page' : 'pages'} on ${item.site}`}
          onClick={() => onPick(item.site)}
        >
          {item.site}
          <span className="site-count">{item.pages}</span>
        </button>
      ))}
    </div>
  )
}

export function ResultCard({ result, index, open, onToggle }) {
  const panelId = `why-${index}`
  return (
    <li className="result">
      <article aria-labelledby={`result-title-${index}`}>
        <h2 className="result-title" id={`result-title-${index}`}>
          <a href={result.url} target="_blank" rel="noopener noreferrer">
            <Highlighted parts={result.title_parts} />
          </a>
        </h2>
        <p className="result-url">{prettyUrl(result.url)}</p>
        <p className="result-snippet">
          <Highlighted parts={result.snippet} />
        </p>
        <div className="result-footer">
          <span
            className="result-score"
            title="Total score: BM25 + title boost + word proximity + PageRank boost"
          >
            Score {result.score.toFixed(2)}
          </span>
          <button
            type="button"
            className="why-button"
            aria-expanded={open}
            aria-controls={panelId}
            onClick={onToggle}
          >
            <span>{open ? 'Hide details' : 'Why this result?'}</span>
            <svg
              className={`chevron${open ? ' chevron--open' : ''}`}
              viewBox="0 0 24 24"
              width="16"
              height="16"
              aria-hidden="true"
              focusable="false"
            >
              <polyline points="6 9 12 15 18 9" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round" />
            </svg>
          </button>
        </div>
        {open ? <WhyPanel result={result} id={panelId} /> : null}
      </article>
    </li>
  )
}

function WhyPanel({ result, id }) {
  const explain = result.explain
  const rows = [
    {
      label: 'BM25 (word matches)',
      key: 'bm25',
      value: explain.bm25,
      hint: `Term frequency, word rarity (idf sum ${explain.idf_sum.toFixed(2)}) and page length (${explain.doc_length} words).`,
    },
    {
      label: 'Title boost',
      key: 'title',
      value: explain.title_boost,
      hint:
        explain.title_weight > 0
          ? explain.title_hits.length
            ? `Query words found in the title: ${explain.title_hits.join(', ')} (weight ${explain.title_weight}).`
            : 'No query words appear in this page title.'
          : 'Title boost is turned off.',
    },
    {
      label: 'Word proximity',
      key: 'proximity',
      value: explain.proximity_boost,
      hint:
        explain.proximity_weight > 0
          ? explain.closest_gap != null
            ? `Closest pair of matched query words is ${explain.closest_gap} ${explain.closest_gap === 1 ? 'word' : 'words'} apart. Words near each other add more (weight ${explain.proximity_weight}).`
            : 'Needs two different matched query words on the page.'
          : 'Proximity boost is turned off.',
    },
    {
      label: 'PageRank boost',
      key: 'pagerank',
      value: explain.pagerank_boost,
      hint:
        explain.pagerank_weight > 0
          ? `Linked from ${explain.incoming_links} crawled ${explain.incoming_links === 1 ? 'page' : 'pages'}; PageRank ${explain.pagerank.toFixed(4)}, ${Math.round(explain.pagerank_normalized * 100)}% of the top page (weight ${explain.pagerank_weight}).`
          : 'PageRank boost is turned off.',
    },
  ]
  const maxValue = Math.max(...rows.map((row) => row.value), 1e-9)

  return (
    <div className="why" id={id}>
      <p className="why-formula">
        <code>score = BM25 + title boost + proximity + PageRank boost</code>
      </p>
      <ul className="why-list">
        {rows.map((row) => (
          <li key={row.key} className="why-row">
            <div className="why-row-head">
              <span className="why-label">{row.label}</span>
              <span className="why-value">+{row.value.toFixed(2)}</span>
            </div>
            <div className="why-bar" aria-hidden="true">
              <span
                className={`why-fill why-fill--${row.key}`}
                style={{ width: `${row.value > 0 ? Math.max(3, (row.value / maxValue) * 100) : 0}%` }}
              />
            </div>
            <p className="why-hint">{row.hint}</p>
          </li>
        ))}
      </ul>
      <dl className="why-meta">
        <div>
          <dt>Total score</dt>
          <dd>{explain.total.toFixed(2)}</dd>
        </div>
        <div>
          <dt>Matched words</dt>
          <dd>{explain.matched_terms.length ? explain.matched_terms.join(', ') : '—'}</dd>
        </div>
        {explain.matched_synonyms && explain.matched_synonyms.length > 0 ? (
          <div>
            <dt>Matched through synonyms</dt>
            <dd>{explain.matched_synonyms.join(', ')}</dd>
          </div>
        ) : null}
        {explain.unmatched_terms.length > 0 ? (
          <div>
            <dt>Words not in the index</dt>
            <dd>{explain.unmatched_terms.join(', ')}</dd>
          </div>
        ) : null}
      </dl>
      <p className="why-note">
        Words are shown in stemmed form, so “comprehens” stands for “comprehension” and
        “comprehensions”.
      </p>
    </div>
  )
}

export function Pagination({ page, totalPages, onChange }) {
  if (!totalPages || totalPages <= 1) return null
  const items = pageItems(page, totalPages)
  return (
    <nav className="pagination" aria-label="Search result pages">
      <button
        type="button"
        className="page-button page-button--step"
        onClick={() => onChange(page - 1)}
        disabled={page <= 1}
      >
        <span aria-hidden="true">←</span> Previous
      </button>
      <ol className="page-list">
        {items.map((item) =>
          typeof item === 'number' ? (
            <li key={item}>
              <button
                type="button"
                className={`page-button page-number${item === page ? ' page-number--current' : ''}`}
                aria-label={`Page ${item}`}
                aria-current={item === page ? 'page' : undefined}
                onClick={() => onChange(item)}
              >
                {item}
              </button>
            </li>
          ) : (
            <li key={item} className="page-gap" aria-hidden="true">
              …
            </li>
          ),
        )}
      </ol>
      <button
        type="button"
        className="page-button page-button--step"
        onClick={() => onChange(page + 1)}
        disabled={page >= totalPages}
      >
        Next <span aria-hidden="true">→</span>
      </button>
    </nav>
  )
}

function pageItems(current, total) {
  if (total <= 7) return Array.from({ length: total }, (_, i) => i + 1)
  const items = [1]
  if (current > 3) items.push('gap-start')
  const from = Math.max(2, current - 1)
  const to = Math.min(total - 1, current + 1)
  for (let p = from; p <= to; p += 1) items.push(p)
  if (current < total - 2) items.push('gap-end')
  items.push(total)
  return items
}

export function ResultsSkeleton() {
  return (
    <div className="results" aria-hidden="true">
      <p className="loading-label">Searching…</p>
      {[0, 1, 2].map((item) => (
        <div key={item} className="skeleton-card">
          <div className="skeleton skeleton--title" />
          <div className="skeleton skeleton--url" />
          <div className="skeleton skeleton--line" />
          <div className="skeleton skeleton--line skeleton--short" />
        </div>
      ))}
    </div>
  )
}

export function WakingState() {
  return (
    <section className="state-card state-card--waking" aria-label="Server waking up">
      <div className="spinner" aria-hidden="true" />
      <div>
        <h2>Waking up the search server…</h2>
        <p>
          The API runs on a free plan that sleeps after 15 minutes without traffic. The first search
          can take up to a minute. Your query runs as soon as the server answers.
        </p>
      </div>
    </section>
  )
}

export function ErrorState({ error, onRetry }) {
  const wake = isWakeError(error)
  return (
    <section className="state-card state-card--error" role="alert">
      <div className="state-icon" aria-hidden="true">
        !
      </div>
      <div>
        <h2>{wake ? 'The server did not answer yet' : 'Search failed'}</h2>
        <p>{error.message}</p>
        <button type="button" className="button" onClick={onRetry}>
          Try again
        </button>
      </div>
    </section>
  )
}

export function EmptyState({ query, notice, examples, onPick, didYouMean, site, onClearSite }) {
  return (
    <div className="empty-state">
      <div className="state-icon state-icon--soft" aria-hidden="true">
        <svg viewBox="0 0 24 24" width="22" height="22" focusable="false">
          <circle cx="11" cy="11" r="6.5" fill="none" stroke="currentColor" strokeWidth="2" />
          <line x1="16" y1="16" x2="21" y2="21" stroke="currentColor" strokeWidth="2" strokeLinecap="round" />
        </svg>
      </div>
      <h2>No pages matched “{query}”</h2>
      {notice ? <p className="empty-notice">{notice}</p> : null}
      {didYouMean ? (
        <p className="did-you-mean">
          Did you mean{' '}
          <button type="button" className="link-button" onClick={() => onPick(didYouMean)}>
            {didYouMean}
          </button>
          ?
        </p>
      ) : null}
      {site ? (
        <button type="button" className="button button--soft empty-action" onClick={onClearSite}>
          Show all sites
        </button>
      ) : null}
      <ul className="empty-tips">
        <li>Check the spelling of each word.</li>
        <li>Try fewer or more general words.</li>
        <li>Remove quotes to search words separately instead of as an exact phrase.</li>
      </ul>
      <div className="examples examples--center" aria-label="Example searches">
        <span className="examples-label">Try</span>
        {examples.slice(0, 4).map((example) => (
          <button key={example} type="button" className="example" onClick={() => onPick(example)}>
            {example}
          </button>
        ))}
      </div>
    </div>
  )
}

export function prettyUrl(url) {
  return url.replace(/^https?:\/\//, '').replace(/\/$/, '')
}

function formatLongDate(value) {
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return value
  return date.toLocaleDateString('en', { year: 'numeric', month: 'long', day: 'numeric' })
}
