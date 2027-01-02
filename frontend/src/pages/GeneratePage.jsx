import { useEffect, useRef, useState } from 'react'
import { useOutletContext, useNavigate } from 'react-router-dom'
import {
  Wallet, Leaf, Ghost, Download, RefreshCw,
  CheckCircle, AlertCircle, Play, Sparkles
  // UploadCloud, Link2, X were only used by the YouTube upload panel (disabled)
} from 'lucide-react'
import { motion, AnimatePresence } from 'framer-motion'
import axios from 'axios'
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
// import { useAuth } from '../context/AuthContext'
import VideoPreviewModal from '../components/VideoPreviewModal'

const API = API_URL

const Niches = [
  { id: 'money', title: 'Money & Wealth', desc: 'Finance hacks, wealth engineering, and the millionare mindset.', icon: Wallet },
  { id: 'healthy_foods', title: 'Healthy Foods', desc: 'Nutrition alchemy, longevity recipes, and wellness transformations.', icon: Leaf },
  { id: 'creepy_story_telling', title: 'Creepy Stories', desc: 'Urban legends, deep-web mysteries, and psychological horror.', icon: Ghost },
  { id: 'custom', title: 'General Shorts', desc: 'Generate a video based on your exact ideas and prompt.', icon: Sparkles },
]

const Languages = [
  { id: 'en', label: 'English', num: '1' },
  { id: 'ta', label: 'Tamil', num: '2' },
  { id: 'hi', label: 'Hindi', num: '3' },
]

