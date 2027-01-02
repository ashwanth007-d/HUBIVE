import { useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { motion, AnimatePresence } from 'framer-motion'
import { Helmet } from 'react-helmet-async'
import { Mail, Lock, KeyRound, AlertCircle, Loader } from 'lucide-react'
import { useAuth } from '../context/AuthContext'
import Logo from '../components/Logo'

export default function Login() {
  const [tab, setTab] = useState('login')
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [inviteCode, setInviteCode] = useState('')
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(false)
  const [successMsg, setSuccessMsg] = useState('')

  const { signIn, signUp, signInWithGoogle, providers } = useAuth()
  const inviteOnly = (providers?.registration_mode || 'invite_only') !== 'open'
  const navigate = useNavigate()

  const handleSubmit = async (e) => {
    e.preventDefault()
    if (loading) return
    setError('')
    setSuccessMsg('')
    setLoading(true)

    if (tab === 'login') {
      const { data, error } = await signIn(email, password)
      if (error) {
        setError(error.message)
      } else {
        navigate(data?.user?.is_admin ? '/admin' : '/dashboard')
      }
    } else {
      if (inviteOnly && !inviteCode.trim()) {
        setError('Registration is currently invite-only. Please enter a valid invitation code.')
        setLoading(false)
        return
      }
      const { data, error } = await signUp(email, password, undefined, inviteOnly ? inviteCode.trim() : undefined)
      if (error) {
        setError(error.message || 'Registration failed.')
      } else if (data?.session) {
        navigate(data?.user?.is_admin ? '/admin' : '/dashboard')
      } else {
        setSuccessMsg('Account created! Please check your email to confirm your account before signing in.')
        setTab('login')
        setPassword('')
        setInviteCode('')
      }
    }
    setLoading(false)
  }

  const handleGoogleSignIn = async () => {
    setError('')
    setSuccessMsg('')
    const res = await signInWithGoogle()
    if (res?.error?.message) {
      setError(res.error.message)
    }
  }

  return (
    <div className="min-h-screen bg-[#050505] text-gray-200 overflow-hidden relative selection:bg-purple-500/30 selection:text-white">
      <Helmet>
        <title>Sign In | Hubive</title>
        <meta name="description" content="Command the batch engine with a single sign-in. Access your Hubive workspace." />
      </Helmet>
      <div className="glow-orb-purple w-[32rem] h-44 left-1/2 -translate-x-1/2 top-0" />

      <motion.div
        initial={{ opacity: 0, y: 12 }}
        animate={{ opacity: 1, y: 0 }}
        className="relative w-full min-h-screen px-6 md:px-12 py-10 z-10"
      >
        <div className="grid grid-cols-1 xl:grid-cols-[1.25fr_0.75fr] gap-10 min-h-[calc(100vh-5rem)] max-w-7xl mx-auto">
          <section className="bg-white/5 border border-white/10 backdrop-blur-xl rounded-[36px] p-8 md:p-12 shadow-2xl flex flex-col justify-between">
            <div>
              <Logo size={48} caption="Production Engine Access" />

              <div className="mt-10 space-y-4 max-w-xl">
                <p className="text-[10px] uppercase tracking-[0.3em] text-gray-500">Welcome Back</p>
                <h2 className="text-4xl md:text-6xl font-semibold tracking-tight leading-[1.05] font-space text-white">
                  Command the batch engine with a single sign-in.
                </h2>
                <p className="text-sm text-gray-400">
                  Dispatch, monitor, and export in one workspace. Every production state is unified under your account.
                </p>
              </div>
            </div>

            <div className="mt-10 grid grid-cols-1 sm:grid-cols-3 gap-4">
              {[
                { label: 'Secure Access', desc: 'Email + password authentication.' },
                { label: 'Admin Routing', desc: 'Admins are redirected automatically.' },
                { label: 'Live Status', desc: 'Real-time batch visibility.' },
              ].map((item) => (
                <div key={item.label} className="relative rounded-2xl p-[1px] animate-gradient-bar shadow-[0_0_15px_rgba(168,85,247,0.15)] overflow-hidden">
                  <div className="bg-[#0c0c0c]/90 backdrop-blur-md rounded-2xl p-4 h-full flex flex-col justify-center">
                    <p className="text-sm font-semibold text-white">{item.label}</p>
                    <p className="text-xs text-gray-300 mt-1 font-medium truncate">{item.desc}</p>
                  </div>
                </div>
              ))}
            </div>

            <div className="mt-10 flex flex-wrap items-center gap-3 text-[10px] font-semibold uppercase tracking-[0.3em] text-gray-500">
              <span className="px-3 py-2 rounded-full border border-white/10 bg-white/5 backdrop-blur-sm">Single Workspace</span>
              <span className="px-3 py-2 rounded-full border border-white/10 bg-white/5 backdrop-blur-sm">Unified Output</span>
              <span className="px-3 py-2 rounded-full border border-white/10 bg-white/5 backdrop-blur-sm">Secure Sessions</span>
            </div>
          </section>

          <section className="bg-white/5 border border-white/10 backdrop-blur-xl rounded-[36px] p-8 md:p-10 shadow-2xl flex flex-col justify-center relative">
            <div className="flex rounded-2xl overflow-hidden border border-white/10 mb-8 bg-white/5 p-1 backdrop-blur-sm">
              {['login', 'register'].map((t) => (
                <button
                  key={t}
                  onClick={() => { setTab(t); setError(''); setSuccessMsg('') }}
                  className={`flex-1 py-3 text-[11px] font-semibold uppercase tracking-[0.2em] transition-all rounded-xl ${
                    tab === t ? 'bg-white/10 text-white shadow-md' : 'text-gray-500 hover:text-white hover:bg-white/5'
                  }`}
                >
                  {t === 'login' ? 'Sign In' : 'Register'}
                </button>
              ))}
            </div>

            <AnimatePresence mode="wait">
              {successMsg && (
                <motion.div
                  initial={{ opacity: 0, y: -6 }}
                  animate={{ opacity: 1, y: 0 }}
                  exit={{ opacity: 0 }}
                  className="mb-4 flex items-center gap-2 p-3 rounded-xl bg-green-500/10 border border-green-500/20 text-green-400 text-xs font-semibold"
                >
                  {successMsg}
                </motion.div>
              )}
              {error && (
                <motion.div
                  initial={{ opacity: 0, y: -6 }}
                  animate={{ opacity: 1, y: 0 }}
                  exit={{ opacity: 0 }}
                  className="mb-4 flex items-center gap-2 p-3 rounded-xl bg-red-500/10 border border-red-500/20 text-red-400 text-xs font-semibold"
                >
                  <span className="w-6 h-6 rounded-lg bg-red-500/20 flex items-center justify-center">
                    <AlertCircle className="w-3.5 h-3.5 text-red-400" />
                  </span>
                  {error}
                </motion.div>
              )}
            </AnimatePresence>

            <form onSubmit={handleSubmit} className="space-y-4">
              {tab === 'register' && inviteOnly && (
                <div className="p-3 rounded-xl bg-amber-500/10 border border-amber-500/20 text-amber-200 text-xs">
                  Registration is currently <strong>invite-only</strong>. Enter a valid single-use invitation code to create an account.
                </div>
              )}
              <div className="space-y-2">
                <label className="text-[10px] font-semibold uppercase tracking-[0.2em] text-gray-500">Email</label>
                <div className="relative">
                  <span className="absolute left-3 top-1/2 -translate-y-1/2 w-8 h-8 rounded-lg bg-white/5 border border-white/10 flex items-center justify-center">
                    <Mail className="w-3.5 h-3.5 text-gray-400" />
                  </span>
                  <input
                    type="email"
                    value={email}
                    onChange={(e) => setEmail(e.target.value)}
                    required
                    placeholder="you@example.com"
                    className="w-full pl-13 pr-4 py-3 rounded-xl bg-white/5 border border-white/10 text-white placeholder-gray-600 text-sm focus:outline-none focus:border-purple-500 focus:ring-1 focus:ring-purple-500 transition-colors"
                    style={{ paddingLeft: '3.25rem' }}
                  />
                </div>
              </div>
              <div className="space-y-2">
                <label className="text-[10px] font-semibold uppercase tracking-[0.2em] text-gray-500">Password</label>
                <div className="relative">
                  <span className="absolute left-3 top-1/2 -translate-y-1/2 w-8 h-8 rounded-lg bg-white/5 border border-white/10 flex items-center justify-center">
                    <Lock className="w-3.5 h-3.5 text-gray-400" />
                  </span>
                  <input
                    type="password"
                    value={password}
                    onChange={(e) => setPassword(e.target.value)}
                    required
                    placeholder="••••••••"
                    className="w-full pl-13 pr-4 py-3 rounded-xl bg-white/5 border border-white/10 text-white placeholder-gray-600 text-sm focus:outline-none focus:border-purple-500 focus:ring-1 focus:ring-purple-500 transition-colors"
                    style={{ paddingLeft: '3.25rem' }}
                  />
                </div>
              </div>
              {tab === 'register' && inviteOnly && (
                <div className="space-y-2">
                  <label className="text-[10px] font-semibold uppercase tracking-[0.2em] text-gray-500">Invitation Code</label>
                  <div className="relative">
                    <span className="absolute left-3 top-1/2 -translate-y-1/2 w-8 h-8 rounded-lg bg-white/5 border border-white/10 flex items-center justify-center">
                      <KeyRound className="w-3.5 h-3.5 text-gray-400" />
                    </span>
                    <input
                      type="text"
                      value={inviteCode}
                      onChange={(e) => setInviteCode(e.target.value)}
                      required
                      autoComplete="off"
                      placeholder="Enter your invitation code"
                      className="w-full pl-13 pr-4 py-3 rounded-xl bg-white/5 border border-white/10 text-white placeholder-gray-600 text-sm focus:outline-none focus:border-purple-500 focus:ring-1 focus:ring-purple-500 transition-colors"
                      style={{ paddingLeft: '3.25rem' }}
                    />
                  </div>
                </div>
              )}
              <button
                type="submit"
                disabled={loading}
                className="w-full py-4 mt-4 rounded-xl font-semibold uppercase tracking-[0.2em] text-[11px] bg-purple-600 text-white hover:bg-purple-500 active:scale-[0.98] transition-all disabled:opacity-60 flex items-center justify-center gap-2 btn-animated-border"
              >
                {loading ? <Loader className="w-4 h-4 animate-spin" /> : null}
                {loading ? 'Processing...' : tab === 'login' ? 'Enter Workspace' : 'Create Account'}
              </button>
            </form>

            <div className="flex items-center gap-3 my-6">
              <div className="flex-1 h-px bg-white/10" />
              <span className="text-[10px] uppercase tracking-[0.2em] text-gray-600 font-semibold">or</span>
              <div className="flex-1 h-px bg-white/10" />
            </div>

            <button
              type="button"
              onClick={handleGoogleSignIn}
              className="w-full py-3.5 rounded-xl font-semibold text-[11px] uppercase tracking-[0.2em] bg-white/5 border border-white/10 text-white hover:bg-white/10 active:scale-[0.98] transition-all flex items-center justify-center gap-2.5 btn-animated-border"
            >
              <svg viewBox="0 0 24 24" className="w-4 h-4 shrink-0" aria-hidden="true">
                <path fill="#4285F4" d="M22.56 12.25c0-.78-.07-1.53-.2-2.25H12v4.26h5.92c-.26 1.37-1.04 2.53-2.21 3.31v2.77h3.57c2.08-1.92 3.28-4.74 3.28-8.09z"/>
                <path fill="#34A853" d="M12 23c2.97 0 5.46-.98 7.28-2.66l-3.57-2.77c-.98.66-2.23 1.06-3.71 1.06-2.86 0-5.29-1.93-6.16-4.53H2.18v2.84C3.99 20.53 7.7 23 12 23z"/>
                <path fill="#FBBC05" d="M5.84 14.09c-.22-.66-.35-1.36-.35-2.09s.13-1.43.35-2.09V7.07H2.18C1.43 8.55 1 10.22 1 12s.43 3.45 1.18 4.93l3.66-2.84z"/>
                <path fill="#EA4335" d="M12 5.38c1.62 0 3.06.56 4.21 1.64l3.15-3.15C17.45 2.09 14.97 1 12 1 7.7 1 3.99 3.47 2.18 7.07l3.66 2.84c.87-2.6 3.3-4.53 6.16-4.53z"/>
              </svg>
              Continue with Google
            </button>

            <p className="text-center text-[10px] text-gray-500 mt-12">© 2026 Hubive Batch Engine</p>
          </section>
        </div>
      </motion.div>
    </div>
  )
}
