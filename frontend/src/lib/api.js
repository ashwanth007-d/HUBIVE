import axios from 'axios'

const SESSION_STORAGE_KEY = 'hubive_auth_session'

const getDefaultApiUrl = () => {
  if (import.meta.env.DEV) return 'http://127.0.0.1:8000'
  if (typeof window !== 'undefined' && window.location?.origin) return window.location.origin
  return 'http://127.0.0.1:8000'
}

export const getApiUrl = () => {
  const envUrl = (import.meta.env.VITE_API_URL || '').trim().replace(/\/+$/, '')
  const fallback = getDefaultApiUrl()
  if (!envUrl) return fallback

  if (typeof window !== 'undefined') {
    const host = window.location.hostname
    const isLocal = host === 'localhost' || host === '127.0.0.1'
    const isEnvLocal = envUrl.includes('localhost') || envUrl.includes('127.0.0.1') || envUrl.includes('0.0.0.0')
    if (!isLocal && isEnvLocal) return fallback
  }

  return envUrl
}

export const API_URL = getApiUrl()

export const getStoredSession = () => {
  try {
    const raw = window.localStorage.getItem(SESSION_STORAGE_KEY)
    if (!raw) return null
    const parsed = JSON.parse(raw)
    if (!parsed || typeof parsed !== 'object' || !parsed.access_token) return null
    return parsed
  } catch {
    return null
  }
}

export const setStoredSession = (session) => {
  try {
    if (!session) {
      window.localStorage.removeItem(SESSION_STORAGE_KEY)
      return
    }
    window.localStorage.setItem(SESSION_STORAGE_KEY, JSON.stringify(session))
  } catch {}
}

export const clearStoredSession = () => {
  setStoredSession(null)
}

let sessionListener = null
export const onAuthSessionChange = (listener) => {
  sessionListener = listener
  return () => {
    if (sessionListener === listener) sessionListener = null
  }
}

const notifySessionChange = (session) => {
  if (typeof sessionListener === 'function') {
    try { sessionListener(session) } catch {}
  }
}

const isBackendRequest = (config) => {
  const rawUrl = config?.url || ''
  const base = config?.baseURL || ''
  const resolved = rawUrl.startsWith('http://') || rawUrl.startsWith('https://')
    ? rawUrl
    : `${base}${rawUrl}`
  return (
    resolved === API_URL ||
    resolved.startsWith(`${API_URL}/`) ||
    resolved.startsWith(`${API_URL}?`)
  )
}

const isAuthBypassPath = (url = '') => (
  url.includes('/api/auth/login') ||
  url.includes('/api/auth/register') ||
  url.includes('/api/auth/refresh') ||
  url.includes('/api/auth/logout') ||
  url.includes('/api/auth/providers')
)

let refreshPromise = null

export const refreshStoredSession = async () => {
  if (refreshPromise) return refreshPromise
  const current = getStoredSession()
  if (!current?.refresh_token) return null

  refreshPromise = axios
    .create({ baseURL: API_URL })
    .post('/api/auth/refresh', { refresh_token: current.refresh_token })
    .then((res) => {
      const nextSession = {
        access_token: res.data.access_token,
        refresh_token: res.data.refresh_token,
        token_type: res.data.token_type || 'bearer',
        expires_in: res.data.expires_in,
        user: res.data.user,
      }
      setStoredSession(nextSession)
      notifySessionChange(nextSession)
      return nextSession
    })
    .catch(() => {
      clearStoredSession()
      notifySessionChange(null)
      return null
    })
    .finally(() => {
      refreshPromise = null
    })

  return refreshPromise
}

const attachAuthInterceptors = (instance) => {
  instance.interceptors.request.use((config) => {
    if (!isBackendRequest(config) || isAuthBypassPath(config.url || '')) return config
    const stored = getStoredSession()
    if (stored?.access_token) {
      config.headers = config.headers || {}
      if (!config.headers.Authorization && !config.headers.authorization) {
        config.headers.Authorization = `Bearer ${stored.access_token}`
      }
    }
    return config
  })

  instance.interceptors.response.use(
    (response) => response,
    async (error) => {
      const original = error?.config
      const status = error?.response?.status
      if (
        !original ||
        original._authRetry ||
        status !== 401 ||
        !isBackendRequest(original) ||
        isAuthBypassPath(original.url || '')
      ) {
        return Promise.reject(error)
      }

      const stored = getStoredSession()
      if (!stored?.refresh_token) return Promise.reject(error)

      original._authRetry = true
      const refreshed = await refreshStoredSession()
      if (!refreshed?.access_token) return Promise.reject(error)

      original.headers = original.headers || {}
      original.headers.Authorization = `Bearer ${refreshed.access_token}`
      return instance(original)
    },
  )
}

export const apiClient = axios.create({
  baseURL: API_URL,
})

attachAuthInterceptors(apiClient)
attachAuthInterceptors(axios)

export const formatApiError = (err, fallback = 'Request failed. Please try again.') => {
  const detail = err?.response?.data?.detail
  if (typeof detail === 'string' && detail.trim()) return detail
  if (Array.isArray(detail) && detail.length > 0) {
    return detail[0]?.msg || fallback
  }
  return err?.message || fallback
}

// Local JWT Auth API helpers
export const authRegister = (email, password, displayName = undefined, inviteCode = undefined) =>
  apiClient.post('/api/auth/register', {
    email,
    password,
    ...(displayName ? { display_name: displayName } : {}),
    ...(inviteCode ? { invite_code: inviteCode } : {}),
  })

export const authLogin = (email, password) =>
  apiClient.post('/api/auth/login', { email, password })

export const authMe = (accessToken = null) =>
  apiClient.get(
    '/api/auth/me',
    accessToken ? { headers: { Authorization: `Bearer ${accessToken}` } } : undefined,
  )

export const authRefresh = (refreshToken) =>
  apiClient.post('/api/auth/refresh', { refresh_token: refreshToken })

export const authLogout = (refreshToken = null) =>
  apiClient.post('/api/auth/logout', refreshToken ? { refresh_token: refreshToken } : {})

export const authProviders = () =>
  apiClient.get('/api/auth/providers')

export const getVideoPresignedUrl = (jobId, headers, download = false) =>
  apiClient.get(`/api/video/${jobId}`, { headers, params: download ? { download: 1 } : {} })
