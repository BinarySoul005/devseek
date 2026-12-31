import { useCallback, useEffect, useRef, useState } from 'react'
import { ApiError, getHealth, getSites, getSuggestions, isWakeError, searchDocs } from './api.js'
import {
  EmptyState,
  ErrorState,
  HealthBadge,
  Hero,
  Logo,
  Pagination,
  ResultCard,
  ResultsSkeleton,
  SearchBar,
  SiteFilters,
  ThemeToggle,
  WakingState,
} from './components.jsx'

const PAGE_SIZE = 10
const WAKING_DELAY_MS = 2500
const SUGGEST_DELAY_MS = 140
const EXAMPLES = [
  'list comprehension',
  '"virtual environment"',
  'sqlite create index',
  'react state',
  'async await',
  'dictionary comprehension',
]
const THEME_KEY = 'devseek-theme'
const THEME_COLORS = { light: '#fbfaf8', dark: '#0f0f10' }

function readTheme() {
  return document.documentElement.dataset.theme === 'dark' ? 'dark' : 'light'
}

function readUrlState() {
  const params = new URLSearchParams(window.location.search)
  const q = (params.get('q') || '').trim()
  const parsedPage = parseInt(params.get('page') || '1', 10)
  const page = Number.isFinite(parsedPage) && parsedPage > 0 ? parsedPage : 1
  const site = (params.get('site') || '').trim().toLowerCase()
  return { q, page, site }
}

function writeUrlState(q, page, site = '', push = true) {
  const params = new URLSearchParams()
  if (q) {
    params.set('q', q)
    if (page > 1) params.set('page', String(page))
    if (site) params.set('site', site)
  }
  const queryString = params.toString()
  const url = `${window.location.pathname}${queryString ? `?${queryString}` : ''}`
  const state = { q, page, site }
  if (push) window.history.pushState(state, '', url)
  else window.history.replaceState(state, '', url)
}

