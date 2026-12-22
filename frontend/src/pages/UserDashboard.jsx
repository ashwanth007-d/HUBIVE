import { useEffect, useRef, useState } from 'react'
import Logo from '../components/Logo'
import {
  Wallet,
  Leaf,
  Ghost,
  Download,
  RefreshCw,
  CheckCircle,
  Clock,
  AlertCircle,
  LogOut,
  User,
  CreditCard,
  ShieldCheck,
  Sparkles,
  Film,
} from 'lucide-react'
import { motion, AnimatePresence } from 'framer-motion'
import axios from 'axios'
import { useAuth } from '../context/AuthContext'
import { useNavigate } from 'react-router-dom'
import { API_URL, getVideoPresignedUrl } from '../lib/api'

const API = API_URL

const Niches = [
  {
    id: 'money',
    title: 'Money & Wealth',
    desc: 'Finance hacks, wealth engineering, and the millionare mindset.',
    icon: Wallet,
  },
  {
    id: 'healthy_foods',
    title: 'Healthy Foods',
    desc: 'Nutrition alchemy, longevity recipes, and wellness transformations.',
    icon: Leaf,
  },
  {
    id: 'creepy_story_telling',
    title: 'Creepy Stories',
    desc: 'Urban legends, deep-web mysteries, and psychological horror.',
    icon: Ghost,
  },
  // {
  //   id: 'custom',
  //   title: 'Custom',
  //   desc: 'Generate a video based on your exact ideas and prompt.',
  //   icon: Sparkles,
  // },
]

function BillingSkeleton() {
  return (
    <section className="bg-white/5 border border-white/10 rounded-[32px] p-6 md:p-8 shadow-[0_1px_0_rgba(17,17,17,0.04)] animate-pulse">
      <div className="h-3 w-32 rounded-full bg-[#efe4d6]" />
      <div className="h-10 w-72 rounded-2xl bg-[#efe4d6] mt-4" />
      <div className="grid grid-cols-1 lg:grid-cols-[320px_1fr] gap-6 mt-6">
        <div className="h-60 rounded-3xl bg-[#050505] border border-white/10" />
        <div className="grid grid-cols-1 xl:grid-cols-3 gap-4">
          {Array.from({ length: 3 }).map((_, index) => (
            <div key={index} className="h-72 rounded-3xl bg-[#050505] border border-white/10" />
          ))}
        </div>
      </div>
    </section>
  )
}

function formatBillingDate(value) {
  if (!value) return 'Not available yet'

  try {
    return new Date(value).toLocaleDateString('en-US', {
      month: 'short',
      day: 'numeric',
      year: 'numeric',
    })
  } catch {
    return 'Not available yet'
  }
}

function loadRazorpayScript() {
  return new Promise((resolve) => {
    if (window.Razorpay) {
      resolve(true)
      return
    }

    const existing = document.querySelector('script[data-razorpay="checkout"]')
    if (existing) {
      existing.addEventListener('load', () => resolve(true), { once: true })
      existing.addEventListener('error', () => resolve(false), { once: true })
      return
    }

    const script = document.createElement('script')
    script.src = 'https://checkout.razorpay.com/v1/checkout.js'
    script.async = true
    script.dataset.razorpay = 'checkout'
    script.onload = () => resolve(true)
    script.onerror = () => resolve(false)
    document.body.appendChild(script)
  })
}

