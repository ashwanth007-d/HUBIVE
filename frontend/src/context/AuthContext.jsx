import { createContext, useContext, useEffect, useState } from 'react'
import { supabase } from '../lib/supabase'
import { API_URL } from '../lib/api'
// import { postYoutubeConnect } from '../lib/api' // YouTube OAuth disabled

const AuthContext = createContext(null)

const ADMIN_EMAILS = (import.meta.env.VITE_ADMIN_EMAILS || import.meta.env.VITE_ADMIN_EMAIL || '')
  .split(',').map(e => e.trim().toLowerCase()).filter(Boolean)
const GOOGLE_SCOPES = 'openid email profile'
// YouTube OAuth disabled
// const YOUTUBE_SCOPES = 'https://www.googleapis.com/auth/youtube.upload https://www.googleapis.com/auth/youtube.readonly'
const DEFAULT_GOOGLE_SCOPES = GOOGLE_SCOPES

export function AuthProvider({ children }) {
  const [user, setUser] = useState(null)
  const [session, setSession] = useState(null)
  const [loading, setLoading] = useState(true)
  // const lastProviderTokenRef = useRef('') // only used by the disabled YouTube connect effect

  useEffect(() => {
    supabase.auth.getSession().then(({ data: { session } }) => {
      setSession(session)
      setUser(session?.user ?? null)
      setLoading(false)
    })

    const { data: { subscription } } = supabase.auth.onAuthStateChange((_event, session) => {
      setSession(session)
      setUser(session?.user ?? null)
    })

    return () => subscription.unsubscribe()
  }, [])

  const signIn = (email, password) =>
    supabase.auth.signInWithPassword({ email, password })

  const signUp = async (email, password) => {
    const res = await fetch(`${API_URL}/api/auth/signup`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ email, password }),
    })
    const data = await res.json()
    if (!res.ok) return { error: { message: data.detail || 'Signup failed' } }
    return { error: null }
  }

  const signInWithGoogle = (options = {}) => {
    const redirectUrl = import.meta.env.VITE_SITE_URL || window.location.origin
    const redirectTo = options.redirectTo || redirectUrl
    const scopes = options.scopes || DEFAULT_GOOGLE_SCOPES
    const prompt = options.prompt || 'consent select_account'


    return supabase.auth.signInWithOAuth({
      provider: 'google',
      options: {
        redirectTo,
        scopes,
        queryParams: {
          access_type: 'offline',
          prompt,
        },
      },
    })
  }

  const signOut = () => supabase.auth.signOut()

  const isAdmin = ADMIN_EMAILS.includes((user?.email || '').toLowerCase()) || !!(user?.user_metadata?.is_admin)

  // YouTube OAuth connect flow disabled
  // useEffect(() => {
  //   const provider = session?.user?.app_metadata?.provider
  //   const providerToken = session?.provider_token
  //   if (provider !== 'google' || !providerToken) return
  //   if (lastProviderTokenRef.current === providerToken) return

  //   const refreshToken = session?.provider_refresh_token
  //   const authHeader = session?.access_token ? { Authorization: `Bearer ${session.access_token}` } : null
  //   if (!authHeader) return

  //   lastProviderTokenRef.current = providerToken
  //   postYoutubeConnect(
  //     {
  //       access_token: providerToken,
  //       refresh_token: refreshToken || null,
  //       expires_in: 3300,
  //     },
  //     authHeader,
  //   ).catch(() => {})
  // }, [session?.provider_token, session?.provider_refresh_token, session?.access_token, session?.user?.app_metadata?.provider])

  return (
    <AuthContext.Provider value={{ user, session, loading, isAdmin, signIn, signUp, signInWithGoogle, signOut }}>
      {children}
    </AuthContext.Provider>
  )
}

// eslint-disable-next-line react-refresh/only-export-components
export const useAuth = () => useContext(AuthContext)