export default function App() {
  const initialRef = useRef(null)
  if (initialRef.current === null) initialRef.current = readUrlState()
  const initial = initialRef.current

  const [input, setInput] = useState(initial.q)
  const [query, setQuery] = useState(initial.q)
  const [page, setPage] = useState(initial.page)
  const [site, setSite] = useState(initial.site)
  const [status, setStatus] = useState(initial.q ? 'loading' : 'idle')
  const [response, setResponse] = useState(null)
  const [error, setError] = useState(null)
  const [health, setHealth] = useState({ state: 'checking', data: null })
  const [openWhy, setOpenWhy] = useState({})
  const [suggestions, setSuggestions] = useState([])
  const [sites, setSites] = useState([])
  const [theme, setTheme] = useState(readTheme)

  const abortRef = useRef(null)
  const wakingTimerRef = useRef(null)
  const requestIdRef = useRef(0)
  const searchInputRef = useRef(null)
  const resultsTopRef = useRef(null)
  const sitesLoadedRef = useRef(false)

  const runSearch = useCallback(async (rawQuery, pageNumber, siteName = '', { focusResults = false } = {}) => {
    const trimmed = (rawQuery || '').trim()
    if (!trimmed) {
      setStatus('idle')
      setQuery('')
      setResponse(null)
      setError(null)
      return
    }
    if (abortRef.current) abortRef.current.abort()
    const controller = new AbortController()
    abortRef.current = controller
    const requestId = ++requestIdRef.current

    setStatus('loading')
    setError(null)
    setOpenWhy({})
    clearTimeout(wakingTimerRef.current)
    wakingTimerRef.current = setTimeout(() => {
      if (requestIdRef.current === requestId) {
        setStatus((current) => (current === 'loading' ? 'waking' : current))
      }
    }, WAKING_DELAY_MS)

    try {
      const data = await searchDocs(trimmed, {
        page: pageNumber,
        pageSize: PAGE_SIZE,
        site: siteName,
        signal: controller.signal,
      })
      if (requestIdRef.current !== requestId) return
      clearTimeout(wakingTimerRef.current)
      setResponse(data)
      setStatus('success')
      if (focusResults) {
        requestAnimationFrame(() => {
          const target = resultsTopRef.current
          if (!target) return
          const reduceMotion = window.matchMedia('(prefers-reduced-motion: reduce)').matches
          target.scrollIntoView({ behavior: reduceMotion ? 'auto' : 'smooth', block: 'start' })
          target.focus({ preventScroll: true })
        })
      }
    } catch (caught) {
      if (requestIdRef.current !== requestId) return
      if (caught?.name === 'AbortError') return
      clearTimeout(wakingTimerRef.current)
      setError(
        caught instanceof ApiError
          ? caught
          : new ApiError('Something went wrong while searching. Please try again.'),
      )
      setResponse(null)
      setStatus('error')
    }
  }, [])

  // Theme: keep the html attribute and the browser color in sync with the state.
  useEffect(() => {
    document.documentElement.dataset.theme = theme
    const meta = document.querySelector('meta[name="theme-color"]')
    if (meta) meta.setAttribute('content', THEME_COLORS[theme])
  }, [theme])

  // Follow system theme changes while the visitor has no saved choice.
  useEffect(() => {
    const media = window.matchMedia('(prefers-color-scheme: dark)')
    const onChange = (event) => {
      let saved = null
      try {
        saved = localStorage.getItem(THEME_KEY)
      } catch (error) {
        saved = null
      }
      if (!saved) setTheme(event.matches ? 'dark' : 'light')
    }
    media.addEventListener('change', onChange)
    return () => media.removeEventListener('change', onChange)
  }, [])

  const toggleTheme = () => {
    const next = theme === 'dark' ? 'light' : 'dark'
    setTheme(next)
    try {
      localStorage.setItem(THEME_KEY, next)
    } catch (error) {
      // Storage can be blocked (private mode); the toggle still works for this visit.
    }
  }

  // Health check: tells the user when a sleeping free server is waking up.
  useEffect(() => {
    let cancelled = false
    let timer = null
    let attempts = 0
    const check = async () => {
      if (cancelled) return
      try {
        const data = await getHealth()
        if (cancelled) return
        setHealth({ state: 'awake', data })
      } catch (caught) {
        if (cancelled) return
        attempts += 1
        const waking = (caught instanceof ApiError && isWakeError(caught)) || !(caught instanceof ApiError)
        const keepTrying = waking && attempts < 12
        setHealth({ state: keepTrying ? 'waking' : waking ? 'waking' : 'error', data: null })
        if (keepTrying) timer = setTimeout(check, 5000)
      }
    }
    check()
    return () => {
      cancelled = true
      clearTimeout(timer)
    }
  }, [])

  // Site list for the filter chips; loaded once the server is awake.
  useEffect(() => {
    if (health.state !== 'awake' || sitesLoadedRef.current) return
    sitesLoadedRef.current = true
    let cancelled = false
    getSites()
      .then((data) => {
        if (!cancelled && Array.isArray(data.sites)) setSites(data.sites)
      })
      .catch(() => {})
    return () => {
      cancelled = true
    }
  }, [health.state])

  // Autocomplete: ask for suggestions shortly after the user stops typing.
  useEffect(() => {
    const trimmed = input.trim()
    if (!trimmed || trimmed === query || /\s$/.test(input) || trimmed.length < 2) {
      setSuggestions([])
      return
    }
    const controller = new AbortController()
    const timer = setTimeout(() => {
      getSuggestions(trimmed, { signal: controller.signal })
        .then((data) => {
          if (controller.signal.aborted) return
          setSuggestions(Array.isArray(data.suggestions) ? data.suggestions : [])
        })
        .catch(() => {})
    }, SUGGEST_DELAY_MS)
    return () => {
      clearTimeout(timer)
      controller.abort()
    }
  }, [input, query])

  // Run the query from the URL on first load, and on back/forward navigation.
  useEffect(() => {
    const start = readUrlState()
    if (start.q) runSearch(start.q, start.page, start.site)

    const onPopState = () => {
      const next = readUrlState()
      setInput(next.q)
      setQuery(next.q)
      setPage(next.page)
      setSite(next.site)
      setSuggestions([])
      if (next.q) {
        runSearch(next.q, next.page, next.site)
      } else {
        setStatus('idle')
        setResponse(null)
        setError(null)
      }
    }
    window.addEventListener('popstate', onPopState)
    return () => {
      window.removeEventListener('popstate', onPopState)
      abortRef.current?.abort()
      clearTimeout(wakingTimerRef.current)
    }
  }, [runSearch])

  // Press "/" to focus the search box, like on documentation sites.
  useEffect(() => {
    const onKeyDown = (event) => {
      if (event.key !== '/' || event.metaKey || event.ctrlKey || event.altKey) return
      const target = event.target
      const tag = target && target.tagName
      if (tag === 'INPUT' || tag === 'TEXTAREA' || (target && target.isContentEditable)) return
      event.preventDefault()
      searchInputRef.current?.focus()
      searchInputRef.current?.select()
    }
    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [])

  const submit = useCallback(
    (value) => {
      const trimmed = (value || '').trim()
      setInput(trimmed)
      setQuery(trimmed)
      setPage(1)
      setOpenWhy({})
      setSuggestions([])
      writeUrlState(trimmed, 1, trimmed ? site : '', true)
      if (trimmed) {
        runSearch(trimmed, 1, site, { focusResults: true })
      } else {
        abortRef.current?.abort()
        setStatus('idle')
        setResponse(null)
        setError(null)
      }
    },
    [runSearch, site],
  )

  const resetToHome = (event) => {
    event.preventDefault()
    abortRef.current?.abort()
    clearTimeout(wakingTimerRef.current)
    setInput('')
    setQuery('')
    setPage(1)
    setSite('')
    setSuggestions([])
    setResponse(null)
    setError(null)
    setOpenWhy({})
    setStatus('idle')
    writeUrlState('', 1, '', true)
    searchInputRef.current?.focus()
  }

  const goToPage = (nextPage) => {
    if (!query || nextPage === page) return
    setPage(nextPage)
    writeUrlState(query, nextPage, site, true)
    runSearch(query, nextPage, site, { focusResults: true })
  }

  const chooseSite = (nextSite) => {
    if (!query || nextSite === site) return
    setSite(nextSite)
    setPage(1)
    writeUrlState(query, 1, nextSite, true)
    runSearch(query, 1, nextSite, { focusResults: true })
  }

  const retry = () => {
    if (query) runSearch(query, page, site, { focusResults: true })
  }

  const toggleWhy = (url) => {
    setOpenWhy((previous) => ({ ...previous, [url]: !previous[url] }))
  }

  const showHero = status === 'idle'
  const liveMessage =
    status === 'waking'
      ? 'Waking the search server. This can take up to a minute.'
      : status === 'loading'
        ? 'Searching…'
        : status === 'success' && response
          ? `${response.total} ${response.total === 1 ? 'result' : 'results'} for ${response.query}.`
          : status === 'error' && error
            ? `Search failed: ${error.message}`
            : ''

  const startIndex = response ? (response.page - 1) * response.page_size : 0
  const healthData = health.state === 'awake' ? health.data : null

  return (
    <div className="page">
      <a className="skip-link" href="#main">
        Skip to search
      </a>
      <header className="site-header">
        <div className="container header-inner">
          <a className="brand" href="/" onClick={resetToHome}>
            <Logo />
            <span>DevSeek</span>
          </a>
          <div className="header-tools">
            <HealthBadge health={health} />
            <ThemeToggle theme={theme} onToggle={toggleTheme} />
          </div>
        </div>
      </header>

      <main id="main" className="container main">
        {showHero ? <Hero examples={EXAMPLES} onPick={submit} pageCount={healthData?.pages} /> : null}
        {!showHero ? <h1 className="sr-only">DevSeek search results</h1> : null}

        <SearchBar
          inputRef={searchInputRef}
          value={input}
          onChange={setInput}
          onSubmit={submit}
          onSuggestionPick={submit}
          suggestions={suggestions}
          compact={!showHero}
        />

        <p className="sr-only" role="status" aria-live="polite">
          {liveMessage}
        </p>

        {status === 'waking' ? <WakingState /> : null}
        {status === 'loading' ? <ResultsSkeleton /> : null}
        {status === 'error' && error ? <ErrorState error={error} onRetry={retry} /> : null}

        {status === 'success' && response ? (
          <section className="results" aria-label="Search results">
            <div className="results-summary" ref={resultsTopRef} tabIndex={-1}>
              {response.total > 0 ? (
                <p>
                  Showing{' '}
                  <strong>
                    {startIndex + 1}–{Math.min(startIndex + response.page_size, response.total)}
                  </strong>{' '}
                  of <strong>{response.total}</strong> {response.total === 1 ? 'result' : 'results'} for{' '}
                  <strong>“{response.query}”</strong>
                  {response.site ? (
                    <>
                      {' '}
                      on <strong>{response.site}</strong>
                    </>
                  ) : null}
                  <span className="took"> · {formatMs(response.took_ms)}</span>
                  {response.cached ? <span className="took"> · cached</span> : null}
                </p>
              ) : (
                <p>
                  No results for <strong>“{response.query}”</strong>
                  {response.site ? (
                    <>
                      {' '}
                      on <strong>{response.site}</strong>
                    </>
                  ) : null}
                </p>
              )}
              {response.total > 0 && response.did_you_mean ? (
                <p className="did-you-mean">
                  Did you mean{' '}
                  <button type="button" className="link-button" onClick={() => submit(response.did_you_mean)}>
                    {response.did_you_mean}
                  </button>
                  ?
                </p>
              ) : null}
            </div>

            <SiteFilters sites={sites} site={site} onPick={chooseSite} />

            {response.results.length === 0 ? (
              <EmptyState
                query={response.query}
                notice={response.notice}
                examples={EXAMPLES}
                onPick={submit}
                didYouMean={response.did_you_mean}
                site={site}
                onClearSite={() => chooseSite('')}
              />
            ) : (
              <>
                <ol className="result-list">
                  {response.results.map((result, index) => (
                    <ResultCard
                      key={result.url}
                      result={result}
                      index={index}
                      open={Boolean(openWhy[result.url])}
                      onToggle={() => toggleWhy(result.url)}
                    />
                  ))}
                </ol>
                <Pagination page={response.page} totalPages={response.total_pages} onChange={goToPage} />
              </>
            )}
          </section>
        ) : null}
      </main>

      <footer className="site-footer">
        <div className="container footer-inner">
          <p>
            DevSeek is a portfolio search engine. It crawls documentation politely, builds its own
            inverted index in SQLite and serves it read-only.
          </p>
          <p className="footer-meta">
            {healthData ? (
              <>
                Index: {healthData.pages.toLocaleString()} pages, {healthData.terms.toLocaleString()} terms
                {healthData.built_at ? ` · built ${formatDate(healthData.built_at)}` : ''}
              </>
            ) : (
              'Waiting for the server…'
            )}
            {' · '}
            <a href="/api/docs" target="_blank" rel="noreferrer">
              API docs
            </a>
          </p>
        </div>
      </footer>
    </div>
  )
}

function formatMs(ms) {
  if (typeof ms !== 'number' || Number.isNaN(ms)) return ''
  if (ms < 1) return '<1 ms'
  if (ms < 100) return `${ms.toFixed(1)} ms`
  return `${Math.round(ms)} ms`
}

function formatDate(value) {
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return value
  return date.toLocaleDateString('en', { year: 'numeric', month: 'short', day: 'numeric' })
}