export default function UserDashboard() {
  const [selectedNiche, setSelectedNiche] = useState(Niches[0])
  const [topic, setTopic] = useState('')
  const [customTopic, setCustomTopic] = useState('')
  const [hotTopics, setHotTopics] = useState([])
  const [topicsLoading, setTopicsLoading] = useState(false)
  const [status, setStatus] = useState('idle')
  const [progress, setProgress] = useState(0)
  const [downloadUrl, setDownloadUrl] = useState('')
  const [error, setError] = useState(null)
  const [showAllTopics, setShowAllTopics] = useState(false)
  const [activeJobId, setActiveJobId] = useState(null)
  const [cancelPending, setCancelPending] = useState(false)
  const [cancelError, setCancelError] = useState(null)
  const [queuePosition, setQueuePosition] = useState(0)
  const [estimatedWait, setEstimatedWait] = useState(0)
  const [historyDownloadingId, setHistoryDownloadingId] = useState(null)
  const pollRef = useRef(null)
  const pollFailureCountRef = useRef(0)
  const activeJobIdRef = useRef(null)

  const [billingPlans, setBillingPlans] = useState([])
  const [billingCurrentPlan, setBillingCurrentPlan] = useState(null)
  const [billingLoading, setBillingLoading] = useState(true)
  const [billingError, setBillingError] = useState('')
  const [billingMessage, setBillingMessage] = useState('')
  const [razorpayConfigured, setRazorpayConfigured] = useState(false)
  const [checkoutPlanId, setCheckoutPlanId] = useState('')
  const [dailyUsage, setDailyUsage] = useState({ used: 0, limit: 5, remaining: 5 })
  const [freeTrial, setFreeTrial] = useState({ trial_used: 0, trial_limit: 3, trial_remaining: 3, trial_exhausted: false, has_active_plan: false })
  const [myVideos, setMyVideos] = useState([])
  const [videosLoading, setVideosLoading] = useState(true)

  const { user, session, signOut } = useAuth()
  const navigate = useNavigate()

  const authHeaders = () => ({
    Authorization: `Bearer ${session?.access_token}`,
    'X-Timezone-Offset': String(new Date().getTimezoneOffset()),
  })

  const clearStatusPoll = () => {
    if (pollRef.current) {
      clearInterval(pollRef.current)
      pollRef.current = null
    }
    pollFailureCountRef.current = 0
  }

  const resetRunState = () => {
    clearStatusPoll()
    setStatus('idle')
    setProgress(0)
    setDownloadUrl('')
    setError(null)
    setQueuePosition(0)
    setEstimatedWait(0)
    setActiveJobId(null)
    activeJobIdRef.current = null
    setCancelPending(false)
    setCancelError(null)
  }

  const loadBilling = async (silent = false) => {
    if (!session?.access_token) return
    if (!silent) setBillingLoading(true)
    setBillingError('')

    try {
      const res = await axios.get(`${API}/api/billing/plans`, { headers: authHeaders() })
      setBillingPlans(res.data.plans || [])
      setBillingCurrentPlan(res.data.current_plan || null)
      setRazorpayConfigured(Boolean(res.data.razorpay_configured))
    } catch (err) {
      setBillingError(err.response?.data?.detail || 'Failed to load billing details.')
    } finally {
      if (!silent) setBillingLoading(false)
    }
  }

  const loadDailyUsage = async () => {
    if (!session?.access_token) return
    try {
      const res = await axios.get(`${API}/api/usage/today`, { headers: authHeaders() })
      setDailyUsage(res.data)
    } catch { /* silent */ }
  }

  const loadFreeTrial = async () => {
    if (!session?.access_token) return
    try {
      const res = await axios.get(`${API}/api/free-trial/status`, { headers: authHeaders() })
      setFreeTrial(res.data)
    } catch { /* silent */ }
  }

  const loadMyVideos = async () => {
    if (!session?.access_token) return
    setVideosLoading(true)
    try {
      const res = await axios.get(`${API}/api/my-videos`, { headers: authHeaders() })
      setMyVideos(res.data.videos || [])
    } catch { /* silent */ } finally {
      setVideosLoading(false)
    }
  }

  useEffect(() => {
    if (!session?.access_token) return
    loadBilling()
    loadDailyUsage()
    loadMyVideos()
    loadFreeTrial()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [session?.access_token])

  useEffect(() => {
    setTopic('')
    setCustomTopic('')
    setShowAllTopics(false)
    setTopicsLoading(true)
    axios.get(`${API}/api/templates/${selectedNiche.id}`)
      .then(res => setHotTopics(res.data.templates || []))
      .catch(() => setHotTopics([]))
      .finally(() => setTopicsLoading(false))
  }, [selectedNiche.id])

  const handleSignOut = async () => {
    await signOut()
    navigate('/login')
  }

  const fetchPresignedUrl = async (jobId) => {
    try {
      const res = await getVideoPresignedUrl(jobId, authHeaders())
      return res.data?.url || ''
    } catch {
      return ''
    }
  }

  const startProduction = async () => {
    if (!selectedNiche) return
    clearStatusPoll()
    setStatus('generating')
    setProgress(5)
    setError(null)
    setCancelError(null)
    setQueuePosition(0)
    setEstimatedWait(0)
    setActiveJobId(null)
    activeJobIdRef.current = null

    const finalTopic = customTopic.trim() || topic || ""

    try {
      const generateRes = await axios.post(
        `${API}/api/generate`,
        { niche: selectedNiche.id, template: finalTopic },
        { headers: authHeaders() },
      )
      if (generateRes.data?.status === 'complete') {
        setProgress(100)
        if (generateRes.data?.job_id) {
          const url = await fetchPresignedUrl(generateRes.data.job_id)
          if (url) setDownloadUrl(url)
        } else if (generateRes.data?.url) {
          setDownloadUrl(generateRes.data.url)
        }
        setStatus('complete')
        loadDailyUsage()
        loadMyVideos()
        loadFreeTrial()
        return
      }

      const jobId = generateRes.data.job_id
      if (!jobId) {
        setError('Failed to start production: no job id was returned.')
        setStatus('error')
        return
      }
      setActiveJobId(jobId)
      activeJobIdRef.current = jobId
      let emptyReadyAttempts = 0

      pollRef.current = setInterval(async () => {
        try {
          const res = await axios.get(`${API}/api/status/job/${jobId}`, { headers: authHeaders() })
          const data = res.data
          pollFailureCountRef.current = 0

          if (data.status === 'cancelled') {
            clearStatusPoll()
            setProgress(data.progress || progress)
            setError(data.error || 'Video Cancelled in Mid-of-Generation')
            setStatus('cancelled')
            setActiveJobId(null)
            activeJobIdRef.current = null
          } else if (data.status === 'ready') {
            const url = await fetchPresignedUrl(jobId)
            if (url) {
              clearStatusPoll()
              setProgress(100)
              setDownloadUrl(url)
              setStatus('complete')
              setActiveJobId(null)
              activeJobIdRef.current = null
              loadDailyUsage()
              loadMyVideos()
              loadFreeTrial()
            } else if (emptyReadyAttempts < 3) {
              emptyReadyAttempts += 1
              setProgress(100)
            } else {
              clearStatusPoll()
              setError('Video completed but the backend did not provide a download link.')
              setStatus('error')
              setActiveJobId(null)
              activeJobIdRef.current = null
            }
          } else if (data.status === 'failed' || data.status?.includes('error')) {
            clearStatusPoll()
            setError(data.error || 'Production failed at assembly stage.')
            setStatus('error')
            setActiveJobId(null)
            activeJobIdRef.current = null
          } else {
            setProgress(data.progress || 10)
            if (data.status === 'queued') {
              setQueuePosition(data.queue_position || 0)
              setEstimatedWait(data.estimated_wait_mins || 0)
            }
          }
        } catch (err) {
          console.error('Status check failed', err)
          pollFailureCountRef.current += 1
          if (pollFailureCountRef.current >= 5) {
            clearStatusPoll()
            setError('Lost connection while checking job status. Please retry or refresh.')
            setStatus('error')
          }
        }
      }, 6000)
    } catch (err) {
      let msg = err.response?.data?.detail || 'Failed to initialize production engine.'
      if (Array.isArray(msg)) msg = msg.map(m => m.msg || JSON.stringify(m)).join(', ')
      setError(msg)
      setStatus('error')
      setActiveJobId(null)
      activeJobIdRef.current = null
    }
  }

  const cancelGeneration = async () => {
    if (!activeJobIdRef.current || cancelPending) return
    setCancelPending(true)
    setCancelError(null)
    try {
      console.info('[Cancel] Sending cancel request', { jobId: activeJobIdRef.current })
      const res = await axios.post(
        `${API}/api/cancel/job/${activeJobIdRef.current}`,
        {},
        { headers: authHeaders() },
      )
      console.info('[Cancel] Cancelled job', res.data)
      clearStatusPoll()
      setProgress(res.data?.progress ?? progress)
      setError(res.data?.message || 'Video Cancelled in Mid-of-Generation')
      setStatus('cancelled')
      setActiveJobId(null)
      activeJobIdRef.current = null
    } catch (err) {
      const msg = err.response?.data?.detail || 'Failed to cancel generation.'
      console.error('[Cancel] Cancel request failed', err)
      setCancelError(msg)
    } finally {
      setCancelPending(false)
    }
  }

  const handleHistoryDownload = async (video) => {
    if (!video?.id || historyDownloadingId) return
    setHistoryDownloadingId(video.id)
    try {
      const url = await fetchPresignedUrl(video.id)
      if (!url) throw new Error('Missing download URL')
      const a = document.createElement('a')
      a.href = url
      a.download = `video_${video.id}.mp4`
      document.body.appendChild(a)
      a.click()
      document.body.removeChild(a)
    } catch (err) {
      console.error('Download failed', err)
    } finally {
      setHistoryDownloadingId(null)
    }
  }

  useEffect(() => () => clearStatusPoll(), [])

  const handleCheckout = async (planId) => {
    setBillingMessage('')
    setBillingError('')
    setCheckoutPlanId(planId)
    let checkoutOpened = false

    try {
      const scriptLoaded = await loadRazorpayScript()
      if (!scriptLoaded) {
        setBillingError('Razorpay checkout script could not be loaded.')
        return
      }

      const res = await axios.post(
        `${API}/api/billing/checkout`,
        { plan_id: planId },
        { headers: authHeaders() },
      )

      const order = res.data?.order
      const keyId = res.data?.key_id
      if (!order?.id || !keyId) {
        setBillingError('Razorpay order creation did not return the expected data.')
        return
      }

      const selectedPlan = billingPlans.find((plan) => plan.id === planId)
      const razorpay = new window.Razorpay({
        key: keyId,
        amount: order.amount,
        currency: order.currency,
        name: 'Hubive',
        description: selectedPlan ? `${selectedPlan.name} plan purchase` : 'Plan purchase',
        order_id: order.id,
        prefill: res.data?.prefill || {},
        theme: { color: '#111111' },
        method: {
          upi: true,
        },
        config: {
          display: {
            blocks: {
              upi: {
                name: 'UPI / QR',
                instruments: [{ method: 'upi' }],
              },
            },
            sequence: ['block.upi'],
            preferences: { show_default_blocks: true },
          },
        },
        modal: {
          ondismiss: () => {
            setBillingMessage('Razorpay checkout was cancelled. Your current plan was not changed.')
            setCheckoutPlanId('')
          },
        },
        handler: async (paymentResult) => {
          try {
            const confirmRes = await axios.post(
              `${API}/api/billing/confirm`,
              {
                plan_id: planId,
                razorpay_order_id: paymentResult.razorpay_order_id,
                razorpay_payment_id: paymentResult.razorpay_payment_id,
                razorpay_signature: paymentResult.razorpay_signature,
              },
              { headers: authHeaders() },
            )

            setBillingCurrentPlan(confirmRes.data.current_plan || null)
            setBillingMessage(confirmRes.data.message || 'Billing plan updated successfully.')
            await loadBilling(true)
          } catch (confirmErr) {
            setBillingError(confirmErr.response?.data?.detail || 'We could not verify that Razorpay payment yet.')
          } finally {
            setCheckoutPlanId('')
          }
        },
      })

      checkoutOpened = true
      razorpay.open()
    } catch (err) {
      setBillingError(err.response?.data?.detail || 'Unable to start Razorpay checkout.')
    } finally {
      if (!checkoutOpened) {
        setCheckoutPlanId('')
      }
    }
  }

  const currentPlanId = billingCurrentPlan?.plan_id || 'free'
  const currentPlanName = billingCurrentPlan?.plan_name || 'Free'
  const currentPlanStatus = billingCurrentPlan?.status || 'inactive'

  return (
    <div className="min-h-screen bg-[#050505] text-white selection:bg-purple-600/10 overflow-x-hidden">
      <div className="relative max-w-7xl mx-auto px-6 py-10 flex flex-col min-h-screen">
        <header className="flex flex-wrap justify-between items-center gap-6 mb-12">
          <motion.div initial={{ opacity: 0, x: -12 }} animate={{ opacity: 1, x: 0 }}>
            <Logo size={44} caption="Single Batch Renderer" />
          </motion.div>

          <div className="flex items-center gap-3">
            <div className="hidden md:flex items-center gap-2 px-3 py-1.5 rounded-full bg-white/5 border border-white/10">
              <span className="w-6 h-6 rounded-lg bg-white/5 border border-white/10 flex items-center justify-center icon-tile">
                <User className="w-3 h-3 text-white" />
              </span>
              <span className="text-xs text-gray-400 font-semibold">{user?.email}</span>
            </div>
            <span className="hidden md:block text-xs font-semibold text-white border border-white/10 px-4 py-1.5 rounded-full bg-[#050505]">
              STATUS: <span className="text-white">ONLINE</span>
            </span>
            <button
              onClick={handleSignOut}
              className="flex items-center gap-2 px-4 py-1.5 rounded-full border border-white/10 bg-white/5 text-xs font-bold text-gray-400 hover:text-white transition-all"
            >
              <span className="w-6 h-6 rounded-lg bg-white/5 border border-white/10 flex items-center justify-center icon-tile">
                <LogOut className="w-3 h-3 text-white" />
              </span>
              Sign Out
            </button>
          </div>
        </header>

        <main className="flex-1 w-full">
          <AnimatePresence mode="wait">
            {status === 'idle' && (
              <motion.div
                key="setup"
                initial={{ opacity: 0, y: 8 }}
                animate={{ opacity: 1, y: 0 }}
                exit={{ opacity: 0, y: -8 }}
                className="space-y-8"
              >
                <section className="bg-white/5 border border-white/10 rounded-[36px] p-6 md:p-8 shadow-[0_1px_0_rgba(17,17,17,0.04)]">
                  <div className="flex flex-col lg:flex-row lg:items-end lg:justify-between gap-6">
                    <div>
                      <p className="text-[10px] uppercase tracking-[0.3em] text-gray-400">Batch Builder</p>
                      <h2 className="text-4xl md:text-5xl font-semibold tracking-tight leading-[1.05] font-space mt-2">
                        Build, dispatch, and monitor in one flow.
                      </h2>
                      <p className="text-sm text-gray-400 mt-3 max-w-2xl">
                        Choose a niche, review the configuration, and launch a single batch run. The system composes script, voice, and visuals automatically.
                      </p>
                    </div>
                    <div className="flex flex-wrap items-center gap-3">
                      <span className="px-4 py-2 rounded-full border border-white/10 bg-[#050505] text-[10px] font-semibold uppercase tracking-[0.3em] text-white">
                        System Ready
                      </span>
                      <span className="px-4 py-2 rounded-full border border-white/10 bg-[#050505] text-[10px] font-semibold uppercase tracking-[0.3em] text-gray-400">
                        Mode: Single Batch
                      </span>
                    </div>
                  </div>
                </section>

                <div className="grid grid-cols-1 lg:grid-cols-[1fr_360px] gap-6">
                  <div className="space-y-5">
                    <section className="bg-white/5 border border-white/10 rounded-3xl p-6 shadow-[0_1px_0_rgba(17,17,17,0.04)]">
                      <div className="flex flex-wrap items-center justify-between gap-4">
                        <div>
                          <p className="text-[10px] uppercase tracking-[0.3em] text-gray-400">Select Niche</p>
                          <h3 className="text-2xl font-semibold font-space text-white mt-2">Pick a production track</h3>
                        </div>
                        <span className="text-[10px] font-semibold uppercase tracking-[0.3em] text-gray-400 border border-white/10 rounded-full px-3 py-2 bg-[#050505]">
                          {Niches.length} Options
                        </span>
                      </div>

                      <div className="mt-6 grid grid-cols-1 sm:grid-cols-2 gap-4">
                        {Niches.map((niche) => (
                          <button
                            key={niche.id}
                            onClick={() => setSelectedNiche(niche)}
                            className={`group relative p-4 rounded-2xl border transition-all flex items-start gap-4 ${
                              selectedNiche.id === niche.id
                                ? 'border-white/20 bg-[#050505] shadow-[0_10px_22px_rgba(17,17,17,0.12)]'
                                : 'border-white/10 bg-white/5 hover:bg-white/10/10'
                            }`}
                          >
                            <div className="w-10 h-10 rounded-xl bg-white/5 border border-white/10 flex items-center justify-center icon-tile">
                              <niche.icon className="w-5 h-5 text-white" />
                            </div>
                            <div className="text-left">
                              <p className="text-sm font-semibold text-white">{niche.title}</p>
                              <p className="text-xs text-gray-400 leading-relaxed mt-1">{niche.desc}</p>
                            </div>
                          </button>
                        ))}
                      </div>
                    </section>

                    {/* Topic Picker */}
                    <section className="bg-white/5 border border-white/10 rounded-3xl p-6 shadow-[0_1px_0_rgba(17,17,17,0.04)]">
                      <div className="flex flex-wrap items-center justify-between gap-4 mb-5">
                        <div>
                          <p className="text-[10px] uppercase tracking-[0.3em] text-gray-400">Select Topic</p>
                          <h3 className="text-2xl font-semibold font-space text-white mt-2">Choose or write a topic</h3>
                        </div>
                        {(topic || customTopic.trim()) && (
                          <button
                            onClick={() => { setTopic(''); setCustomTopic('') }}
                            className="text-[10px] font-semibold uppercase tracking-[0.3em] text-gray-400 border border-white/10 rounded-full px-3 py-2 bg-[#050505] hover:text-white transition-colors"
                          >
                            Clear
                          </button>
                        )}
                      </div>

                      {topicsLoading ? (
                        <div className="flex flex-wrap gap-2">
                          {Array.from({ length: 8 }).map((_, i) => (
                            <div key={i} className="h-8 rounded-full bg-[#efe4d6] animate-pulse" style={{ width: `${80 + (i % 3) * 30}px` }} />
                          ))}
                        </div>
                      ) : (
                        <div className="flex flex-wrap gap-2">
                          {(showAllTopics ? hotTopics : hotTopics.slice(0, 5)).map((t) => (
                            <button
                              key={t}
                              onClick={() => { setTopic(t); setCustomTopic('') }}
                              className={`px-4 py-2 rounded-full text-xs font-semibold border transition-all ${
                                topic === t && !customTopic.trim()
                                  ? 'bg-purple-600 text-white border-white/20'
                                  : 'bg-[#050505] text-gray-400 border-white/10 hover:border-white/20 hover:text-white'
                              }`}
                            >
                              {t}
                            </button>
                          ))}
                          {hotTopics.length > 5 && (
                            <button
                              onClick={() => setShowAllTopics(v => !v)}
                              className="px-4 py-2 rounded-full text-xs font-semibold border border-dashed border-white/20 text-gray-400 hover:border-white/20 hover:text-white transition-all"
                            >
                              {showAllTopics ? 'Show less' : `+${hotTopics.length - 5} more`}
                            </button>
                          )}
                        </div>
                      )}


                      {(topic || customTopic.trim()) && (
                        <div className="mt-4 flex items-center gap-2 px-4 py-2.5 rounded-2xl bg-[#050505] border border-white/20">
                          <CheckCircle className="w-4 h-4 text-white shrink-0" />
                          <p className="text-xs font-semibold text-white truncate">
                            {customTopic.trim() || topic}
                          </p>
                        </div>
                      )}
                      {!topic && !customTopic.trim() && (
                        <p className="mt-3 text-[11px] text-gray-400">No topic selected - the engine will pick a random viral idea.</p>
                      )}
                    </section>
                  </div>

                  <aside className="bg-white/5 border border-white/10 rounded-3xl p-6 shadow-[0_1px_0_rgba(17,17,17,0.04)] flex flex-col justify-between">
                    <div className="space-y-4">
                      <div className="flex items-start gap-3">
                        <div className="w-12 h-12 rounded-2xl bg-white/5 border border-white/10 flex items-center justify-center icon-tile">
                          <selectedNiche.icon className="text-white w-6 h-6" />
                        </div>
                        <div>
                          <p className="text-[10px] uppercase tracking-[0.3em] text-gray-400">Selected</p>
                          <h3 className="text-2xl font-semibold font-space text-white">{selectedNiche.title}</h3>
                        </div>
                      </div>

                      <p className="text-sm text-gray-400 leading-relaxed">{selectedNiche.desc}</p>

                      <div className="pt-4 space-y-3 border-t border-white/10">
                        <div className="flex justify-between items-center text-[10px] font-semibold uppercase tracking-[0.3em] text-gray-400">
                          <span>Batch Size</span>
                          <span className="text-white font-semibold normal-case tracking-normal">1 Video</span>
                        </div>
                        <div className="flex justify-between items-center text-[10px] font-semibold uppercase tracking-[0.3em] text-gray-400">
                          <span>Quality</span>
                          <span className="text-white font-semibold normal-case tracking-normal">High Fidelity</span>
                        </div>
                        <div className="flex justify-between items-start text-[10px] font-semibold uppercase tracking-[0.3em] text-gray-400">
                          <span>Topic</span>
                          <span className="text-white font-semibold normal-case tracking-normal text-right max-w-40 truncate">
                            {customTopic.trim() || topic || 'Random'}
                          </span>
                        </div>
                      </div>
                    </div>

                    <div className="mt-6 space-y-4">
                      {!freeTrial.has_active_plan && !freeTrial.trial_exhausted && (
                        <div className="rounded-2xl border border-amber-200 bg-amber-50 px-4 py-3">
                          <p className="text-[10px] font-bold uppercase tracking-[0.25em] text-amber-700">Free Trial</p>
                          <p className="text-xs text-amber-800 mt-1">
                            {freeTrial.trial_remaining} of {freeTrial.trial_limit} free videos remaining.
                            Videos will include a watermark.
                          </p>
                        </div>
                      )}
                      {!freeTrial.has_active_plan && freeTrial.trial_exhausted && (
                        <div className="rounded-2xl border border-red-200 bg-red-50 px-4 py-3">
                          <p className="text-[10px] font-bold uppercase tracking-[0.25em] text-red-700">Trial Ended</p>
                          <p className="text-xs text-red-800 mt-1">
                            You've used all {freeTrial.trial_limit} free trial videos. Subscribe below to continue.
                          </p>
                        </div>
                      )}
                      {freeTrial.has_active_plan && (
                        <div>
                          <div className="flex justify-between text-[10px] font-semibold uppercase tracking-[0.3em] text-gray-400 mb-2">
                            <span>Today's Usage</span>
                            <span className="text-white">{dailyUsage.used} / {dailyUsage.limit}</span>
                          </div>
                          <div className="h-1.5 w-full bg-[#efe4d6] rounded-full overflow-hidden">
                            <div
                              className={`h-full rounded-full transition-all ${dailyUsage.used >= dailyUsage.limit ? 'bg-red-400' : 'bg-purple-600'}`}
                              style={{ width: `${Math.min(100, (dailyUsage.used / dailyUsage.limit) * 100)}%` }}
                            />
                          </div>
                          <p className="text-[10px] text-gray-400 mt-1.5">
                            {dailyUsage.remaining > 0 ? `${dailyUsage.remaining} video${dailyUsage.remaining !== 1 ? 's' : ''} remaining today` : 'Daily limit reached - resets at midnight UTC'}
                          </p>
                        </div>
                      )}

                      <button
                        onClick={startProduction}
                        disabled={
                          (freeTrial.has_active_plan && dailyUsage.remaining <= 0) ||
                          (!freeTrial.has_active_plan && freeTrial.trial_exhausted)
                        }
                        className="w-full py-4 rounded-2xl font-semibold text-sm text-white bg-purple-600 btn-animated-border hover:bg-purple-500 active:scale-[0.98] transition-all shadow-[0_16px_32px_rgba(17,17,17,0.2)] disabled:opacity-40 disabled:cursor-not-allowed disabled:shadow-none"
                      >
                        {freeTrial.has_active_plan && dailyUsage.remaining <= 0
                          ? 'Daily Limit Reached'
                          : !freeTrial.has_active_plan && freeTrial.trial_exhausted
                          ? 'Trial Ended - Subscribe to Continue'
                          : !freeTrial.has_active_plan
                          ? `Generate Free Trial Video (${freeTrial.trial_remaining} left)`
                          : 'Initialize Production'}
                      </button>
                    </div>
                  </aside>
                </div>

                <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
                  {[
                    { label: 'Videos Today', value: `${dailyUsage.used} / ${dailyUsage.limit}` },
                    { label: 'Total Generated', value: myVideos.length > 0 ? `${myVideos.length} video${myVideos.length !== 1 ? 's' : ''}` : '-' },
                    { label: 'Engine Status', value: 'Operational' },
                  ].map((item) => (
                    <div key={item.label} className="bg-white/5 border border-white/10 rounded-2xl p-4 shadow-[0_1px_0_rgba(17,17,17,0.04)]">
                      <p className="text-[10px] uppercase tracking-[0.3em] text-gray-400">{item.label}</p>
                      <p className="text-lg font-semibold text-white mt-2 font-space">{item.value}</p>
                    </div>
                  ))}
                </div>

                {/* My Videos */}
                <section className="bg-white/5 border border-white/10 rounded-[32px] p-6 md:p-8 shadow-[0_1px_0_rgba(17,17,17,0.04)]">
                  <div className="flex items-center justify-between gap-4 mb-6">
                    <div>
                      <p className="text-[10px] uppercase tracking-[0.3em] text-gray-400">Library</p>
                      <h2 className="text-3xl md:text-4xl font-semibold tracking-tight leading-[1.05] font-space mt-2">My Generated Videos</h2>
                    </div>
                  </div>

                  {videosLoading ? (
                    <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-4">
                      {Array.from({ length: 3 }).map((_, i) => (
                        <div key={i} className="h-36 rounded-2xl bg-[#efe4d6] animate-pulse" />
                      ))}
                    </div>
                  ) : myVideos.length === 0 ? (
                    <div className="flex flex-col items-center justify-center py-16 gap-4">
                      <div className="w-14 h-14 rounded-2xl bg-[#050505] border border-white/10 flex items-center justify-center">
                        <Film className="w-6 h-6 text-gray-400" />
                      </div>
                      <p className="text-sm text-gray-400">No videos yet. Launch your first production above.</p>
                    </div>
                  ) : (
                    <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-4">
                      {myVideos.map((video) => {
                        const nicheLabel = Niches.find(n => n.id === video.niche)?.title || video.niche
                        const date = new Date(video.created_at).toLocaleDateString('en-US', { month: 'short', day: 'numeric', year: 'numeric' })
                        const NicheIcon = Niches.find(n => n.id === video.niche)?.icon || Film
                        return (
                          <div key={video.id} className="bg-[#050505] border border-white/10 rounded-2xl p-5 flex flex-col gap-4">
                            <div className="flex items-start gap-3">
                              <div className="w-9 h-9 rounded-xl bg-white/5 border border-white/10 flex items-center justify-center icon-tile shrink-0">
                                <NicheIcon className="w-4 h-4 text-white" />
                              </div>
                              <div className="min-w-0">
                                <p className="text-[10px] uppercase tracking-[0.25em] text-gray-400">{nicheLabel}</p>
                                <p className="text-sm font-semibold text-white mt-0.5 truncate">{video.template || 'Random topic'}</p>
                              </div>
                            </div>
                            <div className="flex items-center justify-between">
                              <span className="text-[10px] text-gray-400">{date}</span>
                              {video.zip_url ? (
                                <button
                                  onClick={() => handleHistoryDownload(video)}
                                  disabled={historyDownloadingId === video.id}
                                  className="flex items-center gap-1.5 px-3 py-1.5 rounded-xl bg-purple-600 text-white text-[10px] font-bold uppercase tracking-[0.2em] hover:bg-purple-500 transition-all disabled:opacity-60"
                                >
                                  {historyDownloadingId === video.id ? (
                                    <RefreshCw className="w-3 h-3 animate-spin" />
                                  ) : (
                                    <Download className="w-3 h-3" />
                                  )}
                                  Download
                                </button>
                              ) : (
                                <span className="text-[10px] text-gray-400 italic">No file</span>
                              )}
                            </div>
                          </div>
                        )
                      })}
                    </div>
                  )}
                </section>

                {billingLoading ? (
                  <BillingSkeleton />
                ) : (
                  <section className="bg-white/5 border border-white/10 rounded-[36px] p-6 md:p-8 shadow-[0_1px_0_rgba(17,17,17,0.04)]">
                    <div className="flex flex-col lg:flex-row lg:items-end lg:justify-between gap-6">
                      <div>
                        <p className="text-[10px] uppercase tracking-[0.3em] text-gray-400">Billing</p>
                        <h2 className="text-4xl md:text-5xl font-semibold tracking-tight leading-[1.05] font-space mt-2">
                          Choose the plan that fits your volume.
                        </h2>
                        <p className="text-sm text-gray-400 mt-3 max-w-2xl">
                          Razorpay checkout will show available payment methods, including UPI and QR, based on your Razorpay account settings.
                        </p>
                      </div>
                      <div className="flex flex-wrap items-center gap-3">
                        <span className="px-4 py-2 rounded-full border border-white/10 bg-[#050505] text-[10px] font-semibold uppercase tracking-[0.3em] text-white">
                          Current: {currentPlanName}
                        </span>
                        <span className="px-4 py-2 rounded-full border border-white/10 bg-[#050505] text-[10px] font-semibold uppercase tracking-[0.3em] text-gray-400">
                          Status: {currentPlanStatus}
                        </span>
                      </div>
                    </div>

                    {(billingMessage || billingError || !razorpayConfigured) && (
                      <div className="mt-6 space-y-3">
                        {billingMessage && (
                          <div className="flex items-center gap-3 rounded-2xl border border-white/10 bg-[#050505] px-4 py-3 text-sm text-white">
                            <CheckCircle className="w-4 h-4" />
                            {billingMessage}
                          </div>
                        )}

                        {billingError && (
                          <div className="flex items-center gap-3 rounded-2xl border border-white/10 bg-[#fff3e8] px-4 py-3 text-sm text-[#8a4b24]">
                            <AlertCircle className="w-4 h-4" />
                            {billingError}
                          </div>
                        )}

                        {!razorpayConfigured && (
                          <div className="flex items-center gap-3 rounded-2xl border border-white/10 bg-[#fff8ef] px-4 py-3 text-sm text-gray-400">
                            <ShieldCheck className="w-4 h-4" />
                            Razorpay is not fully configured yet. Add `RAZORPAY_KEY_ID` and `RAZORPAY_KEY_SECRET` in `vid-gen/.env` to enable checkout.
                          </div>
                        )}
                      </div>
                    )}

                    <div className="grid grid-cols-1 lg:grid-cols-[300px_1fr] gap-6 mt-8">
                      <aside className="bg-[#050505] border border-white/10 rounded-3xl p-6 flex flex-col justify-between">
                        <div>
                          <div className="w-12 h-12 rounded-2xl bg-white/5 border border-white/10 flex items-center justify-center icon-tile">
                            <CreditCard className="w-5 h-5 text-white" />
                          </div>
                          <p className="text-[10px] uppercase tracking-[0.3em] text-gray-400 mt-5">Account Plan</p>
                          <h3 className="text-3xl font-semibold font-space text-white mt-2">{currentPlanName}</h3>
                          <p className="text-sm text-gray-400 mt-2">
                            {billingCurrentPlan?.is_active
                              ? 'Your plan is active. 5 videos per day included.'
                              : 'No active plan. Subscribe below to start generating videos.'}
                          </p>

                          <div className="space-y-3 pt-5 mt-5 border-t border-white/10">
                            <div className="flex items-center justify-between text-sm">
                              <span className="text-gray-400">Daily limit</span>
                              <span className="font-semibold text-white">5 videos / day</span>
                            </div>
                            <div className="flex items-center justify-between text-sm">
                              <span className="text-gray-400">Paid at</span>
                              <span className="font-semibold text-white">{formatBillingDate(billingCurrentPlan?.paid_at)}</span>
                            </div>
                            <div className="flex items-center justify-between text-sm">
                              <span className="text-gray-400">Expires</span>
                              <span className="font-semibold text-white">{formatBillingDate(billingCurrentPlan?.current_period_end)}</span>
                            </div>
                          </div>
                        </div>

                        <button
                          onClick={() => loadBilling(true)}
                          className="mt-6 w-full px-5 py-3.5 rounded-2xl border border-white/10 bg-white/5 text-sm font-semibold text-white disabled:opacity-50 disabled:cursor-not-allowed hover:bg-white/10/10 transition-all flex items-center justify-center gap-2"
                        >
                          <RefreshCw className="w-4 h-4" />
                          Refresh Billing
                        </button>
                      </aside>

                      <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
                        {billingPlans.map((plan) => {
                          const isCurrent = currentPlanId === plan.id && billingCurrentPlan?.is_active
                          const isProcessing = checkoutPlanId === plan.id
                          const isPopular = plan.id === '6_months'

                          return (
                            <article
                              key={plan.id}
                              className={`rounded-3xl border p-6 flex flex-col ${
                                isPopular
                                  ? 'bg-purple-600 text-white border-white/20 shadow-[0_18px_36px_rgba(17,17,17,0.18)]'
                                  : 'bg-[#050505] text-white border-white/10'
                              }`}
                            >
                              <div className="flex items-start justify-between gap-4">
                                <div>
                                  <p className={`text-[10px] uppercase tracking-[0.3em] ${isPopular ? 'text-[#d7cfc5]' : 'text-gray-400'}`}>
                                    {plan.highlight}
                                  </p>
                                  <h3 className="text-3xl font-semibold font-space mt-2">{plan.name}</h3>
                                </div>
                                {isPopular && (
                                  <span className="px-3 py-1 rounded-full text-[10px] font-bold uppercase tracking-[0.25em] bg-[#050505] text-white shrink-0">
                                    Popular
                                  </span>
                                )}
                                {isCurrent && (
                                  <span className={`px-3 py-1 rounded-full text-[10px] font-bold uppercase tracking-[0.25em] shrink-0 ${isPopular ? 'bg-white/20 text-white' : 'bg-purple-600 text-white'}`}>
                                    Active
                                  </span>
                                )}
                              </div>

                              <div className="mt-5">
                                {plan.original_price_label && (
                                  <div className="flex items-center gap-2 mb-1">
                                    <span className={`text-sm line-through ${isPopular ? 'text-[#a09488]' : 'text-gray-400'}`}>
                                      {plan.original_price_label}
                                    </span>
                                    <span className={`px-2 py-0.5 rounded-full text-[9px] font-bold uppercase tracking-[0.2em] ${isPopular ? 'bg-amber-400/20 text-amber-300' : 'bg-amber-100 text-amber-700'}`}>
                                      ☀ Summer Offer
                                    </span>
                                  </div>
                                )}
                                <p className="text-4xl font-space">{plan.price_label}</p>
                                <p className={`text-sm mt-2 ${isPopular ? 'text-[#e8dfd5]' : 'text-gray-400'}`}>
                                  {plan.description}
                                </p>
                              </div>

                              <div className={`mt-6 pt-6 border-t ${isPopular ? 'border-white/10' : 'border-white/10'}`}>
                                <div className="space-y-3">
                                  {plan.features.map((feature) => (
                                    <div key={feature} className="flex items-start gap-3">
                                      <Sparkles className={`w-4 h-4 mt-0.5 shrink-0 ${isPopular ? 'text-white' : 'text-white'}`} />
                                      <span className={`text-sm ${isPopular ? 'text-[#f1e9df]' : 'text-gray-400'}`}>{feature}</span>
                                    </div>
                                  ))}
                                </div>
                              </div>

                              <button
                                onClick={() => handleCheckout(plan.id)}
                                disabled={isCurrent || isProcessing || !plan.configured || !razorpayConfigured}
                                className={`mt-auto pt-6 w-full py-3.5 rounded-2xl text-sm font-semibold transition-all ${
                                  isPopular
                                    ? 'bg-[#050505] text-white hover:bg-[#efe4d6]'
                                    : 'bg-purple-600 text-white hover:bg-purple-500'
                                } disabled:opacity-50 disabled:cursor-not-allowed`}
                              >
                                {isCurrent
                                  ? 'Current Plan'
                                  : isProcessing
                                    ? 'Opening Razorpay...'
                                    : plan.configured
                                      ? 'Pay with Razorpay'
                                      : 'Add Razorpay Keys'}
                              </button>
                            </article>
                          )
                        })}
                      </div>
                    </div>
                  </section>
                )}
              </motion.div>
            )}

            {status === 'generating' && (
              <motion.div
                key="production"
                initial={{ opacity: 0, y: 8 }}
                animate={{ opacity: 1, y: 0 }}
                className="bg-white/5 border border-white/10 rounded-3xl p-8 md:p-10 shadow-[0_12px_28px_rgba(17,17,17,0.08)]"
              >
                <div className="grid grid-cols-1 lg:grid-cols-[1fr_320px] gap-8 items-center">
                  <div className="space-y-4">
                    <p className="text-[10px] uppercase tracking-[0.3em] text-gray-400">In Production</p>
                    <h2 className="text-3xl md:text-4xl font-semibold tracking-tight text-white font-space">
                      Building {selectedNiche.title}
                    </h2>
                    <p className="text-sm text-gray-400">
                      The batch is now running. Each stage completes in sequence and publishes to your workspace when ready.
                    </p>

                    {queuePosition > 0 && (
                      <div className="mt-4 p-4 rounded-xl bg-orange-50 border border-orange-200 flex items-center gap-3">
                        <span className="text-orange-500 text-lg">⏳</span>
                        <div>
                          <p className="text-xs font-semibold text-orange-900">You are currently in queue (Position ~{queuePosition})</p>
                          <p className="text-xs text-orange-700">Estimated wait: {estimatedWait} minutes</p>
                        </div>
                      </div>
                    )}

                    <div className="mt-6 space-y-3">
                      {[
                        { label: 'Script Synthesis', active: progress < 25 },
                        { label: 'Vocal Assembly', active: progress >= 25 && progress < 50 },
                        { label: 'Visual Build', active: progress >= 50 && progress < 75 },
                        { label: 'Final Packaging', active: progress >= 75 },
                      ].map((step) => (
                        <div key={step.label} className="flex items-center justify-between bg-[#050505] border border-white/10 rounded-2xl px-4 py-3">
                          <span className="text-xs font-semibold text-white">{step.label}</span>
                          <span className={`text-[10px] font-semibold uppercase tracking-[0.3em] ${step.active ? 'text-white' : 'text-gray-400'}`}>
                            {step.active ? 'Active' : 'Queued'}
                          </span>
                        </div>
                      ))}
                    </div>
                  </div>

                  <div className="bg-[#050505] border border-white/10 rounded-3xl p-6 space-y-6">
                    <div className="w-14 h-14 rounded-2xl bg-white/5 border border-white/10 flex items-center justify-center icon-tile">
                      <RefreshCw className="w-6 h-6 text-white animate-spin" />
                    </div>
                    <div>
                      <p className="text-[10px] uppercase tracking-[0.3em] text-gray-400">Progress</p>
                      <p className="text-3xl font-semibold text-white font-space mt-1">{progress}%</p>
                    </div>
                    <div>
                      <div className="flex justify-between text-[10px] font-semibold uppercase tracking-[0.3em] text-gray-400">
                        <span>Stage</span>
                        <span>{progress < 25 ? 'Script' : progress < 50 ? 'Voice' : progress < 75 ? 'Visual' : 'Package'}</span>
                      </div>
                      <div className="h-2 w-full bg-[#efe4d6] rounded-full overflow-hidden mt-3">
                        <motion.div
                          initial={{ width: 0 }}
                          animate={{ width: `${progress}%` }}
                          className="h-full bg-purple-600"
                        />
                      </div>
                    </div>
                    {progress <= 50 && activeJobId && (
                      <button
                        onClick={cancelGeneration}
                        disabled={cancelPending}
                        className="w-full px-5 py-3 rounded-2xl border border-rose-200 bg-rose-50 text-rose-700 text-xs font-semibold uppercase tracking-[0.2em] hover:bg-rose-100 disabled:opacity-50 disabled:cursor-not-allowed"
                      >
                        {cancelPending ? 'Cancelling...' : 'Cancel Generation'}
                      </button>
                    )}
                    {cancelError && (
                      <div className="w-full rounded-xl border border-amber-200 bg-amber-50 px-4 py-3 text-[11px] font-semibold text-amber-800">
                        {cancelError}
                      </div>
                    )}
                  </div>
                </div>
              </motion.div>
            )}

            {(status === 'complete' || status === 'error' || status === 'cancelled') && (
              <motion.div
                key="result"
                initial={{ opacity: 0, y: 8 }}
                animate={{ opacity: 1, y: 0 }}
                className="bg-white/5 border border-white/10 p-8 md:p-10 rounded-3xl shadow-[0_14px_32px_rgba(17,17,17,0.1)]"
              >
                <div className="grid grid-cols-1 lg:grid-cols-[1fr_320px] gap-8 items-center">
                  <div className="space-y-4">
                    <p className="text-[10px] uppercase tracking-[0.3em] text-gray-400">Batch Result</p>
                    <h2 className="text-3xl md:text-4xl font-semibold tracking-tight text-white font-space">
                      {status === 'complete' ? 'Production Complete' : status === 'cancelled' ? 'Generation Cancelled' : 'Render Failed'}
                    </h2>
                    <p className="text-sm text-gray-400">
                      {status === 'complete'
                        ? 'Your video package is ready for export. Download the build or start a new run.'
                        : error || 'An unexpected error occurred during the rendering sequence.'}
                    </p>
                  </div>

                  <div className="bg-[#050505] border border-white/10 rounded-3xl p-6 space-y-4">
                    <div className="w-14 h-14 rounded-2xl bg-white/5 border border-white/10 flex items-center justify-center icon-tile">
                      {status === 'complete'
                        ? <CheckCircle className="w-7 h-7 text-white" />
                        : <AlertCircle className="w-7 h-7 text-white" />}
                    </div>
                    {status === 'complete' && downloadUrl && (
                      <a
                        href={downloadUrl}
                        target="_blank"
                        rel="noreferrer"
                        className="w-full px-6 py-3.5 bg-purple-600 text-white font-semibold tracking-wide text-sm rounded-2xl flex items-center justify-center gap-3 hover:bg-purple-500 transition-all shadow-[0_14px_28px_rgba(17,17,17,0.18)]"
                      >
                        <span className="w-8 h-8 rounded-lg bg-white/5 border border-white/10 flex items-center justify-center icon-tile">
                          <Download className="w-4 h-4 text-white" />
                        </span>
                        Download Build
                      </a>
                    )}
                    <button
                      onClick={resetRunState}
                      className="w-full px-6 py-3.5 bg-white/5 border border-white/10 font-semibold tracking-wide text-sm rounded-2xl text-gray-400 hover:bg-white/10/10 transition-all"
                    >
                      Back to Terminal
                    </button>
                  </div>
                </div>
              </motion.div>
            )}
          </AnimatePresence>
        </main>

        <footer className="mt-16 flex flex-wrap justify-between items-center gap-6">
          <div className="space-y-3">
            <div className="flex flex-wrap gap-6 text-[10px] font-semibold uppercase tracking-[0.2em] text-gray-400">
              <span className="hover:text-white cursor-pointer transition-colors">Documentation</span>
              <span className="hover:text-white cursor-pointer transition-colors">Neural Config</span>
              <span className="hover:text-white cursor-pointer transition-colors">API Status</span>
            </div>
            <p className="text-[10px] text-gray-400">© 2026 Hubive Batch Engine. All Systems Nominal.</p>
          </div>
          <div className="inline-flex items-center gap-2 px-3 py-1.5 bg-white/5 border border-white/10 rounded-lg text-[9px] font-bold text-gray-400">
            <span className="w-5 h-5 rounded-md bg-white/5 border border-white/10 flex items-center justify-center icon-tile">
              <Clock className="w-3 h-3 text-white" />
            </span>
            <span>UPTIME: 142H 08M</span>
          </div>
        </footer>
      </div>
    </div>
  )
}
