import { useEffect, useState, useMemo, useRef } from 'react'
import { motion, AnimatePresence } from 'framer-motion'
import { Helmet } from 'react-helmet-async'
import axios from 'axios'
import {
  Rocket, Users, Clapperboard, CheckCircle, XCircle, Clock,
  Loader, LogOut, RefreshCw, Wallet, Leaf, Ghost, Shield,
  LayoutDashboard, Film, Briefcase, AlertCircle,
  Search, ChevronLeft, ChevronRight, Download, Play,
  IndianRupee, TrendingUp, CreditCard, BadgeCheck,
  Ban, ShieldOff, UserPlus, X, Calendar,
  Copy, Sparkles,
  // UploadCloud, Link2 were only used by the YouTube upload panel (disabled)
} from 'lucide-react'
import { useAuth } from '../context/AuthContext'
import { useNavigate } from 'react-router-dom'
import Logo from '../components/Logo'
import {
  API_URL,
  getVideoPresignedUrl,
} from '../lib/api'
// YouTube OAuth disabled
// import {
//   generateYoutubeMetadata,
//   getYoutubeConnectStatus,
//   getYoutubeStatus,
//   uploadYoutubeVideo,
// } from '../lib/api'
import VideoPreviewModal from '../components/VideoPreviewModal'

const API = API_URL

// --- Animation Variants ---
const staggerContainer = {
  initial: {},
  whileInView: {
    transition: {
      staggerChildren: 0.15
    }
  }
}

const staggerItem = {
  initial: { opacity: 0, y: 20 },
  whileInView: { opacity: 1, y: 0, transition: { duration: 0.5, ease: "easeOut" } }
}

// ─── Niche config ─────────────────────────────────────────────────────────────
const nicheConfig = {
  money: {
    Icon: Wallet,
    bg: 'bg-white/5 border border-white/10', text: 'text-indigo-500',
    bar: 'bg-purple-600',
    badge: 'bg-white/5 text-white border-white/10',
    topBar: 'bg-purple-600',
    label: 'Money',
  },
  healthy_foods: {
    Icon: Leaf,
    bg: 'bg-white/5 border border-white/10', text: 'text-indigo-500',
    bar: 'bg-purple-600',
    badge: 'bg-white/5 text-white border-white/10',
    topBar: 'bg-purple-600',
    label: 'Healthy Foods',
  },
  creepy_story_telling: {
    Icon: Ghost,
    bg: 'bg-white/5 border border-white/10', text: 'text-indigo-500',
    bar: 'bg-purple-600',
    badge: 'bg-white/5 text-white border-white/10',
    topBar: 'bg-purple-600',
    label: 'Creepy Stories',
  },
  /*
  custom: {
    Icon: Sparkles,
    bg: 'bg-white/5 border border-white/10', text: 'text-indigo-500',
    bar: 'bg-purple-600',
    badge: 'bg-white/5 text-white border-white/10',
    topBar: 'bg-purple-600',
    label: 'Custom Niche',
  },
  */
}
const defaultNiche = {
  Icon: Clapperboard,
  bg: 'bg-white/5 border border-white/10', text: 'text-white',
  bar: 'bg-purple-600',
  badge: 'bg-white/5 text-white border-white/10',
  topBar: 'bg-purple-600',
  label: 'Other',
}
const getNiche = (n) => nicheConfig[n] || defaultNiche

// ─── Status config ────────────────────────────────────────────────────────────
const statusConfig = {
  done:       { label: 'Done',       dot: 'bg-purple-600', rail: 'bg-purple-600', badge: 'bg-white/5 text-white border-white/10' },
  ready:      { label: 'Ready',      dot: 'bg-purple-600', rail: 'bg-purple-600', badge: 'bg-white/5 text-white border-white/10' },
  processing: { label: 'Processing', dot: 'bg-gray-400', rail: 'bg-gray-400', badge: 'bg-white/5 text-gray-400 border-white/10' },
  failed:     { label: 'Failed',     dot: 'bg-gray-300', rail: 'bg-gray-300', badge: 'bg-white/5 text-gray-400 border-white/10' },
  cancelled:  { label: 'Cancelled',  dot: 'bg-red-500', rail: 'bg-red-500', badge: 'bg-white/5 text-red-500 border-red-500/20' },
  idle:       { label: 'Idle',       dot: 'bg-gray-200', rail: 'bg-gray-200', badge: 'bg-white/5 text-gray-400 border-white/10' },
}
const getStatus = (job) => {
  const s = typeof job === 'string' ? job : job?.status
  if (s === 'failed' && typeof job !== 'string' && job?.error?.toLowerCase().includes('cancelled')) {
    return statusConfig.cancelled
  }
  return statusConfig[s] || statusConfig.idle
}
const cardStagger = {
  hidden: { opacity: 1 },
  show: { opacity: 1, transition: { staggerChildren: 0.06 } },
}
const cardFade = {
  hidden: { opacity: 0, y: 10 },
  show: { opacity: 1, y: 0, transition: { duration: 0.28, ease: 'easeOut' } },
}

const PAGE_SIZE = 25

const PLAN_OPTIONS = [
  { id: '1_week',    name: 'Weekly',   label: '7 days',  price: '₹899'   },
  { id: '1_month',  name: 'Monthly',  label: '30 days', price: '₹2,999' },
  { id: '3_months', name: '3 Months', label: '90 days', price: '₹7,999' },
  { id: 'priority', name: 'Priority', label: '30 days', price: '₹3,499' },
]

function fmtAmount(amount, currency) {
  if (currency === 'USD') return `$${(amount / 100).toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`
  return `₹${(amount / 100).toLocaleString('en-IN')}`
}

const navItems = [
  { id: 'overview',     label: 'Overview',   icon: LayoutDashboard },
  { id: 'generate',     label: 'Generate',   icon: Rocket          },
  { id: 'history',      label: 'History',    icon: Film            },
  { id: 'payouts',      label: 'Payouts',    icon: IndianRupee     },
  { id: 'users',        label: 'Users',      icon: Users           },
  { id: 'jobs',         label: 'Jobs',       icon: Briefcase       },
]

const Niches = [
  { id: 'money',               title: 'Money & Wealth',  desc: 'Finance hacks, wealth engineering, and the millionaire mindset.', icon: Wallet },
  { id: 'healthy_foods',       title: 'Healthy Foods',   desc: 'Nutrition alchemy, longevity recipes, and wellness transformations.', icon: Leaf  },
  { id: 'creepy_story_telling', title: 'Creepy Stories', desc: 'Urban legends, deep-web mysteries, and psychological horror.', icon: Ghost },
  // { id: 'custom',              title: 'Custom',          desc: 'Generate a video based on your exact ideas and prompt.', icon: Sparkles },
]

const Languages = [
  { id: 'en', label: 'English', num: '1' },
  { id: 'ta', label: 'Tamil',   num: '2' },
  { id: 'hi', label: 'Hindi',   num: '3' },
]

// ─── Stat Card ────────────────────────────────────────────────────────────────
function StatCard({ label, value, icon: Icon, iconCls, leftBorder }) {
  return (
    <motion.div
      variants={cardFade}
      whileHover={{ y: -2 }}
      transition={{ type: 'spring', stiffness: 400, damping: 22 }}
      className={`bg-white/5 rounded-2xl p-5 border border-white/10 shadow-[0_1px_0_rgba(17,17,17,0.05)] hover:shadow-[0_10px_18px_rgba(17,17,17,0.08)] transition-shadow border-l-4 ${leftBorder}`}
    >
      <div className={`w-9 h-9 rounded-xl bg-white/5 border border-white/10 icon-tile ${iconCls} flex items-center justify-center mb-4`}>
        <Icon className="w-4 h-4" />
      </div>
      <p className="text-[30px] font-semibold text-white leading-none tabular-nums font-space">{value ?? '–'}</p>
      <p className="text-[11px] font-semibold text-gray-400 uppercase tracking-[0.18em] mt-2">{label}</p>
    </motion.div>
  )
}

// ─── Search input ─────────────────────────────────────────────────────────────
function SearchBox({ value, onChange, placeholder }) {
  return (
    <div className="relative">
      <div className="absolute left-2.5 top-1/2 -translate-y-1/2 w-7 h-7 rounded-lg bg-white/5 border border-white/10 flex items-center justify-center pointer-events-none icon-tile">
        <Search className="w-3.5 h-3.5 text-white" />
      </div>
      <input
        value={value}
        onChange={e => onChange(e.target.value)}
        placeholder={placeholder}
        className="w-full pl-11 pr-4 py-2.5 text-sm bg-white/5 border border-white/10 rounded-xl text-white focus:outline-none focus:bg-[#0c0c0c] focus:border-white/20 focus:ring-2 focus:ring-purple-500/30 transition-all placeholder:text-gray-400"
      />
    </div>
  )
}

// ─── Segmented filter button ─────────────────────────────────────────────────
function FilterBtn({ label, active, onClick }) {
  return (
    <button
      onClick={onClick}
      className={`px-3 py-1.5 rounded-full text-[11px] font-semibold transition-all border ${
        active
          ? 'bg-purple-600 text-white btn-animated-border border-white/20 shadow-[0_8px_16px_rgba(17,17,17,0.12)]'
          : 'border-transparent text-gray-400 hover:text-white hover:border-white/10 hover:bg-white/10'
      }`}
    >
      {label}
    </button>
  )
}

// ─── Pagination ───────────────────────────────────────────────────────────────
function Pagination({ page, total, onChange }) {
  const pages = Math.ceil(total / PAGE_SIZE)
  if (pages <= 1) return null

  const start = Math.max(1, Math.min(page - 2, pages - 4))
  const nums = Array.from({ length: Math.min(5, pages) }, (_, i) => start + i)

  return (
    <div className="flex items-center justify-between px-6 py-3.5 border-t border-white/10 bg-white/5">
      <p className="text-[11px] text-gray-400 font-medium">
        {(page - 1) * PAGE_SIZE + 1}–{Math.min(page * PAGE_SIZE, total)} of {total}
      </p>
      <div className="flex items-center gap-1">
        <PagBtn onClick={() => onChange(page - 1)} disabled={page === 1}>
          <span className="w-5 h-5 rounded-md bg-white/5 border border-white/10 flex items-center justify-center icon-tile">
            <ChevronLeft className="w-3 h-3 text-white" />
          </span>
        </PagBtn>
        {nums.map(n => (
          <PagBtn key={n} onClick={() => onChange(n)} active={n === page}>{n}</PagBtn>
        ))}
        <PagBtn onClick={() => onChange(page + 1)} disabled={page === pages}>
          <span className="w-5 h-5 rounded-md bg-white/5 border border-white/10 flex items-center justify-center icon-tile">
            <ChevronRight className="w-3 h-3 text-white" />
          </span>
        </PagBtn>
      </div>
    </div>
  )
}
function PagBtn({ children, onClick, disabled, active }) {
  return (
    <button
      onClick={onClick}
      disabled={disabled}
      className={`w-7 h-7 flex items-center justify-center rounded-lg text-xs font-bold transition-colors ${
        active ? 'bg-purple-600 text-white btn-animated-border' :
        disabled ? 'text-gray-300 cursor-not-allowed' :
        'text-gray-400 hover:bg-white/10'
      }`}
    >
      {children}
    </button>
  )
}

// ─── Empty state ──────────────────────────────────────────────────────────────
function Empty({ icon: Icon, msg }) {
  return (
    <div className="bg-white/5 rounded-2xl border border-white/10 p-16 text-center shadow-[0_1px_0_rgba(17,17,17,0.04)]">
      <div className="w-12 h-12 rounded-2xl bg-white/5 border border-white/10 flex items-center justify-center mx-auto mb-4 icon-tile">
        <Icon className="w-6 h-6 text-white" />
      </div>
      <p className="text-sm text-gray-400 font-medium">{msg}</p>
    </div>
  )
}

// ─── Skeleton ─────────────────────────────────────────────────────────────────
function Skeleton() {
  return (
    <div className="space-y-6 animate-pulse">
      <div className="grid grid-cols-2 md:grid-cols-3 xl:grid-cols-6 gap-3">
        {Array.from({ length: 6 }).map((_, i) => (
          <div key={i} className="bg-white/5 rounded-2xl p-5 border border-white/10 h-28">
            <div className="w-9 h-9 rounded-xl bg-white/5 border border-white/10 mb-4" />
            <div className="h-7 w-14 bg-white/10 rounded-lg mb-2" />
            <div className="h-2.5 w-16 bg-white/10 rounded" />
          </div>
        ))}
      </div>
      <div className="bg-white/5 rounded-2xl border border-white/10 p-6 h-72 space-y-4">
        <div className="h-5 w-40 bg-white/10 rounded-lg" />
        {Array.from({ length: 4 }).map((_, i) => (
          <div key={i} className="h-11 bg-white/5 rounded-xl" />
        ))}
      </div>
    </div>
  )
}