export default function GeneratePage() {
  const { authHeaders, dailyUsage, loadDailyUsage, loadMyVideos, myVideos, isAdmin, freeTrial, loadBilling, billingCurrentPlan } = useOutletContext()
  // const { signInWithGoogle } = useAuth() // YouTube OAuth disabled
  const navigate = useNavigate()
  const hasEverPurchased = (freeTrial?.ever_purchased) || (billingCurrentPlan?.plan_id && billingCurrentPlan.plan_id !== 'free')
  const ft = {
    ...(freeTrial || {}),
    ever_purchased: hasEverPurchased,
    eligible: !hasEverPurchased && (freeTrial?.trial_used ?? 0) < (freeTrial?.trial_limit ?? 3),
    trial_remaining: freeTrial?.trial_remaining ?? 3,
    trial_limit: freeTrial?.trial_limit ?? 3,
    trial_exhausted: (freeTrial?.trial_used ?? 0) >= (freeTrial?.trial_limit ?? 3),
  }

  const [currentStep, setCurrentStep] = useState(1)
  const [selectedNiche, setSelectedNiche] = useState(null)
  const [selectedLanguage, setSelectedLanguage] = useState(Languages[0])
  const [topic, setTopic] = useState('')
  const [customTopic, setCustomTopic] = useState('')
  const [customNicheName, setCustomNicheName] = useState('')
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

  // ── Preview state ──
  const [previewOpen, setPreviewOpen] = useState(false)

  const [queuePosition, setQueuePosition] = useState(0)
  const [estimatedWait, setEstimatedWait] = useState(0)
  const pollRef = useRef(null)
  const pollFailureCountRef = useRef(0)
  const currentProgressRef = useRef(0)
  const currentStatusRef = useRef('idle')
  const activeJobIdRef = useRef(null)
  const lastCompletedJobIdRef = useRef(null)
  const refreshFnsRef = useRef({ loadDailyUsage, loadMyVideos, loadBilling })
  const lastRefreshRef = useRef(0)

  const clearStatusPoll = () => {
    if (pollRef.current) {
      clearTimeout(pollRef.current)
      pollRef.current = null
    }
    pollFailureCountRef.current = 0
  }

  const resetRunState = () => {
    clearStatusPoll()
    setCurrentStep(1)
    setStatus('idle')
    setProgress(0)
    setDownloadUrl('')
    setError(null)
    setQueuePosition(0)
    setEstimatedWait(0)
    currentStatusRef.current = 'idle'
    currentProgressRef.current = 0
    setActiveJobId(null)
    activeJobIdRef.current = null
    setCancelPending(false)
    setCancelError(null)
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

  useEffect(() => {
    setTopic('')
    setCustomTopic('')
    setCustomNicheName('')
    setShowAllTopics(false)
    setSelectedLanguage(Languages[0])
    if (!selectedNiche) {
      setHotTopics([])
      return
    }
    setTopicsLoading(true)
    axios.get(`${API}/api/templates/${selectedNiche.id}`)
      .then(res => setHotTopics(res.data.templates || []))
      .catch(() => setHotTopics([]))
      .finally(() => setTopicsLoading(false))
  }, [selectedNiche?.id])

  useEffect(() => {
    refreshFnsRef.current = { loadDailyUsage, loadMyVideos, loadBilling }
  }, [loadDailyUsage, loadMyVideos, loadBilling])

  useEffect(() => {
    const refreshAll = (force = false) => {
      const now = Date.now()
      if (!force && now - lastRefreshRef.current < 2000) return
      lastRefreshRef.current = now
      const { loadDailyUsage, loadMyVideos, loadBilling } = refreshFnsRef.current
      loadDailyUsage?.()
      loadMyVideos?.()
      loadBilling?.(true)
    }

    refreshAll(true)
    const handleVisibility = () => {
      if (document.visibilityState === 'visible') {
        refreshAll(false)
      }
    }

    document.addEventListener('visibilitychange', handleVisibility)
    return () => document.removeEventListener('visibilitychange', handleVisibility)
  }, [])

  const resolveLatestDownloadUrl = async (nicheId) => {
    try {
      const statusRes = await axios.get(`${API}/api/status/${nicheId}`, { headers: authHeaders() })
      if (statusRes.data?.url) return statusRes.data.url
    } catch {}
    return ''
  }

  // YouTube OAuth connect / metadata / upload flow disabled
  // const loadYoutubeAuthStatus = async () => {
  //   try {
  //     const res = await getYoutubeConnectStatus(authHeaders())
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

  // useEffect(() => {
  //   loadYoutubeAuthStatus()
  //   const handleFocus = () => loadYoutubeAuthStatus()
  //   window.addEventListener('focus', handleFocus)
  //   return () => window.removeEventListener('focus', handleFocus)
  //   // eslint-disable-next-line react-hooks/exhaustive-deps
  // }, [])

  // const refreshYoutubeStatus = async (jobId) => {
  //   if (!jobId) return
  //   try {
  //     const res = await getYoutubeStatus(jobId, authHeaders())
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
  //     const res = await generateYoutubeMetadata(jobId, authHeaders())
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
  //     const res = await uploadYoutubeVideo(approvalJobId, authHeaders())
  //     setUploadStatus(res.data?.youtube_status || 'uploaded')
  //     setUploadUrl(res.data?.youtube_url || '')
  //     loadMyVideos()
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
        { niche: selectedNiche.id, template: finalTopic, language: selectedLanguage.id, custom_niche_name: customNicheName },
        { headers: authHeaders() },
      )
      if (generateRes.data?.status === 'complete' && generateRes.data?.url) {
        setProgress(100)
        setDownloadUrl(generateRes.data.url)
        setStatus('complete')
        if (generateRes.data?.job_id) {
          lastCompletedJobIdRef.current = generateRes.data.job_id
          // openApprovalPrompt(generateRes.data.job_id) // YouTube OAuth disabled
        }
        loadDailyUsage()
        loadMyVideos()
        loadBilling(true)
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
      let isPolling = true
      let lastVersion = -1

      const pollStatus = async () => {
        if (!isPolling) return;
        
        try {
          const res = await axios.get(`${API}/api/status/job/${jobId}`, { headers: authHeaders() })
          const data = res.data
          pollFailureCountRef.current = 0

          if (data.status !== 'queued' && data.version !== undefined && data.version === lastVersion) {
            // Version unchanged, skip wasteful processing
            if (isPolling) {
              let delay = 2000;
              if (currentProgressRef.current >= 90) delay = 1000;
              else if (currentProgressRef.current >= 30) delay = 4000;
              pollRef.current = setTimeout(pollStatus, delay)
            }
            return;
          }
          if (data.version !== undefined) {
            lastVersion = data.version;
          }

          if (data.status === 'cancelled') {
            isPolling = false
            clearStatusPoll()
            setProgress(data.progress || currentProgressRef.current)
            currentProgressRef.current = data.progress || currentProgressRef.current
            setError(data.error || 'Video Cancelled in Mid-of-Generation')
            setStatus('cancelled')
            currentStatusRef.current = 'cancelled'
            setActiveJobId(null)
            activeJobIdRef.current = null
            return
          } else if ((data.status === 'ready' || data.status === 'done') && data.url) {
            isPolling = false;
            clearStatusPoll()
            setProgress(100)
            currentProgressRef.current = 100
            // Always fetch a fresh server-signed presigned URL — the stored URL in
            // data.url may be an S3 key or a worker-signed URL with short expiry.
            let freshUrl = ''
            try {
              const urlRes = await getVideoPresignedUrl(jobId, authHeaders())
              freshUrl = urlRes.data?.url || ''
            } catch {}
            setDownloadUrl(freshUrl)
            setStatus('complete')
            currentStatusRef.current = 'complete'
            setActiveJobId(null)
            activeJobIdRef.current = null
            lastCompletedJobIdRef.current = jobId
            // openApprovalPrompt(jobId) // YouTube OAuth disabled
            loadDailyUsage()
            loadMyVideos()
            loadBilling(true)
            return;
          } else if ((data.status === 'ready' || data.status === 'done') && !data.url) {
            // Status says ready but no URL was returned — try the presigned URL endpoint directly.
            let recoveredUrl = ''
            try {
              const urlRes = await getVideoPresignedUrl(jobId, authHeaders())
              recoveredUrl = urlRes.data?.url || ''
            } catch {}
            if (recoveredUrl) {
              isPolling = false;
              clearStatusPoll()
              setProgress(100)
              currentProgressRef.current = 100
              setDownloadUrl(recoveredUrl)
              setStatus('complete')
              currentStatusRef.current = 'complete'
              setActiveJobId(null)
              activeJobIdRef.current = null
              lastCompletedJobIdRef.current = jobId
              // openApprovalPrompt(jobId) // YouTube OAuth disabled
              loadDailyUsage()
              loadMyVideos()
              loadBilling(true)
              return;
            } else if (emptyReadyAttempts < 3) {
              emptyReadyAttempts += 1
              if (currentProgressRef.current !== 100) {
                setProgress(100)
                currentProgressRef.current = 100
              }
            } else {
              isPolling = false;
              clearStatusPoll()
              setError('Video completed but the deployed backend did not persist a download link.')
              setStatus('error')
              currentStatusRef.current = 'error'
              return;
            }
          } else if (data.status === 'failed' || data.status?.includes('error')) {
            isPolling = false;
            clearStatusPoll()
            setError(data.error || 'Production failed at assembly stage.')
            setStatus('error')
            currentStatusRef.current = 'error'
            setActiveJobId(null)
            activeJobIdRef.current = null
            return;
          } else if (data.status === 'done') {
            // Failsafe in case status is done but URL logic failed
            isPolling = false;
            clearStatusPoll()
            setStatus('complete')
            currentStatusRef.current = 'complete'
            setActiveJobId(null)
            activeJobIdRef.current = null
            lastCompletedJobIdRef.current = jobId
            // openApprovalPrompt(jobId) // YouTube OAuth disabled
            if (currentProgressRef.current !== 100) {
              setProgress(100)
              currentProgressRef.current = 100
            }
            return;
          } else {
            const newProgress = data.progress || 10
            if (newProgress !== currentProgressRef.current) {
              setProgress(newProgress)
              currentProgressRef.current = newProgress
            }
            
            if (data.status === 'queued') {
              setQueuePosition(prev => prev !== (data.queue_position || 0) ? (data.queue_position || 0) : prev)
              setEstimatedWait(prev => prev !== (data.estimated_wait_mins || 0) ? (data.estimated_wait_mins || 0) : prev)
            }
          }
        } catch (err) {
          console.error('Status check failed', err)
          pollFailureCountRef.current += 1
          if (pollFailureCountRef.current >= 5) {
            isPolling = false;
            clearStatusPoll()
            setError('Lost connection while checking job status. Please retry or refresh.')
            setStatus('error')
            currentStatusRef.current = 'error'
            return;
          }
        }

        if (isPolling) {
          let delay = 2000;
          if (currentProgressRef.current >= 90) delay = 1000;
          else if (currentProgressRef.current >= 30) delay = 4000;
          
          pollRef.current = setTimeout(pollStatus, delay)
        }
      }

      pollRef.current = setTimeout(pollStatus, 2000)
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
      currentProgressRef.current = res.data?.progress ?? currentProgressRef.current
      setError(res.data?.message || 'Video Cancelled in Mid-of-Generation')
      setStatus('cancelled')
      currentStatusRef.current = 'cancelled'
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

  useEffect(() => () => clearStatusPoll(), [])

  const stages = [
    { label: 'Script Synthesis', active: progress < 25, done: progress >= 25 },
    { label: 'Vocal Assembly', active: progress >= 25 && progress < 50, done: progress >= 50 },
    { label: 'Visual Build', active: progress >= 50 && progress < 75, done: progress >= 75 },
    { label: 'Final Packaging', active: progress >= 75, done: false },
  ]

  // YouTube OAuth disabled
  // const uploadStatusLabel = uploadStatus
  //   ? uploadStatus.replace(/_/g, ' ')
  //   : 'Not started'
  // const uploadReady = uploadStatus === 'ready_for_approval'
  // const uploadFailed = uploadStatus === 'failed'
  // const uploadDone = uploadStatus === 'uploaded'

  return (
    <>
      {/* Top Banner for Limits & Config - Always visible if idle/step1 or 2 */}
      {(status === 'idle') && (
        <section className="glass-card flex flex-col md:flex-row items-center justify-between gap-6 mb-6">
          <div>
            <p className="text-[10px] uppercase tracking-[0.3em] text-gray-500">Batch Builder</p>
            <h2 className="text-3xl font-semibold tracking-tight leading-[1.05] font-space text-white mt-1">
              Build, dispatch, and monitor.
            </h2>
          </div>
          
          <div className="flex flex-col items-end gap-2 w-full md:w-auto">
            {isAdmin ? (
              <span className="px-4 py-2 rounded-full border border-white/10 bg-purple-600 text-white btn-animated-border text-[10px] font-semibold uppercase tracking-[0.3em]">
                Admin — Unlimited Generation
              </span>
            ) : ft.ever_purchased ? (
              <div className="flex flex-col items-end w-full sm:w-64">
                <div className="flex justify-between w-full text-[10px] font-semibold uppercase tracking-[0.3em] text-gray-400 mb-1.5">
                  <span>Today's Usage</span>
                  <span className="text-white">{dailyUsage.used} / {dailyUsage.limit}</span>
                </div>
                <div className="h-1.5 w-full bg-white/5 rounded-full overflow-hidden">
                  <div
                    className={`h-full rounded-full transition-all ${dailyUsage.used >= dailyUsage.limit ? 'bg-red-500' : 'bg-purple-500'}`}
                    style={{ width: `${Math.min(100, (dailyUsage.used / dailyUsage.limit) * 100)}%` }}
                  />
                </div>
                <p className="text-[10px] text-gray-500 mt-1.5">
                  {dailyUsage.remaining > 0 ? `${dailyUsage.remaining} remaining today` : 'Daily limit reached'}
                </p>
              </div>
            ) : ft.eligible ? (
              <div className="rounded-2xl border border-amber-200/20 bg-amber-500/10 px-4 py-3 flex flex-col items-end">
                <p className="text-[10px] font-bold uppercase tracking-[0.25em] text-amber-400">Free Trial</p>
                <p className="text-xs text-amber-300/70 mt-0.5">{ft.trial_remaining} of {ft.trial_limit} videos remaining</p>
              </div>
            ) : (
              <div className="rounded-2xl border border-red-500/20 bg-red-500/10 px-4 py-3 flex flex-col items-end">
                <p className="text-[10px] font-bold uppercase tracking-[0.25em] text-red-400">Trial Ended</p>
                <p className="text-xs text-red-300/70 mt-0.5">Subscribe to continue</p>
              </div>
            )}
          </div>
        </section>
      )}

      <AnimatePresence mode="wait">
      {status === 'idle' && currentStep === 1 && (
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
                  onClick={() => { setSelectedNiche(niche); setTopic(''); setCustomTopic(''); setCustomNicheName(''); setShowAllTopics(false); setCurrentStep(2); }}
                  className={`group relative p-6 rounded-3xl border transition-all flex flex-col justify-between gap-4 text-left h-56 btn-animated-border ${
                    selectedNiche?.id === niche.id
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

      {status === 'idle' && currentStep === 2 && selectedNiche && (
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
                onClick={() => setCurrentStep(1)}
                className="text-[10px] font-semibold uppercase tracking-[0.3em] text-gray-400 border border-white/10 rounded-full px-4 py-2 bg-white/5 hover:text-white transition-colors flex items-center gap-2"
              >
                ← Back
              </button>
            </div>

            {selectedNiche.id === 'custom' ? (
              <div className="space-y-4">
                <input
                  type="text"
                  value={customNicheName}
                  onChange={e => setCustomNicheName(e.target.value)}
                  placeholder="Enter Niche Name (e.g. Motivation, Coding, Facts)"
                  className="w-full px-5 py-4 rounded-2xl bg-white/5 border border-white/10 text-white placeholder-gray-500 text-sm focus:outline-none focus:border-purple-500/50 focus:ring-2 focus:ring-purple-500/10 transition-colors"
                />
                <textarea
                  value={customTopic}
                  onChange={e => setCustomTopic(e.target.value)}
                  placeholder="Enter your exact prompt or video content here..."
                  rows={4}
                  className="w-full px-5 py-4 rounded-2xl bg-white/5 border border-white/10 text-white placeholder-gray-500 text-sm focus:outline-none focus:border-purple-500/50 focus:ring-2 focus:ring-purple-500/10 transition-colors resize-none"
                />
              </div>
            ) : (
              <div className="space-y-4">
                {topicsLoading ? (
                  <div className="flex flex-wrap gap-2">
                    {Array.from({ length: 8 }).map((_, i) => (
                      <div key={i} className="h-10 rounded-full bg-white/5 border border-white/10 animate-pulse" style={{ width: `${100 + (i % 4) * 40}px` }} />
                    ))}
                  </div>
                ) : (
                  <div className="flex flex-wrap gap-3">
                    {(showAllTopics ? hotTopics : hotTopics.slice(0, 10)).map((t) => (
                      <button
                        key={t}
                        onClick={() => { setTopic(t); setCustomTopic('') }}
                        className={`px-5 py-2.5 rounded-full text-sm font-semibold border transition-all ${
                          topic === t && !customTopic.trim()
                            ? 'bg-white text-black border-white shadow-[0_0_15px_rgba(255,255,255,0.2)]'
                            : 'bg-white/5 text-gray-400 border-white/10 hover:border-white/30 hover:text-white'
                        }`}
                      >
                        {t}
                      </button>
                    ))}
                    {hotTopics.length > 10 && (
                      <button
                        onClick={() => setShowAllTopics(v => !v)}
                        className="px-5 py-2.5 rounded-full text-sm font-semibold border border-dashed border-white/20 text-gray-500 hover:border-white/50 hover:text-white transition-all"
                      >
                        {showAllTopics ? 'Show less' : `+${hotTopics.length - 10} more`}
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
                  value={customTopic}
                  onChange={e => { setCustomTopic(e.target.value); setTopic('') }}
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
                   <selectedNiche.icon className="w-4 h-4 text-gray-400" />
                   {selectedNiche.title}
                 </p>
              </div>
              <div className="w-full md:w-auto">
                <button
                  onClick={startProduction}
                  disabled={
                    !(topic || customTopic.trim()) ||
                    (!isAdmin && (
                      (ft.ever_purchased && dailyUsage.remaining <= 0) ||
                      (!ft.ever_purchased && !ft.eligible)
                    ))
                  }
                  className="w-full md:w-auto px-10 py-4 rounded-2xl font-semibold text-sm text-black bg-white hover:bg-gray-200 active:scale-[0.98] transition-all shadow-[0_0_20px_rgba(255,255,255,0.2)] disabled:opacity-40 disabled:cursor-not-allowed disabled:shadow-none"
                >
                  {!isAdmin && ft.ever_purchased && dailyUsage.remaining <= 0
                    ? 'Daily Limit Reached'
                    : !isAdmin && !ft.ever_purchased && !ft.eligible
                    ? 'Trial Ended'
                    : !isAdmin && ft.eligible
                    ? `Generate Free Trial Video`
                    : 'Initialize Production'}
                </button>
              </div>
            </div>
          </section>
        </motion.div>
      )}

      {status === 'generating' && (
        <motion.div
          key="production"
          initial={{ opacity: 0, x: -20 }}
          animate={{ opacity: 1, x: 0 }}
          exit={{ opacity: 0, x: 20 }}
          className="space-y-4 w-full"
        >
          {/* Queue banner */}
          {queuePosition > 0 && (
            <motion.div
              initial={{ opacity: 0, y: -6 }}
              animate={{ opacity: 1, y: 0 }}
              className="flex items-center gap-3 px-5 py-3.5 rounded-2xl bg-amber-500/10 border border-amber-500/20"
            >
              <span className="text-amber-400 text-base leading-none">⏳</span>
              <div>
                <p className="text-xs font-semibold text-amber-300">Queue position ~{queuePosition}</p>
                <p className="text-[11px] text-amber-400/70 mt-0.5">Estimated wait: {estimatedWait} min</p>
              </div>
            </motion.div>
          )}

          <div className="grid grid-cols-1 lg:grid-cols-[1fr_350px] gap-6">
            {/* Left — stage list */}
            <div className="glass-card space-y-6">
              <div>
                <p className="text-[10px] uppercase tracking-[0.3em] text-gray-500">Step 3</p>
                <h2 className="text-3xl md:text-4xl font-semibold tracking-tight text-white font-space mt-2">
                  Building {selectedNiche?.title}
                </h2>
                <p className="text-sm text-gray-400 mt-2 leading-relaxed">
                  Your production is running on our cloud instances. Please do not close this window.
                </p>
              </div>

              <div className="space-y-3">
                {stages.map((step, i) => (
                  <motion.div
                    key={step.label}
                    initial={{ opacity: 0, x: -6 }}
                    animate={{ opacity: 1, x: 0 }}
                    transition={{ delay: i * 0.07 }}
                    className={`relative flex items-center justify-between rounded-2xl px-5 py-4 border transition-all overflow-hidden ${
                      step.active
                        ? 'bg-purple-600/10 border-purple-500/40 shadow-[0_0_0_1px_rgba(168,85,247,0.15),0_4px_16px_rgba(168,85,247,0.1)]'
                        : step.done
                        ? 'bg-white/5 border-white/10'
                        : 'bg-white/3 border-white/5'
                    }`}
                  >
                    {/* Active sweep shimmer */}
                    {step.active && (
                      <motion.div
                        className="absolute inset-0 bg-linear-to-r from-transparent via-purple-500/10 to-transparent pointer-events-none"
                        animate={{ x: ['-100%', '200%'] }}
                        transition={{ duration: 1.8, repeat: Infinity, ease: 'linear' }}
                      />
                    )}

                    <div className="flex items-center gap-4 relative z-10">
                      {/* Step icon */}
                      <div className={`w-10 h-10 rounded-xl flex items-center justify-center shrink-0 transition-all ${
                        step.active
                          ? 'bg-purple-500/20 border border-purple-500/40'
                          : step.done
                          ? 'bg-green-500/15 border border-green-500/30'
                          : 'bg-white/5 border border-white/10'
                      }`}>
                        {step.done ? (
                          <CheckCircle className="w-5 h-5 text-green-400" />
                        ) : step.active ? (
                          <RefreshCw className="w-5 h-5 text-purple-400 animate-spin" style={{ animationDuration: '1.2s' }} />
                        ) : (
                          <span className="w-2 h-2 rounded-full bg-gray-600" />
                        )}
                      </div>

                      <div>
                        <span className={`text-sm font-semibold ${step.active ? 'text-white' : step.done ? 'text-gray-300' : 'text-gray-500'}`}>
                          {step.label}
                        </span>
                        {step.active && (
                          <p className="text-[10px] text-purple-400 mt-0.5 uppercase tracking-[0.2em]">Running…</p>
                        )}
                      </div>
                    </div>

                    <div className="relative z-10">
                      {step.active ? (
                        <span className="flex gap-1 items-center">
                          {[0, 1, 2].map(j => (
                            <span
                              key={j}
                              className="w-2 h-2 rounded-full bg-purple-400"
                              style={{
                                animation: 'bounce 0.8s ease-in-out infinite',
                                animationDelay: `${j * 0.18}s`,
                              }}
                            />
                          ))}
                        </span>
                      ) : (
                        <span className={`text-[11px] font-bold uppercase tracking-[0.2em] ${
                          step.done ? 'text-green-400' : 'text-gray-600'
                        }`}>
                          {step.done ? '✓ Done' : 'Queued'}
                        </span>
                      )}
                    </div>
                  </motion.div>
                ))}
              </div>

              {cancelError && (
                <div className="mt-4 p-4 bg-red-500/10 border border-red-500/20 rounded-xl flex items-start gap-3">
                  <AlertCircle className="w-5 h-5 text-red-400 shrink-0 mt-0.5" />
                  <p className="text-sm text-red-300">{cancelError}</p>
                </div>
              )}
            </div>

            {/* Right — history snippet removed for focus in full-width wizard */}
            <div className="glass-card flex flex-col justify-center items-center text-center p-8 space-y-6">
               <div className="w-20 h-20 rounded-full border-4 border-white/5 border-t-purple-500 animate-spin" />
               <div>
                 <p className="text-xl font-bold text-white mb-2">{progress}%</p>
                 <p className="text-sm text-gray-400">Rendering video assets</p>
               </div>
               
               {activeJobId && (
                 <button
                   onClick={cancelGeneration}
                   disabled={cancelPending}
                   className="mt-6 px-6 py-2.5 rounded-full border border-red-500/30 text-red-400 text-xs font-semibold uppercase tracking-widest hover:bg-red-500/10 transition-colors disabled:opacity-50"
                 >
                   {cancelPending ? 'Cancelling...' : 'Cancel Build'}
                 </button>
               )}
            </div>
          </div>
        </motion.div>
      )}

      {(status === 'complete' || status === 'error' || status === 'cancelled') && (
        <motion.div
          key="result"
          initial={{ opacity: 0, x: -20 }}
          animate={{ opacity: 1, x: 0 }}
          exit={{ opacity: 0, x: 20 }}
          className="bg-gray-50 border border-gray-200 p-8 md:p-12 rounded-[2rem] shadow-[0_20px_40px_rgba(17,17,17,0.1)] w-full max-w-5xl mx-auto"
        >
          <div className="grid grid-cols-1 lg:grid-cols-[1fr_360px] gap-10 items-center">
            <div className="space-y-6">
              <p className="text-[11px] uppercase tracking-[0.3em] text-gray-500">Step 4</p>
              <h2 className="text-4xl md:text-5xl font-semibold tracking-tight text-[#111111] font-space">
                {status === 'complete' ? 'Production Complete' : status === 'cancelled' ? 'Generation Cancelled' : 'Render Failed'}
              </h2>
              <p className="text-base text-gray-600 leading-relaxed max-w-lg">
                {status === 'complete'
                  ? 'Your video package is ready. You can preview it, download it to your device, or push it straight to YouTube Shorts.'
                  : error || 'An unexpected error occurred during the rendering sequence.'}
              </p>
            </div>

            <div className="bg-white border border-gray-200 rounded-[2rem] p-8 space-y-4 shadow-sm">
              {status === 'complete' && downloadUrl ? (
                <div className="w-full aspect-[9/16] rounded-2xl overflow-hidden border border-gray-200 bg-black/5 relative group max-h-[400px]">
                  <video 
                    src={downloadUrl}
                    className="w-full h-full object-contain"
                    autoPlay
                    loop
                    muted
                    playsInline
                    controls
                  />
                </div>
              ) : (
                <div className="w-16 h-16 rounded-2xl bg-white border border-gray-200 flex items-center justify-center shadow-sm">
                  {status === 'complete'
                    ? <CheckCircle className="w-8 h-8 text-green-500" />
                    : <AlertCircle className="w-8 h-8 text-red-500" />}
                </div>
              )}

              {status === 'complete' && downloadUrl && (
                <>
                  {/* ── Download button ── */}
                  <button
                    onClick={async () => {
                      try {
                        const res = await getVideoPresignedUrl(activeJobId, authHeaders(), true)
                        if (res.data?.url) {
                          const a = document.createElement('a')
                          a.href = res.data.url
                          a.download = `hubive_${selectedNiche?.id || 'custom'}_${Date.now()}.mp4`
                          document.body.appendChild(a)
                          a.click()
                          document.body.removeChild(a)
                        }
                      } catch (err) {
                        console.error('Download error:', err)
                      }
                    }}
                    className="w-full px-6 py-4 bg-[#111111] text-white font-semibold tracking-wide text-sm rounded-2xl flex items-center justify-center gap-3 hover:bg-[#0c0c0c] transition-all shadow-[0_10px_20px_rgba(17,17,17,0.1)]"
                  >
                    <span className="w-8 h-8 rounded-full bg-white/10 flex items-center justify-center">
                      <Download className="w-4 h-4 text-white" />
                    </span>
                    Download Build
                  </button>
                </>
              )}
              <button
                onClick={resetRunState}
                className="w-full px-6 py-4 bg-transparent border-2 border-gray-200 font-semibold tracking-wide text-sm rounded-2xl text-gray-500 hover:border-gray-300 hover:text-[#111111] transition-all mt-4"
              >
                Start New Production
              </button>
            </div>
          </div>
        </motion.div>
      )}
      </AnimatePresence>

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
      {/* ── Floating video preview modal ── */}
      <VideoPreviewModal
        open={previewOpen}
        onClose={() => setPreviewOpen(false)}
        videoUrl={downloadUrl || null}
        title={topic || customTopic || selectedNiche?.title || ''}
        subtitle={selectedNiche?.title || ''}
        onDownload={async () => {
          try {
            const resp = await fetch(downloadUrl)
            const blob = await resp.blob()
            const blobUrl = URL.createObjectURL(blob)
            const a = document.createElement('a')
            a.href = blobUrl
            a.download = `hubive_${selectedNiche?.id || 'custom'}_${Date.now()}.mp4`
            document.body.appendChild(a)
            a.click()
            document.body.removeChild(a)
            URL.revokeObjectURL(blobUrl)
          } catch {
            const a = document.createElement('a')
            a.href = downloadUrl
            a.download = `hubive_${selectedNiche?.id || 'custom'}_${Date.now()}.mp4`
            document.body.appendChild(a)
            a.click()
            document.body.removeChild(a)
          }
        }}
      />
    </>
  )
}
