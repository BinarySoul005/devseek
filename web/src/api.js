// Small API client. Every failure becomes an ApiError with a user-facing
// message and an HTTP status (0 for network errors).

const API_BASE = (import.meta.env.VITE_API_URL || '').replace(/\/$/, '')

export class ApiError extends Error {
  constructor(message, { status = 0 } = {}) {
    super(message)
    this.name = 'ApiError'
    this.status = status
  }
}

const WAKE_STATUSES = new Set([502, 503, 504])

// True when the request likely failed because the free server is asleep or
// restarting, rather than because of the query.
export function isWakeError(error) {
  return error?.status === 0 || WAKE_STATUSES.has(error?.status)
}

async function request(path, { signal, timeoutMs = 90000 } = {}) {
  const controller = new AbortController()
  let timedOut = false
  const timer = setTimeout(() => {
    timedOut = true
    controller.abort()
  }, timeoutMs)
  const onAbort = () => controller.abort()
  if (signal) {
    if (signal.aborted) controller.abort()
    else signal.addEventListener('abort', onAbort, { once: true })
  }

  let response
  try {
    response = await fetch(`${API_BASE}${path}`, {
      signal: controller.signal,
      headers: { Accept: 'application/json' },
    })
  } catch {
    if (signal?.aborted) {
      const abort = new Error('Request cancelled')
      abort.name = 'AbortError'
      throw abort
    }
    if (timedOut) {
      throw new ApiError('The search server took too long to answer. It may still be waking up.')
    }
    throw new ApiError('Could not reach the search server. It may be waking up, or the connection is down.')
  } finally {
    clearTimeout(timer)
    if (signal) signal.removeEventListener('abort', onAbort)
  }

  let body = null
  try {
    body = await response.json()
  } catch {
    body = null
  }

  if (!response.ok) {
    let message =
      body && typeof body.detail === 'string'
        ? body.detail
        : `The search server returned an error (${response.status}).`
    if (response.status === 429 && !(body && typeof body.detail === 'string')) {
      message = 'Too many searches. Please wait a moment and try again.'
    }
    if (WAKE_STATUSES.has(response.status)) {
      message = 'The search server is waking up. Please try again in a moment.'
    }
    throw new ApiError(message, { status: response.status })
  }
  if (!body || typeof body !== 'object') {
    throw new ApiError('The search server sent an unexpected answer.', { status: response.status })
  }
  return body
}

export function searchDocs(query, { page = 1, pageSize = 10, site = '', signal } = {}) {
  const params = new URLSearchParams({
    q: query,
    page: String(page),
    page_size: String(pageSize),
  })
  if (site) params.set('site', site)
  return request(`/api/search?${params.toString()}`, { signal })
}

export function getSuggestions(query, { signal } = {}) {
  const params = new URLSearchParams({ q: query })
  return request(`/api/suggest?${params.toString()}`, { signal, timeoutMs: 15000 })
}

export function getSites({ signal } = {}) {
  return request('/api/sites', { signal, timeoutMs: 15000 })
}

export function getHealth({ signal } = {}) {
  return request('/api/health', { signal, timeoutMs: 15000 })
}