// ─── Main ─────────────────────────────────────────────────────────────────────
export default function AdminDashboard() {
  const [data, setData]               = useState(null)
  const [loading, setLoading]         = useState(true)
  const [error, setError]             = useState('')
  const [refreshing, setRefreshing]   = useState(false)
  const [activeTab, setActiveTab]     = useState('overview')

  // generate tab state
  const [genStep, setGenStep]         = useState(1)
  const [genNiche, setGenNiche]       = useState(null)
  const [genLanguage, setGenLanguage] = useState(Languages[0])
  const [genTopic, setGenTopic]       = useState('')
  const [genCustom, setGenCustom]     = useState('')
  const [genCustomNicheName, setGenCustomNicheName] = useState('')
  const [genTopics, setGenTopics]     = useState([])
  const [genTopicsLoading, setGenTopicsLoading] = useState(false)
  const [genStatus, setGenStatus]     = useState('idle')
  const [genProgress, setGenProgress] = useState(0)
  const [genDownload, setGenDownload] = useState('')
  const [genTitle, setGenTitle] = useState('')
  const [genDescription, setGenDescription] = useState('')
  const [genError, setGenError]       = useState(null)
  const [genJobId, setGenJobId]       = useState(null)
  const [genCancelPending, setGenCancelPending] = useState(false)
  const [genCancelError, setGenCancelError] = useState(null)
  const [showAllGenTopics, setShowAllGenTopics] = useState(false)
  // YouTube OAuth / upload approval panel disabled
  // const [approvalOpen, setApprovalOpen] = useState(false)
  // const [approvalJobId, setApprovalJobId] = useState(null)
  // const [metadata, setMetadata] = useState(null)
  // const [metadataLoading, setMetadataLoading] = useState(false)
  // const [metadataError, setMetadataError] = useState('')
  // const [uploadStatus, setUploadStatus] = useState('')
  // const [uploadUrl, setUploadUrl] = useState('')
  // const [uploadError, setUploadError] = useState('')
  // const [uploadPending, setUploadPending] = useState(false)
  // const [youtubeAuth, setYoutubeAuth] = useState({ connected: false, configured: false, channel_id: '', channel_title: '' })
  const pollRef = useRef(null)
  const pollFailureCountRef = useRef(0)
  const genJobIdRef = useRef(null)
  const lastCompletedJobIdRef = useRef(null)

  // filters
  const [jobQ, setJobQ]               = useState('')
  const [jobStatus, setJobStatus]     = useState('all')
  const [jobNiche, setJobNiche]       = useState('all')
  const [jobPage, setJobPage]         = useState(1)
  const [userQ, setUserQ]             = useState('')
  // history owner filter: 'all' or 'mine' (admin's own videos)
  const [historyOwnerFilter, setHistoryOwnerFilter] = useState('all')

  const [bannedIPs, setBannedIPs]       = useState([])
  const [banLoading, setBanLoading]     = useState(null) // ip string being processed
  const [banError, setBanError]         = useState('')

  // manage admins modal
  const [adminOpen, setAdminOpen]           = useState(false)
  const [adminEmailInput, setAdminEmailInput] = useState('')
  const [adminAddLoading, setAdminAddLoading] = useState(false)
  const [adminAddError, setAdminAddError]   = useState('')
  const [adminAddSuccess, setAdminAddSuccess] = useState('')
  const [adminRevokeLoading, setAdminRevokeLoading] = useState(null) // user_id being revoked
  const [adminRevokeError, setAdminRevokeError]   = useState('')
  const [adminRevokeSuccess, setAdminRevokeSuccess] = useState('')

  // assign plan modal
  const [assignOpen, setAssignOpen]         = useState(false)
  const [assignUserId, setAssignUserId]     = useState('')
  const [assignUserQ, setAssignUserQ]       = useState('')
  const [assignPlanId, setAssignPlanId]     = useState('1_month')
  const [assignDays, setAssignDays]         = useState('')
  const [assignLoading, setAssignLoading]   = useState(false)
  const [assignError, setAssignError]       = useState('')
  const [assignSuccess, setAssignSuccess]   = useState('')
  const [cancellingSystemJobId, setCancellingSystemJobId] = useState(null)

  const { session, signOut } = useAuth() // signInWithGoogle no longer used here (YouTube OAuth disabled)
  const navigate = useNavigate()
  const [downloadingJobId, setDownloadingJobId] = useState(null)

  // ── Preview state ──
  const [adminPreviewOpen, setAdminPreviewOpen]   = useState(false)
  const [previewingJobId, setPreviewingJobId]     = useState(null)
  const [adminPreviewData, setAdminPreviewData]   = useState(null)   // { url, job }

  const headers = () => ({ Authorization: `Bearer ${session?.access_token}` })

  // YouTube OAuth connect / metadata / upload flow disabled
  // const loadYoutubeAuthStatus = async () => {
  //   try {
  //     const res = await getYoutubeConnectStatus(headers())
  //     setYoutubeAuth({
  //       connected: Boolean(res.data?.connected),
  //       configured: Boolean(res.data?.configured),
  //       channel_id: res.data?.channel_id || '',
  //       channel_title: res.data?.channel_title || '',
  //     })
  //   } catch {
  //     setYoutubeAuth({ connected: false, configured: false, channel_id: '', channel_title: '' })
  //   }
  // }

  // const refreshYoutubeStatus = async (jobId) => {
  //   if (!jobId) return
  //   try {
  //     const res = await getYoutubeStatus(jobId, headers())
  //     setUploadStatus(res.data?.youtube_status || '')
  //     setUploadUrl(res.data?.youtube_url || '')
  //     setUploadError(res.data?.youtube_error || '')
  //   } catch {}
  // }

  // const openApprovalPrompt = async (jobId) => {
  //   if (!jobId) return
  //   setApprovalJobId(jobId)
  //   setApprovalOpen(true)
  //   setMetadata(null)
  //   setMetadataError('')
  //   setUploadError('')
  //   setUploadUrl('')
  //   setUploadStatus('')
  //   setMetadataLoading(true)
  //   try {
  //     const res = await generateYoutubeMetadata(jobId, headers())
  //     setMetadata(res.data?.metadata || null)
  //     if (res.data?.youtube_status) setUploadStatus(res.data.youtube_status)
  //     await refreshYoutubeStatus(jobId)
  //   } catch (err) {
  //     const msg = err.response?.data?.detail || err.response?.data?.error || 'Metadata generation failed.'
  //     setMetadataError(msg)
  //   } finally {
  //     setMetadataLoading(false)
  //   }
  // }

  // const handleYoutubeUpload = async () => {
  //   if (!approvalJobId || uploadPending) return
  //   if (!youtubeAuth.connected) {
  //     setUploadError('Connect your YouTube channel to continue.')
  //     return
  //   }
  //   setUploadPending(true)
  //   setUploadError('')
  //   try {
  //     const res = await uploadYoutubeVideo(approvalJobId, headers())
  //     setUploadStatus(res.data?.youtube_status || 'uploaded')
  //     setUploadUrl(res.data?.youtube_url || '')
  //     fetchData(true)
  //   } catch (err) {
  //     const msg = err.response?.data?.detail || err.response?.data?.error || 'YouTube upload failed.'
  //     setUploadError(msg)
  //     await refreshYoutubeStatus(approvalJobId)
  //   } finally {
  //     setUploadPending(false)
  //   }
  // }

  // const handleConnectYoutube = async () => {
  //   await signInWithGoogle({
  //     prompt: 'consent select_account',
  //     redirectTo: window.location.href,
  //   })
  // }

  const clearStatusPoll = () => {
    if (pollRef.current) {
      clearInterval(pollRef.current)
      pollRef.current = null
    }
    pollFailureCountRef.current = 0
  }

  const resetAdminGenerationState = () => {
    clearStatusPoll()
    setGenError(null)
    setGenDownload('')
    setGenTitle('')
    setGenDescription('')
    setGenStatus('idle')
    setGenStep(1)
    setGenCancelError(null)
    setGenProgress(0)
    setGenJobId(null)
    genJobIdRef.current = null
    setGenCancelPending(false)
    setGenCancelError(null)
    // YouTube OAuth disabled
    // setApprovalOpen(false)
    // setApprovalJobId(null)
    // setMetadata(null)
    // setMetadataError('')
    // setUploadStatus('')
    // setUploadUrl('')
    // setUploadError('')
    // setUploadPending(false)
    lastCompletedJobIdRef.current = null
  }

  const fetchData = async (silent = false) => {
    silent ? setRefreshing(true) : setLoading(true)
    setError('')
    try {
      const res = await axios.get(`${API}/api/admin/overview?t=${Date.now()}`, { headers: headers() })
      setData(res.data)
    } catch (e) {
      const message = e.response?.data?.detail || 'Failed to load admin data.'
      console.error('[Admin] Failed to load overview data:', {
        message,
        status: e.response?.status,
        data: e.response?.data,
      })
      setError(message)
    } finally {
      setLoading(false)
      setRefreshing(false)
    }
  }

  const fetchBannedIPs = async () => {
    try {
      const res = await axios.get(`${API}/api/admin/banned-ips`, { headers: headers() })
      setBannedIPs(res.data.banned_ips || [])
    } catch {}
  }

  const handleBanIP = async (ip, reason = '') => {
    if (!ip || ip === 'unknown') return
    setBanError('')
    setBanLoading(ip)
    try {
      await axios.post(`${API}/api/admin/ban-ip`, { ip, reason }, { headers: headers() })
      await Promise.all([fetchBannedIPs(), fetchData(true)])
    } catch (e) {
      setBanError(e.response?.data?.detail || 'Failed to ban IP.')
    } finally {
      setBanLoading(null)
    }
  }

  const handleUnbanIP = async (ip) => {
    setBanError('')
    setBanLoading(ip)
    try {
      await axios.delete(`${API}/api/admin/ban-ip/${encodeURIComponent(ip)}`, { headers: headers() })
      await Promise.all([fetchBannedIPs(), fetchData(true)])
    } catch (e) {
      setBanError(e.response?.data?.detail || 'Failed to unban IP.')
    } finally {
      setBanLoading(null)
    }
  }

  const handleAddAdmin = async () => {
    const email = adminEmailInput.trim()
    if (!email) return
    setAdminAddLoading(true); setAdminAddError(''); setAdminAddSuccess('')
    try {
      const res = await axios.post(`${API}/api/admin/add-admin`, { email }, { headers: headers() })
      setAdminAddSuccess(res.data.message)
      setAdminEmailInput('')
      fetchData(true)
    } catch (e) {
      setAdminAddError(e.response?.data?.detail || 'Failed to add admin.')
    } finally {
      setAdminAddLoading(false)
    }
  }

  const handleRevokeAdmin = async (userId) => {
    setAdminRevokeLoading(userId)
    setAdminRevokeError('')
    setAdminRevokeSuccess('')
    try {
      await axios.delete(`${API}/api/admin/remove-admin/${userId}`, { headers: headers() })
      setAdminRevokeSuccess('Admin access revoked.')
      fetchData(true)
    } catch (e) {
      setAdminRevokeError(e.response?.data?.detail || 'Failed to revoke admin.')
    } finally {
      setAdminRevokeLoading(null)
    }
  }

  const handleCancelSystemJob = async (jobId) => {
    if (cancellingSystemJobId) return
    setCancellingSystemJobId(jobId)
    try {
      await axios.post(`${API}/api/cancel/job/${jobId}`, {}, { headers: headers() })
      setData(prev => {
        if (!prev) return prev
        return {
          ...prev,
          jobs: prev.jobs.map(j => j.id === jobId ? { ...j, status: 'cancelled' } : j)
        }
      })
      fetchData(true)
    } catch (err) {
      alert(err.response?.data?.detail || 'Failed to cancel job')
    } finally {
      setCancellingSystemJobId(null)
    }
  }

  const handleAssignPlan = async () => {
    if (!assignUserId || !assignPlanId) return
    setAssignLoading(true); setAssignError(''); setAssignSuccess('')
    try {
      const res = await axios.post(
        `${API}/api/admin/assign-plan`,
        { user_id: assignUserId, plan_id: assignPlanId, duration_days: assignDays ? parseInt(assignDays) : null },
        { headers: headers() }
      )
      setAssignSuccess(`${res.data.plan} assigned to ${res.data.user_email} — expires ${new Date(res.data.expires_at).toLocaleDateString('en-IN', { day: 'numeric', month: 'short', year: 'numeric' })}`)
      fetchData(true)
    } catch (e) {
      setAssignError(e.response?.data?.detail || 'Failed to assign plan.')
    } finally {
      setAssignLoading(false)
    }
  }

  // eslint-disable-next-line react-hooks/exhaustive-deps
  useEffect(() => { fetchData() }, [])

  // YouTube OAuth disabled
  // useEffect(() => {
  //   loadYoutubeAuthStatus()
  //   const handleFocus = () => loadYoutubeAuthStatus()
  //   window.addEventListener('focus', handleFocus)
  //   return () => window.removeEventListener('focus', handleFocus)
  //   // eslint-disable-next-line react-hooks/exhaustive-deps
  // }, [])

  useEffect(() => {
    if (activeTab === 'users') fetchBannedIPs()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [activeTab])

  useEffect(() => {
    setGenTopic(''); setGenCustom(''); setGenCustomNicheName(''); setShowAllGenTopics(false); 
    setGenLanguage(Languages[0])
    if (!genNiche) {
      setGenTopics([])
      return
    }
    setGenTopicsLoading(true)
    axios.get(`${API}/api/templates/${genNiche.id}`)
      .then(res => setGenTopics(res.data.templates || []))
      .catch(() => setGenTopics([]))
      .finally(() => setGenTopicsLoading(false))
  }, [genNiche?.id])

  const resolveAdminDownloadUrl = async (jobId) => {
    try {
      const res = await getVideoPresignedUrl(jobId, headers())
      return res.data?.url || ''
    } catch {}
    return ''
  }

  // ── History-table preview handler ──
  const handleAdminPreview = async (job) => {
    if (!job?.id || previewingJobId) return
    setPreviewingJobId(job.id)
    setAdminPreviewOpen(true)
    setAdminPreviewData(null)
    try {
      const res = await getVideoPresignedUrl(job.id, headers())
      const url = res.data?.url
      if (!url) throw new Error('Missing URL')
      setAdminPreviewData({ url, job })
    } catch (err) {
      console.error('Preview failed', err)
      setAdminPreviewOpen(false)
    } finally {
      setPreviewingJobId(null)
    }
  }

  const closeAdminPreview = () => {
    setAdminPreviewOpen(false)
    setAdminPreviewData(null)
  }

  const startAdminGeneration = async () => {
    clearStatusPoll()
    setGenStatus('generating'); setGenStep(3); setGenProgress(5); setGenError(null)
    setGenCancelError(null)
    setGenJobId(null)
    genJobIdRef.current = null
    const finalTopic = genCustom.trim() || genTopic || ""
    try {
      const generateRes = await axios.post(`${API}/api/generate`, { niche: genNiche.id, template: finalTopic, language: genLanguage.id, custom_niche_name: genCustomNicheName }, { headers: headers() })
      if (generateRes.data?.status === 'complete') {
        setGenProgress(100)
        if (generateRes.data?.job_id) {
          const url = await resolveAdminDownloadUrl(generateRes.data.job_id)
          if (url) setGenDownload(url)
          setGenTitle(generateRes.data.title || '')
          setGenDescription(generateRes.data.description || '')
          lastCompletedJobIdRef.current = generateRes.data.job_id
          // openApprovalPrompt(generateRes.data.job_id) // YouTube OAuth disabled
        } else if (generateRes.data?.url) {
          setGenDownload(generateRes.data.url)
          setGenTitle(generateRes.data.title || '')
          setGenDescription(generateRes.data.description || '')
        }
        setGenStatus('complete')
        setGenStep(4)
        fetchData(true)
        return
      }

      const jobId = generateRes.data.job_id
      if (!jobId) {
        setGenError('Failed to start production: no job id was returned.')
        setGenStatus('error')
        return
      }
      setGenJobId(jobId)
      genJobIdRef.current = jobId
      let emptyReadyAttempts = 0
      pollRef.current = setInterval(async () => {
        try {
          const res = await axios.get(`${API}/api/status/job/${jobId}`, { headers: headers() })
          const d = res.data
          pollFailureCountRef.current = 0
          if (d.status === 'cancelled') {
            clearStatusPoll(); setGenProgress(d.progress || genProgress); setGenError(d.error || 'Video Cancelled in Mid-of-Generation'); setGenStatus('cancelled')
            setGenJobId(null); genJobIdRef.current = null
          } else if (d.status === 'ready') {
            const recoveredUrl = await resolveAdminDownloadUrl(jobId)
            if (recoveredUrl) {
              clearStatusPoll(); setGenProgress(100); setGenDownload(recoveredUrl); 
              setGenTitle(d.title || ''); setGenDescription(d.description || '');
              setGenStatus('complete')
              setGenStep(4)
              currentStatusRef.current = 'complete'; genJobIdRef.current = null
              lastCompletedJobIdRef.current = jobId
              // openApprovalPrompt(jobId) // YouTube OAuth disabled
              fetchData(true)
            } else if (emptyReadyAttempts < 3) {
              emptyReadyAttempts += 1
              setGenProgress(100)
            } else {
              clearStatusPoll(); setGenError('Video completed but the backend did not provide a download link.'); setGenStatus('error')
              setGenJobId(null); genJobIdRef.current = null
            }
          } else if (d.status === 'failed' || d.status?.includes('error')) {
            clearStatusPoll(); setGenError(d.error || 'Generation failed.'); setGenStatus('error')
            setGenJobId(null); genJobIdRef.current = null
          } else {
            setGenProgress(d.progress || 10)
          }
        } catch {
          pollFailureCountRef.current += 1
          if (pollFailureCountRef.current >= 5) {
            clearStatusPoll()
            setGenError('Lost connection while checking job status. Please retry or refresh.')
            setGenStatus('error')
            setGenStep(4)
            currentStatusRef.current = 'error'; genJobIdRef.current = null
          }
        }
      }, 6000)
    } catch (err) {
      let msg = err.response?.data?.detail || 'Failed to start generation.'
      if (Array.isArray(msg)) msg = msg.map(m => m.msg || JSON.stringify(m)).join(', ')
      setGenError(msg); setGenStatus('error')
      setGenJobId(null); genJobIdRef.current = null
    }
  }

  const cancelAdminGeneration = async () => {
    if (!genJobIdRef.current || genCancelPending) return
    setGenCancelPending(true)
    setGenCancelError(null)
    try {
      console.info('[Cancel] Sending admin cancel request', { jobId: genJobIdRef.current })
      const res = await axios.post(
        `${API}/api/cancel/job/${genJobIdRef.current}`,
        {},
        { headers: headers() },
      )
      console.info('[Cancel] Admin cancel response', res.data)
      clearStatusPoll()
      setGenProgress(res.data?.progress ?? genProgress)
      setGenError(res.data?.message || 'Video Cancelled in Mid-of-Generation')
      setGenStatus('cancelled')
      setGenJobId(null)
      genJobIdRef.current = null
    } catch (err) {
      const msg = err.response?.data?.detail || 'Failed to cancel generation.'
      console.error('[Cancel] Admin cancel failed', err)
      setGenCancelError(msg)
    } finally {
      setGenCancelPending(false)
    }
  }

  useEffect(() => () => clearStatusPoll(), [])

  const handleSignOut = async () => { await signOut(); navigate('/login') }

  // ── Derived ────────────────────────────────────────────────────────────────
  const stats = useMemo(() => {
    if (!data) return {}
    const done = data.jobs.filter(j => j.status === 'done' || j.status === 'ready').length
    return {
      users:       data.users.length,
      totalJobs:   data.jobs.length,
      completed:   done,
      failed:      data.jobs.filter(j => j.status === 'failed').length,
      processing:  data.jobs.filter(j => j.status === 'processing').length,
      totalVideos: data.videos.length,
      rate:        data.jobs.length ? Math.round((done / data.jobs.length) * 100) : 0,
    }
  }, [data])

  const jobsByUser = useMemo(() => {
    if (!data) return {}
    return data.jobs.reduce((acc, job) => {
      const uid = job.user_id || 'anonymous'
      if (!acc[uid]) acc[uid] = []
      acc[uid].push(job)
      return acc
    }, {})
  }, [data])

  const recentJobs = useMemo(() => {
    if (!data) return []
    return [...data.jobs]
      .sort((a, b) => new Date(b.created_at).getTime() - new Date(a.created_at).getTime())
      .slice(0, 6)
  }, [data])

  const historyJobs = useMemo(() => {
    if (!data) return []
    return [...data.jobs]
      .filter(job => (job.status === 'done' || job.status === 'ready'))
      .sort((a, b) => new Date(b.created_at).getTime() - new Date(a.created_at).getTime())
  }, [data])

  const getComputedStatusStr = (job) => {
    if (job.status === 'failed' && job.error?.toLowerCase().includes('cancelled')) {
      return 'cancelled'
    }
    return job.status
  }

  // Apply owner filter for history view (admin can toggle to see only their own jobs)
  const visibleHistoryJobs = useMemo(() => {
    if (!data) return []
    if (historyOwnerFilter === 'mine' && session?.user?.id) {
      return historyJobs.filter(j => j.user_id === session.user.id)
    }
    return historyJobs
  }, [historyJobs, historyOwnerFilter, session, data])

  const recentUsers = useMemo(() => {
    if (!data) return []
    return [...data.users]
      .sort((a, b) => new Date(b.created_at).getTime() - new Date(a.created_at).getTime())
      .slice(0, 6)
  }, [data])

  const adminCount = useMemo(() => {
    if (!data) return 0
    const adminEmails = (import.meta.env.VITE_ADMIN_EMAILS || import.meta.env.VITE_ADMIN_EMAIL || '')
      .split(',').map(e => e.trim().toLowerCase()).filter(Boolean)
    return data.users.filter(u => adminEmails.includes((u.email || '').toLowerCase())).length
  }, [data])

  const avgJobs = useMemo(() => {
    if (!data) return 0
    return data.users.length ? Math.round(data.jobs.length / data.users.length) : 0
  }, [data])

  const email = (userId) => {
    if (!data) return userId
    return data.users.find(u => u.id === userId)?.email || userId || 'Anonymous'
  }

  // ── Filtered sets ──────────────────────────────────────────────────────────
  const filteredJobs = useMemo(() => {
    if (!data) return []
    const q = jobQ.toLowerCase()
    return data.jobs.filter(j =>
      (!q || getNiche(j.niche).label.toLowerCase().includes(q) || email(j.user_id).toLowerCase().includes(q)) &&
      (jobStatus === 'all' || getComputedStatusStr(j) === jobStatus) &&
      (jobNiche  === 'all' || j.niche  === jobNiche)
    )
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [data, jobQ, jobStatus, jobNiche])

  const pagedJobs = useMemo(() => {
    const s = (jobPage - 1) * PAGE_SIZE
    return filteredJobs.slice(s, s + PAGE_SIZE)
  }, [filteredJobs, jobPage])

  const filteredUsers = useMemo(() => {
    if (!data) return []
    const q = userQ.toLowerCase()
    return !q ? data.users : data.users.filter(u => u.email?.toLowerCase().includes(q))
  }, [data, userQ])

  const payouts = useMemo(() => {
    if (!data) return []
    // Include ALL users who have ever paid — not just those with active plans
    return data.users
      .filter(u => u.billing?.amount && u.billing?.paid_at)
      .map(u => ({
        email: u.email,
        plan: u.billing.plan_name || u.billing.plan_id || '—',
        amount: u.billing.amount,
        currency: u.billing.currency || 'INR',
        paidAt: u.billing.paid_at,
        paymentId: u.billing.payment_id || '—',
        status: u.billing.status || 'paid',
        is_active: u.billing.is_active,
        current_period_end: u.billing.current_period_end,
      }))
      .sort((a, b) => new Date(b.paidAt) - new Date(a.paidAt))
  }, [data])

  const payoutStats = useMemo(() => {
    const totalINR = payouts.filter(p => (p.currency || 'INR') === 'INR').reduce((s, p) => s + (p.amount || 0), 0)
    const totalUSD = payouts.filter(p => p.currency === 'USD').reduce((s, p) => s + (p.amount || 0), 0)
    const byPlan = payouts.reduce((acc, p) => {
      const key = p.plan
      if (!acc[key]) acc[key] = { inr: 0, usd: 0 }
      if ((p.currency || 'INR') === 'USD') acc[key].usd += (p.amount || 0)
      else acc[key].inr += (p.amount || 0)
      return acc
    }, {})
    return { totalINR, totalUSD, byPlan, count: payouts.length }
  }, [payouts])

  const resetJobPage  = (fn) => (v) => { fn(v); setJobPage(1) }

  const counts = data ? { users: stats.users, jobs: stats.totalJobs, history: historyJobs.length } : {}

  // YouTube OAuth disabled
  // const uploadStatusLabel = uploadStatus ? uploadStatus.replace(/_/g, ' ') : 'Not started'
  // const uploadReady = uploadStatus === 'ready_for_approval'
  // const uploadFailed = uploadStatus === 'failed'
  // const uploadDone = uploadStatus === 'uploaded'

  // ── Render ─────────────────────────────────────────────────────────────────
  return (
    <div className="min-h-screen bg-[#050505] text-white relative overflow-x-hidden selection:bg-purple-500/30">
      <Helmet>
        <title>Admin Dashboard | Hubive</title>
        <meta name="robots" content="noindex, nofollow" />
      </Helmet>
      {/* Animated Background Orbs */}
      <div className="fixed top-0 inset-x-0 z-0 flex w-full scale-x-50 items-start justify-center sm:scale-x-90 pointer-events-none opacity-60">
        <motion.div 
          animate={{ scale: [1, 1.1, 1], opacity: [0.4, 0.6, 0.4] }}
          transition={{ duration: 8, repeat: Infinity, ease: "easeInOut" }}
          className="absolute inset-auto z-0 h-[300px] w-[600px] -translate-y-1/2 rounded-full blur-[120px] bg-purple-600/40"
        />
        <motion.div 
          animate={{ scale: [1, 1.25, 1], opacity: [0.3, 0.5, 0.3] }}
          transition={{ duration: 10, repeat: Infinity, ease: "easeInOut", delay: 1 }}
          className="absolute inset-auto z-0 h-[300px] w-[300px] -translate-y-[4rem] rounded-full blur-[100px] bg-indigo-500/40" 
        />
      </div>

      <div className="relative z-10">
        <header className="sticky top-0 z-20 bg-[#050505]/80 backdrop-blur-md border-b border-white/10">
          <div className="px-6 md:px-10 py-4 flex flex-wrap items-center justify-between gap-4">
          <div className="flex items-center gap-3">
            <Logo size={40} showText={false} />
            <div>
              <p className="text-[10px] font-bold text-gray-400 uppercase tracking-[0.3em]">Admin Console</p>
              <img src="/hubive-wordmark-crop.png" alt="Hubive" style={{ height: 18 }} />
            </div>
          </div>

          <nav className="flex flex-wrap items-center gap-2">
            {navItems.map(({ id, label }) => (
              <button
                key={id}
                onClick={() => setActiveTab(id)}
                className={`px-4 py-2 rounded-full text-[10px] font-semibold uppercase tracking-[0.25em] border transition-all ${
                  activeTab === id
                    ? 'bg-purple-600 text-white btn-animated-border border-white/20'
                    : 'bg-white/5 text-gray-400 border-white/10 hover:bg-white/10/5'
                }`}
              >
                <span>{label}</span>
                {counts[id] !== undefined && (
                  <span className={`ml-2 px-2 py-0.5 rounded-full text-[10px] font-bold ${
                    activeTab === id ? 'bg-white/5 text-white' : 'bg-white/10 text-gray-400'
                  }`}>
                    {counts[id]}
                  </span>
                )}
              </button>
            ))}
          </nav>

          <div className="flex items-center gap-2">
            <button
              onClick={handleSignOut}
              className="flex items-center gap-2 px-3 py-2 rounded-full text-[11px] font-semibold text-gray-400 border border-white/10 bg-white/5 hover:bg-white/10/5 transition-all"
            >
              <span className="w-6 h-6 rounded-lg bg-white/5 border border-white/10 flex items-center justify-center icon-tile">
                <LogOut className="w-3.5 h-3.5 text-white" />
              </span>
              Sign Out
            </button>
          </div>
        </div>
      </header>

      <main className="px-6 md:px-10 py-8 space-y-8">
        <motion.section variants={staggerItem} className="bg-white/5 border border-white/10 rounded-[32px] p-6 md:p-8 shadow-[0_1px_0_rgba(17,17,17,0.04)] hover:border-white/20 transition-all duration-300 hover:-translate-y-1 hover:shadow-2xl hover:shadow-purple-500/10">
          <div className="flex flex-wrap items-center justify-between gap-4">
            <div>
              <p className="text-[10px] font-bold text-gray-400 uppercase tracking-[0.3em]">Workspace</p>
              <h2 className="text-2xl md:text-3xl font-space tracking-tight text-white">
                {activeTab === 'overview' ? 'Dashboard' :
                  activeTab === 'history'  ? 'History' :
                 activeTab === 'users'    ? 'Users' :
                 activeTab === 'jobs'     ? 'Jobs' :
                 activeTab === 'payouts'  ? 'Payouts' :
                 'Generate'}
              </h2>
              <p className="text-[11px] text-gray-400 font-medium mt-1">
                {activeTab === 'overview' ? 'System overview and operational cadence' :
                  activeTab === 'history'  ? `${historyJobs.length} completed video${historyJobs.length !== 1 ? 's' : ''}` :
                 activeTab === 'users'    ? `${stats.users ?? 0} registered account${stats.users !== 1 ? 's' : ''}` :
                 activeTab === 'jobs'     ? `${stats.totalJobs ?? 0} jobs · ${stats.rate ?? 0}% completion rate` :
                 activeTab === 'payouts'  ? `${payoutStats.count} payment${payoutStats.count !== 1 ? 's' : ''} received` :
                 'Generate admin videos'}
              </p>
            </div>
            <div className="flex items-center gap-3">
              {refreshing && (
                <span className="flex items-center gap-2 text-[11px] text-gray-400 font-medium">
                  <span className="w-6 h-6 rounded-lg bg-white/5 border border-white/10 flex items-center justify-center icon-tile">
                    <Loader className="w-3 h-3 animate-spin text-white" />
                  </span>
                  Syncing
                </span>
              )}
              <span className="flex items-center gap-2 text-[11px] text-white bg-white/5 border border-white/10 px-3 py-1.5 rounded-full font-semibold">
                <span className="w-1.5 h-1.5 rounded-full bg-purple-600" />
                Live
              </span>
            </div>
          </div>
        </motion.section>

        <div>
          {loading ? <Skeleton /> : error ? (
            <div className="flex items-center justify-center h-64">
              <div className="flex items-center gap-3 p-5 rounded-2xl border border-white/10 bg-white/5 text-gray-400 text-sm font-semibold max-w-sm">
                <span className="w-10 h-10 rounded-xl bg-white/5 border border-white/10 flex items-center justify-center icon-tile">
                  <AlertCircle className="w-5 h-5 text-white" />
                </span>
                {error}
              </div>
            </div>
          ) : (
            <AnimatePresence mode="wait">
              <motion.div
                key={activeTab}
                variants={staggerContainer}
                initial="initial"
                animate="whileInView"
                exit={{ opacity: 0, y: -4 }}
                transition={{ duration: 0.16 }}
                className="space-y-8"
              >

                {/* ── GENERATE ──────────────────────────────────────────── */}
                {activeTab === 'generate' && (
                  <div className="space-y-6">
                    {/* Top Banner for Admin - always visible */}
                    {genStatus === 'idle' && (
                      <section className="glass-card flex flex-col md:flex-row items-center justify-between gap-6 mb-6">
                        <div>
                          <p className="text-[10px] uppercase tracking-[0.3em] text-gray-500">Admin Generator</p>
                          <h2 className="text-3xl font-semibold tracking-tight leading-[1.05] font-space text-white mt-1">
                            Generate Videos Freely
                          </h2>
                        </div>
                        <div className="flex flex-col items-end gap-2 w-full md:w-auto">
                          <span className="px-4 py-2 rounded-full border border-white/10 bg-purple-600 text-white btn-animated-border text-[10px] font-semibold uppercase tracking-[0.3em]">
                            Admin — Unlimited Access
                          </span>
                        </div>
                      </section>
                    )}

                    <AnimatePresence mode="wait">
                    {genStatus === 'idle' && genStep === 1 && (
                      <motion.div
                        key="step1"
                        initial={{ opacity: 0, x: -20 }}
                        animate={{ opacity: 1, x: 0 }}
                        exit={{ opacity: 0, x: 20 }}
                        className="space-y-6 w-full"
                      >
                        <section className="glass-card">
                          <div className="flex flex-wrap items-center justify-between gap-4 mb-6">
                            <div>
                              <p className="text-[10px] uppercase tracking-[0.3em] text-gray-500">Step 1</p>
                              <h3 className="text-2xl font-semibold font-space text-white mt-1">Pick a production track</h3>
                            </div>
                          </div>
                          
                          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
                            {Niches.map((niche) => (
                              <button
                                key={niche.id}
                                onClick={() => { setGenNiche(niche); setGenTopic(''); setGenCustom(''); setGenCustomNicheName(''); setShowAllGenTopics(false); setGenStep(2); }}
                                className={`group relative p-6 rounded-3xl border transition-all flex flex-col justify-between gap-4 text-left h-56 btn-animated-border ${
                                  genNiche?.id === niche.id
                                    ? 'border-white bg-white/10 shadow-[0_10px_30px_rgba(255,255,255,0.1)] scale-[1.02]'
                                    : 'border-white/10 bg-white/5 hover:bg-white/10 hover:border-transparent hover:scale-[1.01]'
                                }`}
                              >
                                <div className="w-14 h-14 rounded-2xl bg-white/10 border border-white/20 flex items-center justify-center shrink-0">
                                  <niche.icon className="w-7 h-7 text-white" />
                                </div>
                                <div>
                                  <p className="text-lg font-semibold text-white">{niche.title}</p>
                                  <p className="text-xs text-gray-400 leading-relaxed mt-2">{niche.desc}</p>
                                </div>
                              </button>
                            ))}
                          </div>
                        </section>
                      </motion.div>
                    )}

                    {genStatus === 'idle' && genStep === 2 && genNiche && (
                      <motion.div
                        key="step2"
                        initial={{ opacity: 0, x: -20 }}
                        animate={{ opacity: 1, x: 0 }}
                        exit={{ opacity: 0, x: 20 }}
                        className="space-y-6 w-full"
                      >
                        <section className="glass-card">
                          <div className="flex flex-wrap items-center justify-between gap-4 mb-6">
                            <div>
                              <p className="text-[10px] uppercase tracking-[0.3em] text-gray-500">Step 2</p>
                              <h3 className="text-2xl font-semibold font-space text-white mt-1">Choose or write a topic</h3>
                            </div>
                            <button
                              onClick={() => setGenStep(1)}
                              className="text-[10px] font-semibold uppercase tracking-[0.3em] text-gray-400 border border-white/10 rounded-full px-4 py-2 bg-white/5 hover:text-white transition-colors flex items-center gap-2"
                            >
                              ← Back
                            </button>
                          </div>

                          {genNiche.id === 'custom' ? (
                            <div className="space-y-4">
                              <input
                                type="text"
                                value={genCustomNicheName}
                                onChange={e => setGenCustomNicheName(e.target.value)}
                                placeholder="Enter Niche Name (e.g. Motivation, Coding, Facts)"
                                className="w-full px-5 py-4 rounded-2xl bg-white/5 border border-white/10 text-white placeholder-gray-500 text-sm focus:outline-none focus:border-purple-500/50 focus:ring-2 focus:ring-purple-500/10 transition-colors"
                              />
                              <textarea
                                value={genCustom}
                                onChange={e => setGenCustom(e.target.value)}
                                placeholder="Enter your exact prompt or video content here..."
                                rows={4}
                                className="w-full px-5 py-4 rounded-2xl bg-white/5 border border-white/10 text-white placeholder-gray-500 text-sm focus:outline-none focus:border-purple-500/50 focus:ring-2 focus:ring-purple-500/10 transition-colors resize-none"
                              />
                            </div>
                          ) : (
                            <div className="space-y-4">
                              {genTopicsLoading ? (
                                <div className="flex flex-wrap gap-2">
                                  {Array.from({ length: 8 }).map((_, i) => (
                                    <div key={i} className="h-10 rounded-full bg-white/5 border border-white/10 animate-pulse" style={{ width: `${100 + (i % 4) * 40}px` }} />
                                  ))}
                                </div>
                              ) : (
                                <div className="flex flex-wrap gap-3">
                                  {(showAllGenTopics ? genTopics : genTopics.slice(0, 10)).map((t) => (
                                    <button
                                      key={t}
                                      onClick={() => { setGenTopic(t); setGenCustom('') }}
                                      className={`px-5 py-2.5 rounded-full text-sm font-semibold border transition-all ${
                                        genTopic === t && !genCustom.trim()
                                          ? 'bg-white text-black border-white shadow-[0_0_15px_rgba(255,255,255,0.2)]'
                                          : 'bg-white/5 text-gray-400 border-white/10 hover:border-white/30 hover:text-white'
                                      }`}
                                    >
                                      {t}
                                    </button>
                                  ))}
                                  {genTopics.length > 10 && (
                                    <button
                                      onClick={() => setShowAllGenTopics(v => !v)}
                                      className="px-5 py-2.5 rounded-full text-sm font-semibold border border-dashed border-white/20 text-gray-500 hover:border-white/50 hover:text-white transition-all"
                                    >
                                      {showAllGenTopics ? 'Show less' : `+${genTopics.length - 10} more`}
                                    </button>
                                  )}
                                </div>
                              )}
                              
                              <div className="relative flex items-center py-4">
                                <div className="flex-grow border-t border-white/10"></div>
                                <span className="shrink-0 mx-4 text-xs font-semibold uppercase tracking-widest text-gray-600">OR</span>
                                <div className="flex-grow border-t border-white/10"></div>
                              </div>

                              <input
                                type="text"
                                value={genCustom}
                                onChange={e => { setGenCustom(e.target.value); setGenTopic('') }}
                                placeholder="Type a custom topic..."
                                className="w-full px-5 py-4 rounded-2xl bg-white/5 border border-white/10 text-white placeholder-gray-500 text-sm focus:outline-none focus:border-purple-500/50 focus:ring-2 focus:ring-purple-500/10 transition-colors"
                              />
                            </div>
                          )}

                          {/* Generation CTA Area */}
                          <div className="mt-8 pt-8 border-t border-white/10 flex flex-col md:flex-row items-center justify-between gap-6">
                            <div className="w-full md:w-auto">
                              <p className="text-[10px] uppercase tracking-[0.3em] text-gray-500">Ready to build</p>
                              <p className="text-sm text-gray-300 mt-1 font-semibold flex items-center gap-2">
                                <genNiche.icon className="w-4 h-4 text-gray-400" />
                                {genNiche.title}
                              </p>
                            </div>
                            <div className="w-full md:w-auto">
                              <button
                                onClick={startAdminGeneration}
                                disabled={!(genTopic || genCustom.trim())}
                                className="w-full md:w-auto px-10 py-4 rounded-2xl font-semibold text-sm text-black bg-white hover:bg-gray-200 active:scale-[0.98] transition-all shadow-[0_0_20px_rgba(255,255,255,0.2)] disabled:opacity-40 disabled:cursor-not-allowed disabled:shadow-none"
                              >
                                Initialize Production
                              </button>
                            </div>
                          </div>
                        </section>
                      </motion.div>
                    )}

                    {genStatus === 'generating' && (
                      <motion.div
                        key="production"
                        initial={{ opacity: 0, x: -20 }}
                        animate={{ opacity: 1, x: 0 }}
                        exit={{ opacity: 0, x: 20 }}
                        className="bg-white/5 border border-white/10 rounded-[2rem] p-8 md:p-10 shadow-[0_12px_28px_rgba(17,17,17,0.08)] w-full"
                      >
                        <div className="grid grid-cols-1 lg:grid-cols-[1fr_300px] gap-8 items-center">
                          <div className="space-y-6">
                            <p className="text-[10px] uppercase tracking-[0.3em] text-gray-400">Step 3</p>
                            <h2 className="text-3xl font-semibold font-space text-white">Building {genNiche?.title}</h2>
                            <p className="text-sm text-gray-400">Script, voice, and visuals are being assembled. This takes about 2–3 minutes.</p>
                            <div className="space-y-3 mt-4">
                              {[
                                { label: 'Script Synthesis', active: genProgress < 25,                              done: genProgress >= 25 },
                                { label: 'Vocal Assembly',   active: genProgress >= 25 && genProgress < 50,         done: genProgress >= 50 },
                                { label: 'Visual Build',     active: genProgress >= 50 && genProgress < 75,         done: genProgress >= 75 },
                                { label: 'Final Packaging',  active: genProgress >= 75,                             done: false },
                              ].map((step, i) => (
                                <motion.div
                                  key={step.label}
                                  initial={{ opacity: 0, x: -6 }}
                                  animate={{ opacity: 1, x: 0 }}
                                  transition={{ delay: i * 0.08 }}
                                  className={`flex items-center justify-between rounded-2xl px-5 py-4 border transition-all ${
                                    step.active
                                      ? 'bg-white/5 border-indigo-200 shadow-[0_0_0_3px_rgba(99,102,241,0.07)]'
                                      : 'bg-white/5 border-white/10'
                                  }`}
                                >
                                  <div className="flex items-center gap-4">
                                    <div className={`w-3 h-3 rounded-full shrink-0 ${step.active ? 'bg-indigo-500 animate-pulse' : step.done ? 'bg-green-400' : 'bg-gray-200'}`} />
                                    <span className="text-sm font-semibold text-white">{step.label}</span>
                                  </div>
                                  {step.active ? (
                                    <span className="text-[10px] font-semibold uppercase tracking-[0.2em] text-indigo-500 flex items-center gap-1.5">
                                      Active
                                      <span className="flex gap-0.5 items-center">
                                        {[0, 1, 2].map(j => (
                                          <span key={j} className="w-1.5 h-1.5 rounded-full bg-indigo-500 animate-bounce" style={{ animationDelay: `${j * 0.15}s` }} />
                                        ))}
                                      </span>
                                    </span>
                                  ) : (
                                    <span className={`text-[10px] font-semibold uppercase tracking-[0.2em] ${step.done ? 'text-green-500' : 'text-gray-300'}`}>
                                      {step.done ? 'Done' : 'Queued'}
                                    </span>
                                  )}
                                </motion.div>
                              ))}
                            </div>
                          </div>
                          <div className="bg-white/5 border border-white/10 rounded-3xl p-6 space-y-6 flex flex-col items-center text-center">
                            <div className="relative w-24 h-24 flex items-center justify-center">
                              <div
                                className="absolute inset-0 rounded-full animate-spin-ring"
                                style={{ background: 'conic-gradient(from 0deg, #6366f1, #a855f7, #ec4899, #f59e0b, transparent 75%)' }}
                              />
                              <div className="absolute inset-1 rounded-full bg-white/5" />
                              <div className="relative w-14 h-14 rounded-2xl bg-white/5 border border-white/10 flex items-center justify-center animate-float icon-tile">
                                <RefreshCw className="w-6 h-6" />
                              </div>
                            </div>
                            <div className="w-full space-y-3">
                              <div>
                                <p className="text-[10px] uppercase tracking-[0.3em] text-gray-400">Progress</p>
                                <p className="text-4xl font-semibold font-space text-white mt-1">{genProgress}%</p>
                              </div>
                              <div className="h-2 w-full bg-white/10 rounded-full overflow-hidden">
                                <motion.div
                                  initial={{ width: 0 }}
                                  animate={{ width: `${genProgress}%` }}
                                  transition={{ duration: 0.6, ease: 'easeOut' }}
                                  className="h-full rounded-full animate-gradient-bar"
                                />
                              </div>
                            </div>
                            {genProgress <= 50 && genJobId && (
                              <button
                                onClick={cancelAdminGeneration}
                                disabled={genCancelPending}
                                className="w-full px-5 py-3 rounded-2xl border border-rose-200 bg-rose-50 text-rose-700 text-xs font-semibold uppercase tracking-[0.2em] hover:bg-rose-100 disabled:opacity-50 disabled:cursor-not-allowed"
                              >
                                {genCancelPending ? 'Cancelling...' : 'Cancel Generation'}
                              </button>
                            )}
                            {genCancelError && (
                              <div className="w-full rounded-xl border border-amber-200 bg-amber-50 px-4 py-3 text-[11px] font-semibold text-amber-800">
                                {genCancelError}
                              </div>
                            )}
                          </div>
                        </div>
                      </motion.div>
                    )}

                    {(genStatus === 'complete' || genStatus === 'error' || genStatus === 'cancelled') && (
                      <motion.div
                        key="result"
                        initial={{ opacity: 0, x: -20 }}
                        animate={{ opacity: 1, x: 0 }}
                        exit={{ opacity: 0, x: 20 }}
                        className="bg-white/5 border border-white/10 rounded-[2rem] p-8 md:p-12 shadow-[0_14px_32px_rgba(17,17,17,0.1)] w-full max-w-5xl mx-auto"
                      >
                        <div className="grid grid-cols-1 lg:grid-cols-[1fr_360px] gap-10 items-center">
                          <div className="space-y-6">
                            <p className="text-[11px] uppercase tracking-[0.3em] text-gray-400">Step 4</p>
                            <h2 className="text-4xl md:text-5xl font-semibold font-space text-white">
                              {genStatus === 'complete' ? 'Production Complete' : genStatus === 'cancelled' ? 'Generation Cancelled' : 'Render Failed'}
                            </h2>
                            <p className="text-base text-gray-400 leading-relaxed max-w-lg">
                              {genStatus === 'complete'
                                ? 'Your video is ready. You can preview it, copy metadata, or download it directly.'
                                : genError || 'An unexpected error occurred during the rendering sequence.'}
                            </p>
                            
                            {genStatus === 'complete' && (
                              <div className="mt-8 space-y-6">
                                {genTitle && (
                                  <div className="space-y-2">
                                    <p className="text-xs font-semibold text-gray-400 uppercase tracking-widest">Title</p>
                                    <div className="flex items-start justify-between gap-4 bg-white/5 border border-white/10 rounded-xl p-4">
                                      <p className="text-white text-sm leading-relaxed flex-1">{genTitle}</p>
                                      <button 
                                        onClick={() => {
                                          navigator.clipboard.writeText(genTitle)
                                          alert("Copied to clipboard")
                                        }}
                                        className="text-gray-400 hover:text-white transition-colors p-1"
                                        title="Copy to clipboard"
                                      >
                                        <Copy className="w-4 h-4" />
                                      </button>
                                    </div>
                                  </div>
                                )}
                                {genDescription && (
                                  <div className="space-y-2">
                                    <p className="text-xs font-semibold text-gray-400 uppercase tracking-widest">Description</p>
                                    <div className="flex items-start justify-between gap-4 bg-white/5 border border-white/10 rounded-xl p-4">
                                      <p className="text-white text-sm leading-relaxed flex-1 whitespace-pre-wrap">{genDescription}</p>
                                      <button 
                                        onClick={() => {
                                          navigator.clipboard.writeText(genDescription)
                                          alert("Copied to clipboard")
                                        }}
                                        className="text-gray-400 hover:text-white transition-colors p-1"
                                        title="Copy to clipboard"
                                      >
                                        <Copy className="w-4 h-4" />
                                      </button>
                                    </div>
                                  </div>
                                )}
                              </div>
                            )}
                          </div>

                          <div className="bg-white/5 border border-white/10 rounded-[2rem] p-8 space-y-4">
                            {genStatus === 'complete' && genDownload ? (
                              <div className="w-full aspect-[9/16] rounded-2xl overflow-hidden border border-white/20 bg-black/50 relative group max-h-[400px]">
                                <video 
                                  src={genDownload}
                                  className="w-full h-full object-contain"
                                  autoPlay
                                  loop
                                  muted
                                  playsInline
                                  controls
                                />
                              </div>
                            ) : (
                              <div className="w-16 h-16 rounded-2xl bg-white/10 border border-white/20 flex items-center justify-center">
                                {genStatus === 'complete'
                                  ? <CheckCircle className="w-8 h-8 text-green-400" />
                                  : <AlertCircle className="w-8 h-8 text-red-400" />}
                              </div>
                            )}
                            
                            {genStatus === 'complete' && genDownload && (
                              <>
                                <button
                                  onClick={async () => {
                                    try {
                                      const res = await getVideoPresignedUrl(genJobId, headers(), true)
                                      if (res.data?.url) {
                                        const a = document.createElement('a')
                                        a.href = res.data.url
                                        a.download = `hubive_admin_${genNiche?.id || 'custom'}_${Date.now()}.mp4`
                                        document.body.appendChild(a)
                                        a.click()
                                        document.body.removeChild(a)
                                      }
                                    } catch (err) {
                                      console.error('Download error:', err)
                                    }
                                  }}
                                  className="w-full px-6 py-4 bg-white text-black font-semibold tracking-wide text-sm rounded-2xl flex items-center justify-center gap-3 hover:bg-gray-200 transition-all shadow-[0_10px_20px_rgba(255,255,255,0.1)]"
                                >
                                  <span className="w-8 h-8 rounded-full bg-black/5 flex items-center justify-center">
                                    <Download className="w-4 h-4 text-black" />
                                  </span>
                                  Download File
                                </button>
                              </>
                            )}

                            <button
                              onClick={resetAdminGenerationState}
                              className="w-full px-6 py-4 bg-transparent border-2 border-white/10 font-semibold tracking-wide text-sm rounded-2xl text-gray-400 hover:border-white/30 hover:text-white transition-all mt-6"
                            >
                              Start New Production
                            </button>
                          </div>
                        </div>
                      </motion.div>
                    )}
                    </AnimatePresence>
                  </div>
                )}
                {/* ── HISTORY ───────────────────────────────────────────── */}
                {activeTab === 'history' && (
                  <div className="space-y-6">
                    <section className="bg-white/5 border border-white/10 rounded-3xl p-6 shadow-[0_1px_0_rgba(17,17,17,0.04)]">
                        <div className="flex flex-wrap items-center justify-between gap-4">
                        <div>
                          <p className="text-[10px] uppercase tracking-[0.3em] text-gray-400">History</p>
                          <h3 className="text-2xl font-space text-white mt-1">Completed Video Exports</h3>
                          <p className="text-xs text-gray-400 mt-2">Download renders across all users.</p>
                        </div>
                        <div className="flex items-center gap-3">
                          <div className="inline-flex items-center gap-1">
                            <FilterBtn label="All" active={historyOwnerFilter === 'all'} onClick={() => setHistoryOwnerFilter('all')} />
                            <FilterBtn label="Mine" active={historyOwnerFilter === 'mine'} onClick={() => setHistoryOwnerFilter('mine')} />
                          </div>
                          <span className="text-[10px] font-semibold uppercase tracking-[0.3em] text-gray-400 border border-white/10 rounded-full px-3 py-2 bg-white/5">
                            {visibleHistoryJobs.length} Total
                          </span>
                        </div>
                      </div>
                    </section>

                    {visibleHistoryJobs.length === 0 ? (
                      <Empty icon={Film} msg="No completed videos available yet." />
                    ) : (
                      <section className="bg-white/5 border border-white/10 rounded-3xl shadow-[0_1px_0_rgba(17,17,17,0.04)] overflow-hidden">
                        <div className="px-6 py-4 border-b border-white/10">
                          <p className="text-[10px] uppercase tracking-[0.3em] text-gray-400">History Log</p>
                          <h4 className="text-xl font-space text-white mt-1">Downloadable MP4 Files</h4>
                        </div>
                        <table className="w-full text-sm">
                          <thead>
                            <tr className="bg-white/5 border-b border-white/10">
                              {['User', 'Niche', 'Topic', 'Created', 'Actions'].map(h => (
                                <th key={h} className="text-left px-6 py-3.5 text-[11px] font-bold uppercase tracking-wider text-gray-400">{h}</th>
                              ))}
                            </tr>
                          </thead>
                          <tbody className="divide-y divide-gray-100">
                            {visibleHistoryJobs.map(job => {
                              const n = getNiche(job.niche)
                              return (
                                <tr key={job.id} className="hover:bg-white/10/5 transition-colors">
                                  <td className="px-6 py-4">
                                    <div className="flex items-center gap-3">
                                      <div className="w-8 h-8 rounded-full bg-white/5 border border-white/10 flex items-center justify-center text-xs font-bold text-white shrink-0">
                                        {(email(job.user_id) || 'U')[0]?.toUpperCase()}
                                      </div>
                                      <span className="font-semibold text-white truncate max-w-44">{email(job.user_id)}</span>
                                    </div>
                                  </td>
                                  <td className="px-6 py-4">
                                    <span className="inline-flex items-center gap-1.5 bg-white/5 border border-white/10 text-white text-xs font-semibold px-2.5 py-1 rounded-full">
                                      <n.Icon className="w-3.5 h-3.5" />
                                      {n.label}
                                    </span>
                                  </td>
                                  <td className="px-6 py-4 text-gray-400 text-xs max-w-64 truncate">
                                    {job.template || 'Random topic'}
                                  </td>
                                  <td className="px-6 py-4 text-gray-400 text-xs whitespace-nowrap">
                                    {new Date(job.created_at).toLocaleDateString('en-US', { day: 'numeric', month: 'short', year: 'numeric' })}
                                  </td>
                                  <td className="px-6 py-4">
                                    {job.zip_url ? (
                                      <div className="flex items-center gap-2">
                                        {/* ── Preview button ── */}
                                        <button
                                          onClick={() => handleAdminPreview(job)}
                                          disabled={!!previewingJobId}
                                          title="Preview video"
                                          className="inline-flex items-center justify-center w-8 h-8 rounded-xl border border-white/10 bg-white/5 text-gray-400 hover:text-white hover:border-white/20 transition-all disabled:opacity-40"
                                        >
                                          {previewingJobId === job.id ? (
                                            <Loader className="w-3.5 h-3.5 animate-spin" />
                                          ) : (
                                            <Play className="w-3.5 h-3.5" />
                                          )}
                                        </button>
                                        {/* ── Download button ── */}
                                        <button
                                          onClick={async () => {
                                            setDownloadingJobId(job.id)
                                            try {
                                              const res = await getVideoPresignedUrl(job.id, headers())
                                              const url = res.data?.url
                                              if (!url) throw new Error('Missing download URL')
                                              const a = document.createElement('a')
                                              a.href = url
                                              a.download = `video_${job.id}.mp4`
                                              document.body.appendChild(a)
                                              a.click()
                                              a.remove()
                                            } catch (err) {
                                              console.error('Download failed', err)
                                            } finally {
                                              setDownloadingJobId(null)
                                            }
                                          }}
                                          className="inline-flex items-center gap-2 px-3 py-2 rounded-xl bg-purple-600 text-white btn-animated-border text-[10px] font-bold uppercase tracking-[0.2em] hover:bg-purple-500 transition-all"
                                        >
                                          {downloadingJobId === job.id ? (
                                            <Loader className="w-3 h-3 animate-spin" />
                                          ) : (
                                            <Download className="w-3 h-3" />
                                          )}
                                          <span>MP4</span>
                                        </button>
                                      </div>
                                    ) : (
                                      <span className="text-[10px] text-gray-400 italic">Missing MP4 URL</span>
                                    )}
                                  </td>
                                </tr>
                              )
                            })}
                          </tbody>
                        </table>
                      </section>
                    )}
                  </div>
                )}

                {/* ── OVERVIEW ───────────────────────────────────────────── */}
                {activeTab === 'overview' && (
                  <div className="space-y-8">
                    <section className="bg-white/5 border border-white/10 rounded-3xl p-6 shadow-[0_1px_0_rgba(17,17,17,0.04)]">
                      <div className="flex flex-col lg:flex-row lg:items-center gap-6">
                        <div className="flex-1">
                          <p className="text-[10px] font-bold uppercase tracking-[0.3em] text-gray-400">System Overview</p>
                          <h3 className="text-3xl md:text-4xl font-space text-white mt-2">Operational Ledger</h3>
                          <p className="text-sm text-gray-400 mt-2 max-w-xl">
                            A condensed view of activity, throughput, and output across every running batch.
                          </p>
                        </div>
                        <motion.div
                          className="grid grid-cols-2 md:grid-cols-3 gap-3 flex-1"
                          variants={cardStagger}
                          initial="hidden"
                          animate="show"
                        >
                          <StatCard label="Users"      value={stats.users}       icon={Users}       iconCls="text-white" leftBorder="border-l-purple-500" />
                          <StatCard label="Total Jobs" value={stats.totalJobs}   icon={Briefcase}   iconCls="text-white" leftBorder="border-l-purple-500" />
                          <StatCard label="Completed"  value={stats.completed}   icon={CheckCircle} iconCls="text-white" leftBorder="border-l-purple-500" />
                          <StatCard label="Processing" value={stats.processing}  icon={Clock}       iconCls="text-white" leftBorder="border-l-purple-500" />
                          <StatCard label="Failed"     value={stats.failed}      icon={XCircle}     iconCls="text-white" leftBorder="border-l-purple-500" />
                          <StatCard label="Videos"     value={stats.totalVideos} icon={Film}        iconCls="text-white" leftBorder="border-l-purple-500" />
                        </motion.div>
                      </div>
                    </section>

                    <div className="grid grid-cols-1 xl:grid-cols-2 gap-6">
                      <section className="bg-white/5 border border-white/10 rounded-3xl p-6 shadow-[0_1px_0_rgba(17,17,17,0.04)]">
                        <div className="flex items-start justify-between">
                          <div>
                            <h4 className="text-lg font-space text-white">User Activity</h4>
                            <p className="text-xs text-gray-400 mt-1">Latest accounts and job cadence.</p>
                          </div>
                          <span className="text-xs font-semibold text-white bg-white/5 border border-white/10 px-2.5 py-1 rounded-full">{stats.users ?? 0} total</span>
                        </div>

                        <div className="mt-4 space-y-3">
                          {data.users.length === 0 ? <Empty icon={Users} msg="No users found." /> :
                            recentUsers.map((user) => {
                              const uJobs = jobsByUser[user.id] || []
                              const done  = uJobs.filter(j => j.status === 'done' || j.status === 'ready').length
                              const rate  = uJobs.length ? Math.round((done / uJobs.length) * 100) : 0
                              return (
                                <div key={user.id} className="bg-white/5 rounded-2xl border border-white/10 p-4 flex flex-col sm:flex-row sm:items-center sm:justify-between gap-4">
                                  <div className="flex items-center gap-3">
                                    <div className="w-10 h-10 rounded-full bg-white/5 border border-white/10 flex items-center justify-center text-xs font-bold text-white">
                                      {user.email?.[0]?.toUpperCase()}
                                    </div>
                                    <div>
                                      <p className="text-sm font-semibold text-white">{user.email}</p>
                                      <p className="text-[11px] text-gray-400 mt-0.5">
                                        Joined {new Date(user.created_at).toLocaleDateString('en-US', { month: 'short', day: 'numeric', year: 'numeric' })}
                                      </p>
                                    </div>
                                  </div>
                                  <div className="flex items-center gap-5">
                                    <Metric value={uJobs.length} label="Jobs" />
                                    <Metric value={done} label="Done" />
                                    <Metric value={`${rate}%`} label="Rate" />
                                  </div>
                                </div>
                              )
                            })
                          }
                        </div>
                      </section>

                      <section className="bg-white/5 border border-white/10 rounded-3xl p-6 shadow-[0_1px_0_rgba(17,17,17,0.04)]">
                        <div className="flex items-start justify-between">
                          <div>
                            <h4 className="text-lg font-space text-white">Recent Jobs</h4>
                            <p className="text-xs text-gray-400 mt-1">Latest batch activity across all niches.</p>
                          </div>
                          <button
                            onClick={() => setActiveTab('jobs')}
                            className="text-xs font-semibold text-white border border-white/10 bg-white/5 px-2.5 py-1 rounded-full hover:bg-white/10/5 transition"
                          >
                            View all
                          </button>
                        </div>
                        <div className="mt-4 space-y-3">
                          {recentJobs.length === 0 ? <Empty icon={Briefcase} msg="No jobs yet." /> : (
                            recentJobs.map((job) => {
                              const n = getNiche(job.niche)
                              const s = getStatus(job)
                              return (
                                <div key={job.id} className="bg-white/5 rounded-2xl border border-white/10 p-4 flex flex-col sm:flex-row sm:items-center gap-4">
                                  <div className={`w-1.5 h-10 sm:h-12 rounded-full ${s.rail}`} />
                                  <div className="flex items-center gap-3 min-w-42.5">
                                    <div className={`w-9 h-9 rounded-xl ${n.bg} flex items-center justify-center icon-tile`}>
                                      <n.Icon className={`w-4 h-4 ${n.text}`} />
                                    </div>
                                    <div>
                                      <p className="text-sm font-semibold text-white">{n.label}</p>
                                      <span className={`inline-flex items-center gap-1.5 text-[10px] font-black uppercase tracking-wide px-2 py-0.5 rounded-full border ${s.badge}`}>
                                        <span className={`w-1.5 h-1.5 rounded-full ${s.dot} shrink-0`} />
                                        {s.label}
                                      </span>
                                    </div>
                                  </div>
                                  <div className="flex-1">
                                    <div className="h-1.5 bg-white/10 rounded-full overflow-hidden">
                                      <div className={`h-full ${n.bar} rounded-full`} style={{ width: `${job.progress || 0}%` }} />
                                    </div>
                                  </div>
                                  <div className="text-[11px] text-gray-400 min-w-40 truncate">{email(job.user_id)}</div>
                                  <div className="text-[11px] text-gray-400">{new Date(job.created_at).toLocaleDateString()}</div>
                                </div>
                              )
                            })
                          )}
                        </div>
                      </section>
                    </div>
                  </div>
                )}

                {/* ── PAYOUTS ────────────────────────────────────────────── */}
                {activeTab === 'payouts' && (
                  <div className="space-y-6">
                    {/* Summary cards */}
                    <motion.div
                      className="grid grid-cols-1 sm:grid-cols-3 gap-4"
                      variants={cardStagger} initial="hidden" animate="show"
                    >
                      <motion.div variants={cardFade} className="bg-purple-600 text-white btn-animated-border rounded-3xl p-6 flex flex-col gap-3">
                        <div className="w-10 h-10 rounded-2xl bg-white/10 flex items-center justify-center">
                          <IndianRupee className="w-5 h-5 text-white" />
                        </div>
                        <div>
                          <p className="text-[10px] uppercase tracking-[0.3em] text-gray-400">Total Received</p>
                          <p className="text-3xl font-space mt-1">
                            ₹{(payoutStats.totalINR / 100).toLocaleString('en-IN')}
                          </p>
                          {payoutStats.totalUSD > 0 && (
                            <p className="text-sm font-space mt-0.5 text-purple-200">
                              + ${(payoutStats.totalUSD / 100).toLocaleString('en-US', { minimumFractionDigits: 2 })} USD
                            </p>
                          )}
                        </div>
                      </motion.div>

                      <motion.div variants={cardFade} className="bg-white/5 border border-white/10 rounded-3xl p-6 flex flex-col gap-3">
                        <div className="w-10 h-10 rounded-2xl bg-white/5 border border-white/10 flex items-center justify-center icon-tile">
                          <CreditCard className="w-5 h-5 text-white" />
                        </div>
                        <div>
                          <p className="text-[10px] uppercase tracking-[0.3em] text-gray-400">Payments</p>
                          <p className="text-3xl font-space text-white mt-1">{payoutStats.count}</p>
                        </div>
                      </motion.div>

                      <motion.div variants={cardFade} className="bg-white/5 border border-white/10 rounded-3xl p-6 flex flex-col gap-3">
                        <div className="w-10 h-10 rounded-2xl bg-white/5 border border-white/10 flex items-center justify-center icon-tile">
                          <TrendingUp className="w-5 h-5 text-white" />
                        </div>
                        <div>
                          <p className="text-[10px] uppercase tracking-[0.3em] text-gray-400">INR Avg. / Payment</p>
                          {(() => {
                            const inrCount = payouts.filter(p => (p.currency || 'INR') === 'INR').length
                            return (
                              <p className="text-3xl font-space text-white mt-1">
                                ₹{inrCount ? Math.round(payoutStats.totalINR / inrCount / 100).toLocaleString('en-IN') : 0}
                              </p>
                            )
                          })()}
                        </div>
                      </motion.div>
                    </motion.div>

                    {/* Plan breakdown */}
                    {Object.keys(payoutStats.byPlan).length > 0 && (
                      <section className="bg-white/5 border border-white/10 rounded-3xl p-6 shadow-[0_1px_0_rgba(17,17,17,0.04)]">
                        <p className="text-[10px] uppercase tracking-[0.3em] text-gray-400">Revenue by Plan</p>
                        <h3 className="text-xl font-space text-white mt-1 mb-5">Plan Breakdown</h3>
                        <div className="space-y-3">
                          {Object.entries(payoutStats.byPlan)
                            .sort(([, a], [, b]) => (b.inr + b.usd * 84) - (a.inr + a.usd * 84))
                            .map(([plan, totals]) => {
                              const inrTotal = payoutStats.totalINR + payoutStats.totalUSD * 84
                              const planTotal = totals.inr + totals.usd * 84
                              const pct = inrTotal ? Math.round((planTotal / inrTotal) * 100) : 0
                              return (
                                <div key={plan} className="flex items-center gap-4">
                                  <div className="w-28 shrink-0">
                                    <p className="text-sm font-semibold text-white truncate">{plan}</p>
                                    <p className="text-[10px] text-gray-400">{pct}% of total</p>
                                  </div>
                                  <div className="flex-1 h-2 bg-white/10 rounded-full overflow-hidden">
                                    <motion.div
                                      initial={{ width: 0 }}
                                      animate={{ width: `${pct}%` }}
                                      transition={{ duration: 0.6, ease: 'easeOut' }}
                                      className="h-full bg-purple-600 rounded-full"
                                    />
                                  </div>
                                  <div className="text-right w-32 shrink-0">
                                    {totals.inr > 0 && (
                                      <p className="text-sm font-semibold text-white tabular-nums">₹{(totals.inr / 100).toLocaleString('en-IN')}</p>
                                    )}
                                    {totals.usd > 0 && (
                                      <p className="text-xs font-semibold text-purple-300 tabular-nums">${(totals.usd / 100).toLocaleString('en-US', { minimumFractionDigits: 2 })}</p>
                                    )}
                                  </div>
                                </div>
                              )
                            })}
                        </div>
                      </section>
                    )}

                    {/* Payment ledger */}
                    {payouts.length === 0 ? (
                      <Empty icon={IndianRupee} msg="No payments received yet." />
                    ) : (
                      <section className="bg-white/5 border border-white/10 rounded-3xl shadow-[0_1px_0_rgba(17,17,17,0.04)] overflow-hidden">
                        <div className="px-6 py-4 border-b border-white/10">
                          <p className="text-[10px] uppercase tracking-[0.3em] text-gray-400">Ledger</p>
                          <h3 className="text-xl font-space text-white mt-1">Payment History</h3>
                        </div>
                        <table className="w-full text-sm">
                          <thead>
                            <tr className="bg-white/5 border-b border-white/10">
                              {['User', 'Plan', 'Amount', 'Payment ID', 'Paid At', 'Expires', 'Status'].map(h => (
                                <th key={h} className="text-left px-6 py-3.5 text-[11px] font-bold uppercase tracking-wider text-gray-400">{h}</th>
                              ))}
                            </tr>
                          </thead>
                          <tbody className="divide-y divide-white/5">
                            {payouts.map((p, i) => (
                              <tr key={i} className="hover:bg-white/5 transition-colors">
                                <td className="px-6 py-4">
                                  <div className="flex items-center gap-3">
                                    <div className="w-8 h-8 rounded-full bg-white/5 border border-white/10 flex items-center justify-center text-xs font-bold text-white shrink-0">
                                      {p.email?.[0]?.toUpperCase()}
                                    </div>
                                    <span className="font-semibold text-white truncate max-w-44">{p.email}</span>
                                  </div>
                                </td>
                                <td className="px-6 py-4">
                                  <span className="inline-flex items-center gap-1.5 bg-white/5 border border-white/10 text-white text-xs font-semibold px-2.5 py-1 rounded-full">
                                    {p.plan}
                                  </span>
                                </td>
                                <td className="px-6 py-4 font-semibold text-white tabular-nums">
                                  {fmtAmount(p.amount, p.currency)}
                                </td>
                                <td className="px-6 py-4 text-gray-400 text-xs font-mono truncate max-w-36">{p.paymentId}</td>
                                <td className="px-6 py-4 text-gray-400 text-xs whitespace-nowrap">
                                  {new Date(p.paidAt).toLocaleDateString('en-IN', { day: 'numeric', month: 'short', year: 'numeric' })}
                                </td>
                                <td className="px-6 py-4 text-gray-400 text-xs whitespace-nowrap">
                                  {p.current_period_end
                                    ? new Date(p.current_period_end).toLocaleDateString('en-IN', { day: 'numeric', month: 'short', year: 'numeric' })
                                    : '—'}
                                </td>
                                <td className="px-6 py-4">
                                  {p.is_active ? (
                                    <span className="inline-flex items-center gap-1.5 bg-purple-600/20 border border-purple-500/30 text-purple-300 text-[10px] font-bold uppercase tracking-wide px-2.5 py-1 rounded-full">
                                      <BadgeCheck className="w-3 h-3" />
                                      Active
                                    </span>
                                  ) : (
                                    <span className="inline-flex items-center gap-1.5 bg-white/5 border border-white/10 text-gray-400 text-[10px] font-bold uppercase tracking-wide px-2.5 py-1 rounded-full">
                                      Expired
                                    </span>
                                  )}
                                </td>
                              </tr>
                            ))}
                          </tbody>
                        </table>
                      </section>
                    )}
                  </div>
                )}

                {/* ── USERS ──────────────────────────────────────────────── */}
                {activeTab === 'users' && (
                  <div className="grid grid-cols-1 xl:grid-cols-[280px_1fr] gap-6">
                    <aside className="bg-white/5 rounded-3xl border border-white/10 p-6 shadow-[0_1px_0_rgba(17,17,17,0.04)] space-y-6">
                      <div>
                        <h3 className="text-lg font-space text-white">User Directory</h3>
                        <p className="text-xs text-gray-400 mt-1">Snapshot of account health.</p>
                      </div>

                      <div className="space-y-3">
                        <div className="bg-white/5 rounded-2xl border border-white/10 p-4">
                          <p className="text-[10px] uppercase tracking-[0.3em] text-gray-400">Total Users</p>
                          <p className="text-3xl font-space text-white mt-2">{stats.users ?? 0}</p>
                        </div>
                        <div className="grid grid-cols-2 gap-3">
                          <div className="bg-white/5 rounded-2xl border border-white/10 p-4">
                            <p className="text-[10px] uppercase tracking-[0.3em] text-gray-400">Admins</p>
                            <p className="text-2xl font-space text-white mt-2">{adminCount}</p>
                          </div>
                          <div className="bg-white/5 rounded-2xl border border-white/10 p-4">
                            <p className="text-[10px] uppercase tracking-[0.3em] text-gray-400">Avg Jobs</p>
                            <p className="text-2xl font-space text-white mt-2">{avgJobs}</p>
                          </div>
                        </div>
                      </div>

                      <div>
                        <p className="text-[10px] uppercase tracking-[0.3em] text-gray-400">Recent Signups</p>
                        <div className="mt-3 space-y-2">
                          {recentUsers.slice(0, 4).map(user => (
                            <div key={user.id} className="flex items-center justify-between text-xs text-gray-400">
                              <span className="truncate max-w-37.5">{user.email}</span>
                              <span>{new Date(user.created_at).toLocaleDateString()}</span>
                            </div>
                          ))}
                        </div>
                      </div>

                      {/* Banned IPs */}
                      <div className="border-t border-white/10 pt-5">
                        <div className="flex items-center justify-between mb-3">
                          <p className="text-[10px] uppercase tracking-[0.3em] text-gray-400">Banned IPs</p>
                          <span className="text-[10px] font-bold bg-white/5 border border-white/10 text-white px-2 py-0.5 rounded-full">
                            {bannedIPs.length}
                          </span>
                        </div>
                        {banError && (
                          <p className="text-[10px] text-red-600 font-semibold mb-2">{banError}</p>
                        )}
                        {bannedIPs.length === 0 ? (
                          <p className="text-[11px] text-gray-400">No IPs banned.</p>
                        ) : (
                          <div className="space-y-2 max-h-52 overflow-y-auto pr-1">
                            {bannedIPs.map(({ ip, reason, banned_at }) => (
                              <div key={ip} className="bg-white/5 border border-white/10 rounded-xl p-3">
                                <div className="flex items-start justify-between gap-2">
                                  <div className="min-w-0">
                                    <p className="text-xs font-mono font-semibold text-white truncate">{ip}</p>
                                    {reason && <p className="text-[10px] text-gray-400 mt-0.5 truncate">{reason}</p>}
                                    {banned_at && (
                                      <p className="text-[10px] text-gray-400 mt-0.5">
                                        {new Date(banned_at).toLocaleDateString()}
                                      </p>
                                    )}
                                  </div>
                                  <button
                                    onClick={() => handleUnbanIP(ip)}
                                    disabled={banLoading === ip}
                                    title="Remove ban"
                                    className="shrink-0 w-7 h-7 rounded-lg bg-white/5 border border-white/10 flex items-center justify-center hover:bg-white/10 transition-colors disabled:opacity-50"
                                  >
                                    {banLoading === ip
                                      ? <Loader className="w-3.5 h-3.5 animate-spin text-gray-400" />
                                      : <ShieldOff className="w-3.5 h-3.5 text-gray-400" />
                                    }
                                  </button>
                                </div>
                              </div>
                            ))}
                          </div>
                        )}
                      </div>
                    </aside>

                    <section className="bg-white/5 rounded-3xl border border-white/10 shadow-[0_1px_0_rgba(17,17,17,0.04)] overflow-hidden">
                      <div className="px-6 py-4 border-b border-white/10 flex flex-wrap items-center gap-4">
                        <div className="flex-1 min-w-55">
                          <SearchBox value={userQ} onChange={setUserQ} placeholder="Search by email…" />
                        </div>
                        <span className="text-xs text-gray-400">Showing {filteredUsers.length} users</span>
                        <button
                          onClick={() => { setAdminOpen(true); setAdminEmailInput(''); setAdminAddError(''); setAdminAddSuccess('') }}
                          className="flex items-center gap-2 px-3 py-2 rounded-full text-[11px] font-semibold bg-white/5 border border-white/10 text-gray-400 hover:bg-white/10/5 transition-all"
                        >
                          <span className="w-6 h-6 rounded-lg bg-white/5 border border-white/10 flex items-center justify-center icon-tile">
                            <Shield className="w-3.5 h-3.5 text-white" />
                          </span>
                          Manage Admins
                        </button>
                        <button
                          onClick={() => { setAssignOpen(true); setAssignUserId(''); setAssignUserQ(''); setAssignPlanId('1_month'); setAssignDays(''); setAssignError(''); setAssignSuccess('') }}
                          className="flex items-center gap-2 px-3 py-2 rounded-full text-[11px] font-semibold bg-purple-600 text-white btn-animated-border hover:bg-purple-500 transition-all"
                        >
                          <span className="w-6 h-6 rounded-lg bg-white/10 flex items-center justify-center">
                            <UserPlus className="w-3.5 h-3.5" />
                          </span>
                          Assign Plan
                        </button>
                      </div>
                      <div className="overflow-x-auto">
                        <table className="w-full text-sm">
                          <thead>
                            <tr className="bg-white/5 border-b border-white/10">
                              {['User', 'Joined', 'Jobs', 'Role', 'Last IP', ''].map(h => (
                                <th key={h} className="text-left px-6 py-3.5 text-[11px] font-bold uppercase tracking-wider text-gray-400">{h}</th>
                              ))}
                            </tr>
                          </thead>
                          <tbody className="divide-y divide-gray-100">
                            {filteredUsers.map((user) => {
                              const uJobs = jobsByUser[user.id] || []
                              const adminEmails = (import.meta.env.VITE_ADMIN_EMAILS || import.meta.env.VITE_ADMIN_EMAIL || '')
                                .split(',').map(e => e.trim().toLowerCase()).filter(Boolean)
                              const isRootAdmin = adminEmails.includes((user.email || '').toLowerCase())
                              const isAdmin = isRootAdmin || user.is_admin_granted
                              const ip = user.last_ip
                              const isBanned = user.is_banned
                              return (
                                <tr key={user.id} className={`hover:bg-white/10/5 transition-colors ${isBanned ? 'opacity-60' : ''}`}>
                                  <td className="px-6 py-4">
                                    <div className="flex items-center gap-3">
                                      <div className="w-8 h-8 rounded-full bg-white/5 border border-white/10 flex items-center justify-center text-xs font-bold text-white shrink-0">
                                        {user.email?.[0]?.toUpperCase()}
                                      </div>
                                      <span className="font-semibold text-white">{user.email}</span>
                                    </div>
                                  </td>
                                  <td className="px-6 py-4 text-gray-400 text-xs whitespace-nowrap">{new Date(user.created_at).toLocaleString()}</td>
                                  <td className="px-6 py-4">
                                    <span className="inline-flex items-center justify-center min-w-7 h-7 px-2 rounded-lg bg-white/5 text-white text-xs font-bold border border-white/10">
                                      {uJobs.length}
                                    </span>
                                  </td>
                                  <td className="px-6 py-4">
                                    {isAdmin ? (
                                      <div className="flex items-center gap-2">
                                        <span className="inline-flex items-center gap-2 bg-white/5 text-white border border-white/10 text-xs font-bold px-2.5 py-1 rounded-full">
                                          <span className="w-5 h-5 rounded-md bg-white/5 border border-white/10 flex items-center justify-center icon-tile">
                                            <Shield className="w-3 h-3 text-white" />
                                          </span>
                                          {isRootAdmin ? 'Root Admin' : 'Admin'}
                                        </span>
                                        {!isRootAdmin && (
                                          <button
                                            onClick={() => handleRevokeAdmin(user.id)}
                                            disabled={adminRevokeLoading === user.id}
                                            title="Revoke admin access"
                                            className="w-6 h-6 rounded-lg bg-white/5 border border-white/10 flex items-center justify-center hover:bg-white/10 transition-colors disabled:opacity-50"
                                          >
                                            {adminRevokeLoading === user.id
                                              ? <Loader className="w-3 h-3 animate-spin text-gray-400" />
                                              : <X className="w-3 h-3 text-gray-400" />}
                                          </button>
                                        )}
                                      </div>
                                    ) : (
                                      <span className="inline-flex items-center bg-white/5 text-gray-400 border border-white/10 text-xs font-semibold px-2.5 py-1 rounded-full">
                                        User
                                      </span>
                                    )}
                                  </td>
                                  <td className="px-6 py-4">
                                    {ip ? (
                                      <span className="font-mono text-xs text-gray-400">{ip}</span>
                                    ) : (
                                      <span className="text-[11px] text-gray-300">—</span>
                                    )}
                                  </td>
                                  <td className="px-6 py-4">
                                    {!isAdmin && (
                                      isBanned ? (
                                        <button
                                          onClick={() => handleUnbanIP(ip)}
                                          disabled={banLoading === ip}
                                          className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-full text-[10px] font-semibold bg-white/5 border border-white/10 text-gray-400 hover:bg-white/10 transition-colors disabled:opacity-50 whitespace-nowrap"
                                        >
                                          {banLoading === ip ? <Loader className="w-3 h-3 animate-spin" /> : <ShieldOff className="w-3 h-3" />}
                                          Lift Ban
                                        </button>
                                      ) : (
                                        <button
                                          onClick={() => handleBanIP(ip)}
                                          disabled={!ip || banLoading === ip}
                                          title={!ip ? 'No IP on record — user must log in first' : `Ban ${ip}`}
                                          className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-full text-[10px] font-semibold bg-purple-600 text-white btn-animated-border hover:bg-purple-500 transition-colors disabled:opacity-30 disabled:cursor-not-allowed whitespace-nowrap"
                                        >
                                          {banLoading === ip ? <Loader className="w-3 h-3 animate-spin" /> : <Ban className="w-3 h-3" />}
                                          Ban IP
                                        </button>
                                      )
                                    )}
                                  </td>
                                </tr>
                              )
                            })}
                            {filteredUsers.length === 0 && (
                              <tr><td colSpan={6} className="px-6 py-12 text-center text-sm text-gray-400">No users match your search.</td></tr>
                            )}
                          </tbody>
                        </table>
                      </div>
                    </section>
                  </div>
                )}

                {/* ── JOBS ───────────────────────────────────────────────── */}
                {activeTab === 'jobs' && (
                  <div className="space-y-4">
                    <div className="bg-white/5 rounded-2xl border border-white/10 shadow-[0_1px_0_rgba(17,17,17,0.04)] p-5 space-y-4">
                      <SearchBox value={jobQ} onChange={resetJobPage(setJobQ)} placeholder="Search by niche or user…" />
                      <div className="flex flex-wrap items-center justify-between gap-3">
                        <div className="flex items-center gap-2">
                          <span className="text-[10px] font-bold text-gray-400 uppercase tracking-widest">Status</span>
                          <div className="relative">
                            <select
                              value={jobStatus}
                              onChange={(e) => resetJobPage(setJobStatus)(e.target.value)}
                              className="appearance-none rounded-full bg-white/5 border border-white/10 text-white text-[11px] font-semibold px-3 py-1.5 pr-7 focus:outline-none focus:ring-2 focus:ring-purple-500/30"
                            >
                              {['all', 'done', 'processing', 'failed', 'cancelled', 'idle'].map(s => (
                                <option key={s} value={s}>{s === 'all' ? 'All' : getStatus(s).label}</option>
                              ))}
                            </select>
                            <span className="pointer-events-none absolute right-2 top-1/2 -translate-y-1/2 text-gray-400">▾</span>
                          </div>
                        </div>
                        <div className="flex items-center gap-2">
                          <span className="text-[10px] font-bold text-gray-400 uppercase tracking-widest">Niche</span>
                          <div className="inline-flex items-center gap-1 rounded-full bg-white/5 border border-white/10 p-1">
                            {['all', 'money', 'healthy_foods', 'creepy_story_telling'].map(n => (
                              <FilterBtn key={n} label={n === 'all' ? 'All' : getNiche(n).label} active={jobNiche === n} onClick={() => { resetJobPage(setJobNiche)(n) }} />
                            ))}
                          </div>
                        </div>
                      </div>
                    </div>

                    {pagedJobs.length === 0 ? (
                      <Empty icon={Briefcase} msg="No jobs match your filters." />
                    ) : (
                      <div className="space-y-3">
                        {pagedJobs.map((job) => {
                          const n = getNiche(job.niche)
                          const s = getStatus(job)
                          return (
                            <div key={job.id} className="bg-white/5 rounded-2xl border border-white/10 p-4 flex flex-col lg:flex-row lg:items-center gap-4">
                              <div className={`w-1.5 h-10 lg:h-12 rounded-full ${s.rail}`} />
                              <div className="flex items-center gap-3 min-w-45">
                                <div className={`w-9 h-9 rounded-xl ${n.bg} flex items-center justify-center shrink-0 icon-tile`}>
                                  <n.Icon className={`w-4 h-4 ${n.text}`} />
                                </div>
                                <div>
                                  <p className="text-sm font-semibold text-white">{n.label}</p>
                                  <p className="text-[11px] text-gray-400 truncate max-w-55">{email(job.user_id)}</p>
                                </div>
                              </div>
                              <div className="flex-1">
                                <div className="flex items-center gap-3">
                                  <div className="h-1.5 w-full bg-white/10 rounded-full overflow-hidden">
                                    <div className={`h-full ${n.bar} rounded-full`} style={{ width: `${job.progress || 0}%` }} />
                                  </div>
                                  <span className="text-[11px] font-bold text-gray-400 w-10 tabular-nums text-right">{job.progress || 0}%</span>
                                </div>
                              </div>
                              <div className="flex items-center gap-3">
                                <span className={`inline-flex items-center gap-1.5 text-[10px] font-black uppercase tracking-wide px-2.5 py-1 rounded-full border ${s.badge}`}>
                                  <span className={`w-1.5 h-1.5 rounded-full ${s.dot} shrink-0`} />
                                  {s.label}
                                </span>
                                <span className="text-[11px] text-gray-400">{new Date(job.created_at).toLocaleDateString()}</span>
                                {(job.status === 'processing' || job.status === 'idle') && (
                                  <button
                                    onClick={() => handleCancelSystemJob(job.id)}
                                    disabled={cancellingSystemJobId === job.id}
                                    className="ml-2 w-7 h-7 rounded-lg bg-red-500/10 text-red-500 hover:bg-red-500/20 flex items-center justify-center transition-colors disabled:opacity-50"
                                    title="Cancel / Delete Job"
                                  >
                                    {cancellingSystemJobId === job.id ? <Loader className="w-3.5 h-3.5 animate-spin" /> : <X className="w-3.5 h-3.5" />}
                                  </button>
                                )}
                              </div>
                            </div>
                          )
                        })}
                      </div>
                    )}

                    {filteredJobs.length > PAGE_SIZE && (
                      <div className="bg-white/5 rounded-2xl border border-white/10 overflow-hidden shadow-[0_1px_0_rgba(17,17,17,0.04)]">
                        <Pagination page={jobPage} total={filteredJobs.length} onChange={setJobPage} />
                      </div>
                    )}
                  </div>
                )}

              </motion.div>
            </AnimatePresence>
          )}
        </div>
      </main>

      {/* YouTube upload approval panel — YouTube OAuth disabled
      <AnimatePresence>
        {approvalOpen && (
          <motion.div
            initial={{ opacity: 0, y: 12 }}
            animate={{ opacity: 1, y: 0 }}
            exit={{ opacity: 0, y: 12 }}
            className="fixed bottom-6 right-6 left-6 md:left-auto md:w-105 z-50"
          >
            <div className="bg-white border border-gray-200 rounded-3xl p-5 shadow-[0_20px_40px_rgba(17,17,17,0.18)] space-y-4">
              <div className="flex items-start justify-between gap-3">
                <div>
                  <p className="text-[10px] uppercase tracking-[0.3em] text-gray-500">YouTube</p>
                  <h3 className="text-lg font-semibold text-[#111111]">Approve metadata + upload</h3>
                </div>
                <button
                  onClick={() => setApprovalOpen(false)}
                  className="w-8 h-8 rounded-full border border-gray-200 flex items-center justify-center text-gray-400 hover:text-[#111111]"
                >
                  <X className="w-4 h-4" />
                </button>
              </div>

              <div className="rounded-2xl border border-gray-200 bg-gray-50 px-4 py-3">
                {youtubeAuth.connected ? (
                  <div className="flex items-center justify-between gap-2">
                    <div>
                      <p className="text-[10px] uppercase tracking-[0.25em] text-gray-400">Connected</p>
                      <p className="text-sm font-semibold text-[#111111]">
                        {youtubeAuth.channel_title || 'YouTube Channel'}
                      </p>
                    </div>
                    <div className="flex items-center gap-2">
                      <button
                        onClick={handleConnectYoutube}
                        className="px-2.5 py-1.5 rounded-xl border border-gray-200 text-[9px] font-semibold uppercase tracking-[0.2em] text-gray-500 hover:text-[#111111]"
                      >
                        Switch
                      </button>
                      <span className="text-[10px] font-semibold uppercase tracking-[0.2em] text-green-600">Ready</span>
                    </div>
                  </div>
                ) : (
                  <div className="flex items-center justify-between gap-3">
                    <div>
                      <p className="text-[10px] uppercase tracking-[0.25em] text-gray-400">Status</p>
                      <p className="text-sm font-semibold text-[#111111]">Not connected</p>
                    </div>
                    <button
                      onClick={handleConnectYoutube}
                      className="px-3 py-2 rounded-xl border border-gray-200 text-[10px] font-semibold uppercase tracking-[0.2em] text-gray-500 hover:text-[#111111]"
                    >
                      Connect
                    </button>
                  </div>
                )}
              </div>

              <div className="space-y-3">
                <div className="flex items-center justify-between">
                  <p className="text-[10px] uppercase tracking-[0.25em] text-gray-400">Metadata Preview</p>
                  <span className={`text-[10px] font-semibold uppercase tracking-[0.2em] ${uploadDone ? 'text-green-600' : uploadFailed ? 'text-rose-600' : 'text-gray-500'}`}>
                    {uploadStatusLabel}
                  </span>
                </div>

                {metadataLoading ? (
                  <div className="space-y-2">
                    <div className="h-3 w-3/4 bg-gray-100 rounded-full animate-pulse" />
                    <div className="h-3 w-full bg-gray-100 rounded-full animate-pulse" />
                    <div className="h-3 w-2/3 bg-gray-100 rounded-full animate-pulse" />
                  </div>
                ) : metadataError ? (
                  <div className="rounded-xl border border-rose-200 bg-rose-50 px-4 py-3 text-[11px] text-rose-700 font-semibold">
                    {metadataError}
                  </div>
                ) : metadata ? (
                  <div className="space-y-2">
                    <div>
                      <p className="text-xs font-semibold text-[#111111] truncate">{metadata.title}</p>
                      <p className="text-[11px] text-gray-500 line-clamp-3 mt-1">{metadata.description}</p>
                    </div>
                    {Array.isArray(metadata.tags) && metadata.tags.length > 0 && (
                      <div className="flex flex-wrap gap-2">
                        {metadata.tags.slice(0, 8).map(tag => (
                          <span key={tag} className="px-2 py-1 rounded-full text-[9px] uppercase tracking-[0.2em] text-gray-500 bg-gray-100 border border-gray-200">
                            {tag}
                          </span>
                        ))}
                      </div>
                    )}
                  </div>
                ) : (
                  <p className="text-[11px] text-gray-400">Metadata not available yet.</p>
                )}
              </div>

              {uploadError && (
                <div className="rounded-xl border border-amber-200 bg-amber-50 px-4 py-3 text-[11px] text-amber-800 font-semibold">
                  {uploadError}
                </div>
              )}

              <div className="flex flex-col gap-2">
                <button
                  onClick={handleYoutubeUpload}
                  disabled={uploadPending || metadataLoading || !metadata || !youtubeAuth.connected}
                  className="w-full px-4 py-3 rounded-2xl bg-[#111111] text-white text-xs font-semibold uppercase tracking-[0.2em] flex items-center justify-center gap-2 disabled:opacity-50 disabled:cursor-not-allowed"
                >
                  {uploadPending ? (
                    <RefreshCw className="w-4 h-4 animate-spin" />
                  ) : (
                    <UploadCloud className="w-4 h-4" />
                  )}
                  {uploadDone ? 'Uploaded' : uploadFailed ? 'Retry Upload' : uploadReady ? 'Approve + Upload' : 'Upload to YouTube'}
                </button>
                {uploadUrl && (
                  <a
                    href={uploadUrl}
                    target="_blank"
                    rel="noreferrer"
                    className="w-full px-4 py-2 rounded-2xl border border-gray-200 text-[10px] font-semibold uppercase tracking-[0.2em] text-gray-500 hover:text-[#111111] flex items-center justify-center gap-2"
                  >
                    <Link2 className="w-3 h-3" />
                    View on YouTube
                  </a>
                )}
              </div>
            </div>
          </motion.div>
        )}
      </AnimatePresence>

      */}
      {/* ── Manage Admins Modal ───────────────────────────────────────── */}
      <AnimatePresence>
        {adminOpen && (
          <motion.div
            initial={{ opacity: 0 }}
            animate={{ opacity: 1 }}
            exit={{ opacity: 0 }}
            className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-black/60 backdrop-blur-sm"
            onClick={(e) => { if (e.target === e.currentTarget) { setAdminOpen(false); setAdminRevokeError(''); setAdminRevokeSuccess('') } }}
          >
            <motion.div
              initial={{ opacity: 0, scale: 0.95, y: 16 }}
              animate={{ opacity: 1, scale: 1, y: 0 }}
              exit={{ opacity: 0, scale: 0.95, y: 8 }}
              transition={{ duration: 0.2, ease: [0.16, 1, 0.3, 1] }}
              className="bg-[#0c0c0c] border border-white/10 rounded-3xl shadow-[0_32px_80px_rgba(0,0,0,0.5)] w-full max-w-lg overflow-hidden"
            >
              {/* Header */}
              <div className="flex items-center justify-between px-6 py-5 border-b border-white/10">
                <div className="flex items-center gap-3">
                  <div className="w-9 h-9 rounded-xl bg-purple-600/20 border border-purple-500/30 flex items-center justify-center">
                    <Shield className="w-4 h-4 text-purple-400" />
                  </div>
                  <div>
                    <p className="text-[10px] uppercase tracking-[0.3em] text-gray-500">Access Control</p>
                    <h3 className="text-base font-semibold font-space text-white leading-tight">Manage Admins</h3>
                  </div>
                </div>
                <button
                  onClick={() => { setAdminOpen(false); setAdminRevokeError(''); setAdminRevokeSuccess('') }}
                  className="w-8 h-8 rounded-xl bg-white/5 border border-white/10 flex items-center justify-center hover:bg-white/10 transition-colors"
                >
                  <X className="w-4 h-4 text-gray-400" />
                </button>
              </div>

              <div className="p-6 space-y-6">
                {/* Granted admins list */}
                {data && (() => {
                  const rootEmails = (import.meta.env.VITE_ADMIN_EMAILS || import.meta.env.VITE_ADMIN_EMAIL || '')
                    .split(',').map(e => e.trim().toLowerCase()).filter(Boolean)
                  const grantedAdmins = data.users.filter(u => u.is_admin_granted && !rootEmails.includes((u.email || '').toLowerCase()))
                  return (
                    <div>
                      <div className="flex items-center justify-between mb-3">
                        <p className="text-[10px] uppercase tracking-[0.3em] font-semibold text-gray-400">Granted Admins</p>
                        <span className="text-[10px] font-bold bg-white/5 border border-white/10 text-white px-2 py-0.5 rounded-full">{grantedAdmins.length}</span>
                      </div>
                      {grantedAdmins.length === 0 ? (
                        <div className="flex items-center gap-3 px-4 py-4 bg-white/5 border border-white/10 rounded-2xl">
                          <div className="w-7 h-7 rounded-lg bg-white/5 border border-white/10 flex items-center justify-center shrink-0">
                            <Shield className="w-3.5 h-3.5 text-gray-400" />
                          </div>
                          <p className="text-sm text-gray-400">No additional admins granted yet.</p>
                        </div>
                      ) : (
                        <div className="space-y-2 max-h-52 overflow-y-auto pr-1">
                          {grantedAdmins.map(u => (
                            <div key={u.id} className="flex items-center justify-between bg-white/5 border border-white/10 rounded-2xl px-4 py-3 gap-3">
                              <div className="flex items-center gap-3 min-w-0">
                                <div className="w-8 h-8 rounded-full bg-purple-600/20 border border-purple-500/20 flex items-center justify-center text-xs font-bold text-purple-300 shrink-0">
                                  {u.email?.[0]?.toUpperCase()}
                                </div>
                                <div className="min-w-0">
                                  <p className="text-sm font-semibold text-white truncate">{u.email}</p>
                                  <p className="text-[10px] text-gray-500 mt-0.5">Admin · Granted access</p>
                                </div>
                              </div>
                              <button
                                onClick={() => handleRevokeAdmin(u.id)}
                                disabled={adminRevokeLoading === u.id}
                                className="shrink-0 flex items-center gap-1.5 px-3 py-1.5 rounded-xl text-[10px] font-semibold bg-red-500/10 border border-red-500/20 text-red-400 hover:bg-red-500/20 hover:border-red-500/40 transition-all disabled:opacity-50 whitespace-nowrap"
                              >
                                {adminRevokeLoading === u.id
                                  ? <Loader className="w-3 h-3 animate-spin" />
                                  : <ShieldOff className="w-3 h-3" />}
                                Revoke
                              </button>
                            </div>
                          ))}
                        </div>
                      )}

                      {/* Revoke feedback */}
                      {adminRevokeError && (
                        <div className="mt-3 flex items-center gap-2 px-4 py-3 rounded-2xl bg-red-500/10 border border-red-500/20 text-red-400 text-xs font-semibold">
                          <AlertCircle className="w-3.5 h-3.5 shrink-0" /> {adminRevokeError}
                        </div>
                      )}
                      {adminRevokeSuccess && (
                        <div className="mt-3 flex items-center gap-2 px-4 py-3 rounded-2xl bg-green-500/10 border border-green-500/20 text-green-400 text-xs font-semibold">
                          <CheckCircle className="w-3.5 h-3.5 shrink-0" /> {adminRevokeSuccess}
                        </div>
                      )}
                    </div>
                  )
                })()}

                {/* Grant new admin */}
                <div className="border-t border-white/10 pt-5 space-y-3">
                  <div>
                    <p className="text-[10px] uppercase tracking-[0.3em] font-semibold text-gray-400 mb-1">Grant Admin Access</p>
                    <p className="text-xs text-gray-500">User must already have an account. Access takes effect on their next sign-in.</p>
                  </div>
                  <div className="flex gap-2">
                    <input
                      value={adminEmailInput}
                      onChange={e => { setAdminEmailInput(e.target.value); setAdminAddError(''); setAdminAddSuccess('') }}
                      onKeyDown={e => e.key === 'Enter' && handleAddAdmin()}
                      placeholder="user@example.com"
                      type="email"
                      className="flex-1 px-4 py-2.5 text-sm bg-white/5 border border-white/10 rounded-xl text-white focus:outline-none focus:border-purple-500/50 focus:ring-2 focus:ring-purple-500/20 transition-all placeholder:text-gray-500"
                    />
                    <button
                      onClick={handleAddAdmin}
                      disabled={!adminEmailInput.trim() || adminAddLoading}
                      className="flex items-center gap-2 px-4 py-2.5 rounded-xl text-sm font-semibold bg-purple-600 text-white hover:bg-purple-500 disabled:opacity-40 disabled:cursor-not-allowed transition-all whitespace-nowrap"
                    >
                      {adminAddLoading ? <Loader className="w-4 h-4 animate-spin" /> : <Shield className="w-4 h-4" />}
                      Grant
                    </button>
                  </div>

                  {adminAddError && (
                    <div className="flex items-center gap-2 px-4 py-3 rounded-2xl bg-red-500/10 border border-red-500/20 text-red-400 text-xs font-semibold">
                      <AlertCircle className="w-3.5 h-3.5 shrink-0" /> {adminAddError}
                    </div>
                  )}
                  {adminAddSuccess && (
                    <div className="flex items-center gap-2 px-4 py-3 rounded-2xl bg-green-500/10 border border-green-500/20 text-green-400 text-xs font-semibold">
                      <CheckCircle className="w-3.5 h-3.5 shrink-0" /> {adminAddSuccess}
                    </div>
                  )}
                </div>
              </div>
            </motion.div>
          </motion.div>
        )}
      </AnimatePresence>

      {/* ── Assign Plan Modal ──────────────────────────────────────────── */}
      <AnimatePresence>
        {assignOpen && (
          <motion.div
            initial={{ opacity: 0 }}
            animate={{ opacity: 1 }}
            exit={{ opacity: 0 }}
            className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-black/60 backdrop-blur-sm"
            onClick={(e) => { if (e.target === e.currentTarget) setAssignOpen(false) }}
          >
            <motion.div
              initial={{ opacity: 0, scale: 0.95, y: 16 }}
              animate={{ opacity: 1, scale: 1, y: 0 }}
              exit={{ opacity: 0, scale: 0.95, y: 8 }}
              transition={{ duration: 0.2, ease: [0.16, 1, 0.3, 1] }}
              className="bg-[#0c0c0c] border border-white/10 rounded-3xl shadow-[0_32px_80px_rgba(0,0,0,0.5)] w-full max-w-lg overflow-hidden"
            >
              {/* Header */}
              <div className="flex items-center justify-between px-6 py-5 border-b border-white/10">
                <div className="flex items-center gap-3">
                  <div className="w-9 h-9 rounded-xl bg-purple-600/20 border border-purple-500/30 flex items-center justify-center">
                    <UserPlus className="w-4 h-4 text-purple-400" />
                  </div>
                  <div>
                    <p className="text-[10px] uppercase tracking-[0.3em] text-gray-500">Billing</p>
                    <h3 className="text-base font-semibold font-space text-white leading-tight">Assign Plan</h3>
                  </div>
                </div>
                <button
                  onClick={() => setAssignOpen(false)}
                  className="w-8 h-8 rounded-xl bg-white/5 border border-white/10 flex items-center justify-center hover:bg-white/10 transition-colors"
                >
                  <X className="w-4 h-4 text-gray-400" />
                </button>
              </div>

              <div className="p-6 space-y-5">
                {/* User selector */}
                <div>
                  <label className="text-[10px] uppercase tracking-[0.3em] font-semibold text-gray-400 block mb-2">Select User</label>
                  <div className="relative">
                    <div className="absolute left-3 top-1/2 -translate-y-1/2 pointer-events-none">
                      <Search className="w-3.5 h-3.5 text-gray-500" />
                    </div>
                    <input
                      value={assignUserQ}
                      onChange={e => { setAssignUserQ(e.target.value); setAssignUserId('') }}
                      placeholder="Search by email…"
                      className="w-full pl-9 pr-4 py-2.5 text-sm bg-white/5 border border-white/10 rounded-xl text-white focus:outline-none focus:border-purple-500/50 focus:ring-2 focus:ring-purple-500/20 transition-all placeholder:text-gray-500"
                    />
                    {assignUserQ && !assignUserId && data?.users && (
                      <div className="absolute left-0 right-0 top-full mt-1.5 bg-[#111] border border-white/10 rounded-2xl shadow-[0_12px_32px_rgba(0,0,0,0.4)] z-10 max-h-44 overflow-y-auto">
                        {data.users
                          .filter(u => u.email?.toLowerCase().includes(assignUserQ.toLowerCase()))
                          .slice(0, 8)
                          .map(u => (
                            <button
                              key={u.id}
                              onClick={() => { setAssignUserId(u.id); setAssignUserQ(u.email) }}
                              className="w-full text-left px-4 py-2.5 text-sm text-white hover:bg-white/5 transition-colors first:rounded-t-2xl last:rounded-b-2xl flex items-center gap-3"
                            >
                              <span className="w-7 h-7 rounded-full bg-purple-600/20 border border-purple-500/20 flex items-center justify-center text-[10px] font-bold text-purple-300 shrink-0">
                                {u.email?.[0]?.toUpperCase()}
                              </span>
                              <span className="truncate">{u.email}</span>
                            </button>
                          ))}
                        {data.users.filter(u => u.email?.toLowerCase().includes(assignUserQ.toLowerCase())).length === 0 && (
                          <p className="px-4 py-3 text-sm text-gray-500">No users found.</p>
                        )}
                      </div>
                    )}
                  </div>
                  {assignUserId && (
                    <p className="mt-2 text-[11px] text-green-400 font-semibold flex items-center gap-1.5">
                      <CheckCircle className="w-3.5 h-3.5" /> User selected
                    </p>
                  )}
                </div>

                {/* Plan selector */}
                <div>
                  <label className="text-[10px] uppercase tracking-[0.3em] font-semibold text-gray-400 block mb-2">Select Plan</label>
                  <div className="grid grid-cols-2 gap-2">
                    {PLAN_OPTIONS.map(p => (
                      <button
                        key={p.id}
                        onClick={() => setAssignPlanId(p.id)}
                        className={`p-4 rounded-2xl border text-left transition-all ${
                          assignPlanId === p.id
                            ? 'border-purple-500/50 bg-purple-600/10 shadow-[0_0_0_1px_rgba(147,51,234,0.3)]'
                            : 'border-white/10 bg-white/5 hover:bg-white/8 hover:border-white/20'
                        }`}
                      >
                        <div className="flex items-center justify-between mb-2">
                          <p className="text-sm font-semibold text-white">{p.name}</p>
                          {assignPlanId === p.id && (
                            <span className="w-4 h-4 rounded-full bg-purple-600 flex items-center justify-center shrink-0">
                              <CheckCircle className="w-2.5 h-2.5 text-white" />
                            </span>
                          )}
                        </div>
                        <p className="text-base font-bold text-white tabular-nums">{p.price}</p>
                        <p className="text-[10px] text-gray-500 mt-0.5 uppercase tracking-[0.15em]">{p.label}</p>
                      </button>
                    ))}
                  </div>
                </div>

                {/* Optional duration override */}
                <div>
                  <label className="text-[10px] uppercase tracking-[0.3em] font-semibold text-gray-400 block mb-2">
                    Custom Duration <span className="normal-case tracking-normal font-normal text-gray-500">(optional — overrides plan default)</span>
                  </label>
                  <div className="relative">
                    <div className="absolute left-3 top-1/2 -translate-y-1/2 pointer-events-none">
                      <Calendar className="w-3.5 h-3.5 text-gray-500" />
                    </div>
                    <input
                      type="number"
                      value={assignDays}
                      onChange={e => setAssignDays(e.target.value)}
                      placeholder={`Default: ${PLAN_OPTIONS.find(p => p.id === assignPlanId)?.label || '30 days'}`}
                      min="1"
                      className="w-full pl-9 pr-4 py-2.5 text-sm bg-white/5 border border-white/10 rounded-xl text-white focus:outline-none focus:border-purple-500/50 focus:ring-2 focus:ring-purple-500/20 transition-all placeholder:text-gray-500"
                    />
                  </div>
                </div>

                {/* Feedback */}
                {assignError && (
                  <div className="flex items-center gap-2 px-4 py-3 rounded-2xl bg-red-500/10 border border-red-500/20 text-red-400 text-xs font-semibold">
                    <AlertCircle className="w-3.5 h-3.5 shrink-0" />
                    {assignError}
                  </div>
                )}
                {assignSuccess && (
                  <div className="flex items-center gap-2 px-4 py-3 rounded-2xl bg-green-500/10 border border-green-500/20 text-green-400 text-xs font-semibold">
                    <CheckCircle className="w-3.5 h-3.5 shrink-0" />
                    {assignSuccess}
                  </div>
                )}

                {/* Actions */}
                <div className="flex gap-3 pt-1">
                  <button
                    onClick={() => setAssignOpen(false)}
                    className="flex-1 py-3 rounded-2xl border border-white/10 text-sm font-semibold text-gray-400 bg-white/5 hover:bg-white/10 transition-all"
                  >
                    Cancel
                  </button>
                  <button
                    onClick={handleAssignPlan}
                    disabled={!assignUserId || !assignPlanId || assignLoading}
                    className="flex-1 py-3 rounded-2xl text-sm font-semibold text-white bg-purple-600 hover:bg-purple-500 disabled:opacity-40 disabled:cursor-not-allowed transition-all flex items-center justify-center gap-2"
                  >
                    {assignLoading
                      ? <><Loader className="w-4 h-4 animate-spin" /> Assigning…</>
                      : <><UserPlus className="w-4 h-4" /> Assign Plan</>
                    }
                  </button>
                </div>
              </div>
            </motion.div>
          </motion.div>
        )}
      </AnimatePresence>

      {/* ── Floating video preview modal ── */}
      <VideoPreviewModal
        open={adminPreviewOpen}
        onClose={closeAdminPreview}
        loading={!!previewingJobId}
        videoUrl={adminPreviewData?.url ?? null}
        title={adminPreviewData?.job?.template || 'Generated Video'}
        subtitle={nicheConfig[adminPreviewData?.job?.niche]?.label}
        onDownload={adminPreviewData?.url ? async () => {
          const url = adminPreviewData.url
          const job = adminPreviewData.job
          try {
            const response = await fetch(url)
            const blob = await response.blob()
            const blobUrl = URL.createObjectURL(blob)
            const a = document.createElement('a')
            a.href = blobUrl
            a.download = `video_${job?.id || Date.now()}.mp4`
            document.body.appendChild(a)
            a.click()
            document.body.removeChild(a)
            URL.revokeObjectURL(blobUrl)
          } catch {
            const a = document.createElement('a')
            a.href = url
            a.download = `video_${job?.id || Date.now()}.mp4`
            document.body.appendChild(a)
            a.click()
            document.body.removeChild(a)
          }
        } : null}
      />
      </div>
    </div>
  )
}

// ─── Tiny metric display ──────────────────────────────────────────────────────
function Metric({ value, label, cls = '' }) {
  return (
    <div className="text-center">
      <p className={`text-[16px] font-semibold leading-none tabular-nums text-white ${cls}`}>{value}</p>
      <p className="text-[10px] font-semibold text-gray-400 uppercase tracking-[0.2em] mt-0.5">{label}</p>
    </div>
  )
}
