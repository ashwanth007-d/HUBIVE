import { createContext, useContext, useEffect, useState } from 'react'
import {
  authLogin,
  authLogout,
  authMe,
  authProviders,
  authRegister,
  clearStoredSession,
  formatApiError,
  getStoredSession,
  onAuthSessionChange,
  refreshStoredSession,
  setStoredSession,
} from '../lib/api'

const AuthContext = createContext(null)

const normalizeUser = (rawUser) => {
  if (!rawUser) return null
  return {
    ...rawUser,
    is_admin: Boolean(rawUser.is_admin),
    app_metadata: {
      ...(rawUser.app_metadata || {}),
      is_admin: Boolean(rawUser.is_admin),
    },
  }
}

const buildSession = (payload) => {
  const user = normalizeUser(payload?.user)
  if (!payload?.access_token || !user) return null
  return {
    access_token: payload.access_token,
    refresh_token: payload.refresh_token || null,
    token_type: payload.token_type || 'bearer',
    expires_in: payload.expires_in,
    user,
  }
}

export function AuthProvider({ children }) {
  const [user, setUser] = useState(null)
  const [session, setSession] = useState(null)
  const [loading, setLoading] = useState(true)
  const [providers, setProviders] = useState({ local: true, google: false, registration_mode: 'invite_only' })

  useEffect(() => {
    const unsubscribe = onAuthSessionChange((nextSession) => {
      if (!nextSession) {
        setSession(null)
        setUser(null)
        return
      }
      const normalized = buildSession(nextSession)
      setSession(normalized)
      setUser(normalized?.user ?? null)
    })

    let active = true

    authProviders()
      .then((res) => {
        if (active && res?.data) {
          setProviders({
            local: Boolean(res.data.local),
            google: Boolean(res.data.google),
            registration_mode: res.data.registration_mode || 'invite_only',
          })
        }
      })
      .catch(() => {})

    const restoreSession = async () => {
      const stored = getStoredSession()
      if (!stored?.access_token) {
        if (active) setLoading(false)
        return
      }

      try {
        const res = await authMe(stored.access_token)
        const restored = buildSession({ ...stored, user: res.data?.user })
        if (restored) {
          setStoredSession(restored)
          if (active) {
            setSession(restored)
            setUser(restored.user)
          }
        } else {
          clearStoredSession()
        }
      } catch {
        const refreshed = await refreshStoredSession()
        const normalized = buildSession(refreshed)
        if (active) {
          setSession(normalized)
          setUser(normalized?.user ?? null)
        }
      } finally {
        if (active) setLoading(false)
      }
    }

    restoreSession()

    return () => {
      active = false
      unsubscribe()
    }
  }, [])

  const signIn = async (email, password) => {
    try {
      const res = await authLogin(email, password)
      const nextSession = buildSession(res.data)
      if (!nextSession) {
        return { data: { user: null, session: null }, error: { message: 'Invalid login response from server.' } }
      }
      setStoredSession(nextSession)
      setSession(nextSession)
      setUser(nextSession.user)
      return { data: { user: nextSession.user, session: nextSession }, error: null }
    } catch (err) {
      return { data: { user: null, session: null }, error: { message: formatApiError(err, 'Invalid email or password.') } }
    }
  }

  const signUp = async (email, password, displayName = undefined, inviteCode = undefined) => {
    try {
      const res = await authRegister(email, password, displayName, inviteCode)
      const nextSession = buildSession(res.data)
      if (nextSession) {
        setStoredSession(nextSession)
        setSession(nextSession)
        setUser(nextSession.user)
      }
      return {
        data: { user: nextSession?.user ?? null, session: nextSession },
        error: null,
      }
    } catch (err) {
      return {
        data: { user: null, session: null },
        error: { message: formatApiError(err, 'Registration failed.') },
      }
    }
  }

  const signInWithGoogle = async () => {
    if (!providers.google) {
      return {
        data: null,
        error: { message: 'Google sign-in is not configured on this local server. Please use email and password.' },
      }
    }
    return {
      data: null,
      error: { message: 'Google sign-in is optional and not yet enabled in local mode. Please use email and password.' },
    }
  }

  const signOut = async () => {
    const stored = getStoredSession()
    try {
      if (stored?.refresh_token) {
        await authLogout(stored.refresh_token)
      }
    } catch {}
    clearStoredSession()
    setSession(null)
    setUser(null)
    return { error: null }
  }

  // Admin status always comes strictly from the authoritative backend user record.
  const isAdmin = Boolean(user?.is_admin)

  return (
    <AuthContext.Provider value={{ user, session, loading, isAdmin, providers, signIn, signUp, signInWithGoogle, signOut }}>
      {children}
    </AuthContext.Provider>
  )
}

// eslint-disable-next-line react-refresh/only-export-components
export const useAuth = () => useContext(AuthContext)
