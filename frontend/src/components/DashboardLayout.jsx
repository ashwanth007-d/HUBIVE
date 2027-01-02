import { useEffect, useState } from 'react'
import { Outlet, NavLink, useNavigate } from 'react-router-dom'
import { Helmet } from 'react-helmet-async'
import { Rocket, CreditCard, LogOut, User, Clock, Film } from 'lucide-react'
import axios from 'axios'
import { useAuth } from '../context/AuthContext'
import { API_URL } from '../lib/api'
import Logo from './Logo'

const API = API_URL

const navItems = [
  { to: '/dashboard/generate', label: 'Generate', icon: Rocket },
  { to: '/dashboard/history', label: 'History', icon: Film },
  { to: '/dashboard/billing', label: 'Billing', icon: CreditCard },
]

export default function DashboardLayout() {
  const { user, session, signOut, isAdmin } = useAuth()
  const navigate = useNavigate()

  const [billingPlans, setBillingPlans] = useState([])
  const [billingCurrentPlan, setBillingCurrentPlan] = useState(null)
  const [billingLoading, setBillingLoading] = useState(true)
  const [razorpayConfigured, setRazorpayConfigured] = useState(false)
  const [detectedCurrency, setDetectedCurrency] = useState('INR')
  const [freeTrial, setFreeTrial] = useState({ trial_used: 0, trial_limit: 3, trial_remaining: 3, trial_exhausted: false, ever_purchased: false, eligible: true })
  const [dailyUsage, setDailyUsage] = useState({ used: 0, limit: 3, remaining: 3 })
  const [myVideos, setMyVideos] = useState([])
  const [videosLoading, setVideosLoading] = useState(true)
  const [videosError, setVideosError] = useState('')

  const authHeaders = () => ({
    Authorization: `Bearer ${session?.access_token}`,
    'X-Timezone-Offset': String(new Date().getTimezoneOffset()),
  })

  const loadBilling = async (silent = false) => {
    if (!session?.access_token) return
    if (!silent) setBillingLoading(true)
    try {
      const res = await axios.get(`${API}/api/billing/plans`, { headers: authHeaders() })
      setBillingPlans(res.data.plans || [])
      setBillingCurrentPlan(res.data.current_plan || null)
      setRazorpayConfigured(Boolean(res.data.razorpay_configured))
      if (res.data.trial_status) setFreeTrial(res.data.trial_status)
      if (res.data.detected_currency) setDetectedCurrency(res.data.detected_currency)
    } catch {}
    finally { if (!silent) setBillingLoading(false) }
  }

  const loadDailyUsage = async () => {
    if (!session?.access_token) return
    try {
      const res = await axios.get(`${API}/api/usage/today`, { headers: authHeaders() })
      setDailyUsage(res.data)
    } catch {}
  }

  const loadMyVideos = async () => {
    if (!session?.access_token) return
    setVideosLoading(true)
    setVideosError('')
    try {
      const res = await axios.get(`${API}/api/my-videos`, { headers: authHeaders() })
      setMyVideos(res.data.videos || [])
    } catch (err) {
      const detail = err.response?.data?.detail || err.response?.data?.error
      const message = detail || 'Failed to load history.'
      console.error('[History] Failed to load user videos:', {
        message,
        status: err.response?.status,
        data: err.response?.data,
      })
      setVideosError(message)
    } finally { setVideosLoading(false) }
  }

  useEffect(() => {
    if (!session?.access_token) return
    loadBilling()
    loadDailyUsage()
    loadMyVideos()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [session?.access_token])

  const handleSignOut = async () => {
    await signOut()
    navigate('/login')
  }

  const outletContext = {
    session, authHeaders, user, isAdmin,
    dailyUsage, loadDailyUsage,
    myVideos, videosLoading, videosError, loadMyVideos,
    billingPlans, billingCurrentPlan, billingLoading, razorpayConfigured,
    setBillingCurrentPlan, loadBilling, freeTrial,
    detectedCurrency,
  }

  return (
    <div className="min-h-screen relative overflow-clip selection:bg-purple-500/30 selection:text-white">
      <Helmet>
        <title>Dashboard | Hubive</title>
        <meta name="robots" content="noindex, nofollow" />
      </Helmet>
      <div className="glow-orb-purple w-[32rem] h-44 left-1/2 -translate-x-1/2 top-0" />
      <header className="sticky top-0 z-50 glass-header">
        <div className="max-w-7xl mx-auto px-6 h-16 flex items-center justify-between gap-6">
          <div className="shrink-0">
            <Logo size={36} caption="Batch Renderer" />
          </div>

          <nav className="hidden md:flex items-center gap-1">
            {navItems.map(({ to, label, icon: Icon }) => (
              <NavLink
                key={to}
                to={to}
                className={({ isActive }) =>
                  `flex items-center gap-2 px-4 py-2 rounded-full text-xs font-semibold transition-all ${
                    isActive
                      ? 'bg-white/10 text-white'
                      : 'text-gray-400 hover:text-white hover:bg-white/5 border border-transparent hover:border-white/10'
                  }`
                }
              >
                <Icon className="w-3.5 h-3.5" />
                {label}
              </NavLink>
            ))}
          </nav>

          <div className="flex items-center gap-3">
            <div className="hidden md:flex items-center gap-2 px-3 py-1.5 rounded-full bg-white/5 border border-white/10">
              <span className="w-6 h-6 rounded-lg bg-white/10 border border-white/20 flex items-center justify-center icon-tile">
                <User className="w-3 h-3 text-white" />
              </span>
              <span className="text-xs text-gray-400 font-semibold truncate max-w-40">{user?.email}</span>
            </div>
            <button
              onClick={handleSignOut}
              className="flex items-center gap-2 px-4 py-1.5 rounded-full border border-white/10 bg-white/5 text-xs font-bold text-gray-400 hover:text-white transition-all"
            >
              <span className="w-6 h-6 rounded-lg bg-white/10 border border-white/20 flex items-center justify-center icon-tile">
                <LogOut className="w-3 h-3 text-white" />
              </span>
              <span className="hidden sm:inline">Sign Out</span>
            </button>
          </div>
        </div>

        <div className="md:hidden border-t border-white/10 flex">
          {navItems.map(({ to, label, icon: Icon }) => (
            <NavLink
              key={to}
              to={to}
              className={({ isActive }) =>
                `flex-1 flex items-center justify-center gap-1.5 py-2.5 text-[10px] font-semibold uppercase tracking-[0.15em] transition-all ${
                  isActive
                    ? 'text-white border-b-2 border-white'
                    : 'text-gray-400'
                }`
              }
            >
              <Icon className="w-3.5 h-3.5" />
              {label}
            </NavLink>
          ))}
        </div>
      </header>

      <div className="max-w-7xl mx-auto px-6 py-10">
        <Outlet context={outletContext} />
      </div>

      <footer className="max-w-7xl mx-auto px-6 pb-10 mt-6 flex flex-wrap justify-between items-center gap-6">
        <p className="text-[10px] text-gray-400">© 2026 Hubive. All rights reserved.</p>
        <div className="inline-flex items-center gap-2 px-3 py-1.5 bg-white/5 border border-white/10 rounded-lg text-[9px] font-bold text-gray-400">
          <span className="w-5 h-5 rounded-md bg-white/10 border border-white/20 flex items-center justify-center icon-tile">
            <Clock className="w-3 h-3 text-white" />
          </span>
          <span>UPTIME: 142H 08M</span>
        </div>
      </footer>
    </div>
  )
}
