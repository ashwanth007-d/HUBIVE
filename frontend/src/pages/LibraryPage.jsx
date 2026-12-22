import { useOutletContext } from 'react-router-dom'
import { useState } from 'react'
import { Film, Download, RefreshCw, Wallet, Leaf, Ghost, Play, Sparkles } from 'lucide-react'
// UploadCloud, ExternalLink, AlertTriangle were only used by the YouTube upload card (disabled)
import { getVideoPresignedUrl } from '../lib/api'
// import { uploadYoutubeVideo } from '../lib/api' // YouTube OAuth disabled
import VideoPreviewModal from '../components/VideoPreviewModal'

const Niches = [
  { id: 'money', title: 'Money & Wealth', icon: Wallet },
  { id: 'healthy_foods', title: 'Healthy Foods', icon: Leaf },
  { id: 'creepy_story_telling', title: 'Creepy Stories', icon: Ghost },
  { id: 'custom', title: 'Custom Niche', icon: Sparkles },
]

export default function LibraryPage() {
  const { myVideos, videosLoading, videosError, authHeaders } = useOutletContext()
  const [downloadingId, setDownloadingId] = useState(null)
  // const [uploadingId, setUploadingId] = useState(null) // YouTube OAuth disabled
  // const [uploadErrors, setUploadErrors] = useState({}) // YouTube OAuth disabled

  // ── Preview state ──
  const [previewingId, setPreviewingId] = useState(null)   // video currently being fetched for preview
  const [previewData, setPreviewData] = useState(null)      // { url, video } once loaded
  const [previewOpen, setPreviewOpen] = useState(false)

  // YouTube OAuth disabled
  // const formatYoutubeStatus = (status) => {
  //   if (!status) return 'Not started'
  //   return status.replace(/_/g, ' ')
  // }

  // const handleUpload = async (video) => {
  //   if (!video?.id || uploadingId) return
  //   setUploadingId(video.id)
  //   setUploadErrors((prev) => ({ ...prev, [video.id]: '' }))
  //   try {
  //     await uploadYoutubeVideo(video.id, authHeaders())
  //     await loadMyVideos()
  //   } catch (err) {
  //     const msg = err.response?.data?.detail || err.response?.data?.error || 'Upload failed.'
  //     setUploadErrors((prev) => ({ ...prev, [video.id]: msg }))
  //   } finally {
  //     setUploadingId(null)
  //   }
  // }

  const handleDownload = async (video) => {
    if (!video?.id || downloadingId) return
    setDownloadingId(video.id)
    try {
      const res = await getVideoPresignedUrl(video.id, authHeaders())
      const url = res.data?.url
      if (!url) throw new Error('Missing download URL')
      // Fetch as blob so the browser saves to local storage instead of opening a new tab
      // (cross-origin URLs ignore the `download` attribute in most browsers)
      const filename = `video_${video.id}.mp4`
      try {
        const response = await fetch(url)
        const blob = await response.blob()
        const blobUrl = URL.createObjectURL(blob)
        const a = document.createElement('a')
        a.href = blobUrl
        a.download = filename
        document.body.appendChild(a)
        a.click()
        document.body.removeChild(a)
        URL.revokeObjectURL(blobUrl)
      } catch {
        // Fallback: direct link (e.g. if fetch is blocked by CORS)
        const a = document.createElement('a')
        a.href = url
        a.download = filename
        document.body.appendChild(a)
        a.click()
        document.body.removeChild(a)
      }
    } catch (err) {
      console.error('Download failed', err)
    } finally {
      setDownloadingId(null)
    }
  }

  // ── Preview helpers ──
  const handlePreview = async (video) => {
    if (!video?.id || previewingId) return
    setPreviewingId(video.id)
    setPreviewOpen(true)          // open immediately – spinner shows while loading
    setPreviewData(null)
    try {
      const res = await getVideoPresignedUrl(video.id, authHeaders())
      const url = res.data?.url
      if (!url) throw new Error('Missing URL')
      setPreviewData({ url, video })
    } catch (err) {
      console.error('Preview failed', err)
      setPreviewOpen(false)
    } finally {
      setPreviewingId(null)
    }
  }

  const closePreview = () => {
    setPreviewOpen(false)
    setPreviewData(null)
  }

  return (
    <div className="space-y-8">
      <section className="glass-card">
        <div className="flex flex-col lg:flex-row lg:items-end lg:justify-between gap-6">
          <div>
            <p className="text-[10px] uppercase tracking-[0.3em] text-gray-500">History</p>
            <h2 className="text-4xl md:text-5xl font-semibold tracking-tight leading-[1.05] font-space text-white mt-2">
              Generated Video History
            </h2>
            <p className="text-sm text-gray-400 mt-3">
              Every completed render is stored here. Download your MP4 any time.
            </p>
          </div>
        </div>
      </section>

      {videosLoading ? (
        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-4">
          {Array.from({ length: 6 }).map((_, i) => (
            <div key={i} className="h-36 rounded-2xl bg-white/5 border border-white/10 animate-pulse" />
          ))}
        </div>
      ) : videosError ? (
        <div className="glass-card !p-5 flex items-center gap-3 text-sm text-gray-400">
          <Film className="w-5 h-5 text-gray-500" />
          {videosError}
        </div>
      ) : myVideos.length === 0 ? (
        <div className="glass-card flex flex-col items-center justify-center py-24 gap-4 text-center">
          <div className="w-14 h-14 rounded-2xl bg-white/5 border border-white/10 flex items-center justify-center">
            <Film className="w-6 h-6 text-gray-500" />
          </div>
          <p className="text-sm text-gray-400">No videos yet. Head to Generate to launch your first production.</p>
        </div>
      ) : (
        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-4">
          {myVideos.map((video) => {
            const niche = Niches.find(n => n.id === video.niche)
            const NicheIcon = niche?.icon || Film
            const date = new Date(video.created_at).toLocaleDateString('en-US', { month: 'short', day: 'numeric', year: 'numeric' })
            // YouTube OAuth disabled
            // const youtubeStatus = video.youtube_status
            // const youtubeReady = youtubeStatus === 'ready_for_approval' || youtubeStatus === 'approved'
            // const youtubeFailed = youtubeStatus === 'failed'
            // const youtubeUploading = youtubeStatus === 'uploading'
            // const youtubeUploaded = youtubeStatus === 'uploaded'
            // const youtubeError = uploadErrors[video.id] || video.youtube_error
            return (
              <div key={video.id} className="glass-card !p-5 flex flex-col gap-4">
                <div className="flex items-start gap-3">
                  <div className="w-9 h-9 rounded-xl bg-white/10 border border-white/20 flex items-center justify-center icon-tile shrink-0">
                    <NicheIcon className="w-4 h-4 text-white" />
                  </div>
                  <div className="min-w-0">
                    <p className="text-[10px] uppercase tracking-[0.25em] text-gray-500">{niche?.title || video.niche}</p>
                    <p className="text-sm font-semibold text-white mt-0.5 truncate">{video.template || 'Random topic'}</p>
                  </div>
                </div>

                {/* YouTube upload card — YouTube OAuth disabled
                <div className="rounded-xl border border-gray-200 bg-white px-3 py-2 flex items-center justify-between gap-3">
                  <div className="min-w-0">
                    <p className="text-[9px] uppercase tracking-[0.2em] text-gray-400">YouTube</p>
                    <p className="text-xs font-semibold text-[#111111] truncate">{formatYoutubeStatus(youtubeStatus)}</p>
                  </div>
                  <div className="flex items-center gap-2">
                    {video.youtube_url ? (
                      <a
                        href={video.youtube_url}
                        target="_blank"
                        rel="noreferrer"
                        className="px-3 py-1.5 rounded-xl border border-gray-200 text-[9px] font-semibold uppercase tracking-[0.2em] text-gray-500 hover:text-[#111111] flex items-center gap-1"
                      >
                        <ExternalLink className="w-3 h-3" />
                        View
                      </a>
                    ) : (youtubeReady || youtubeFailed) ? (
                      <button
                        onClick={() => handleUpload(video)}
                        disabled={uploadingId === video.id || youtubeUploading}
                        className="px-3 py-1.5 rounded-xl bg-[#111111] text-[#f6f1e8] text-[9px] font-bold uppercase tracking-[0.2em] flex items-center gap-1 disabled:opacity-50"
                      >
                        {uploadingId === video.id ? (
                          <RefreshCw className="w-3 h-3 animate-spin" />
                        ) : (
                          <UploadCloud className="w-3 h-3" />
                        )}
                        {youtubeFailed ? 'Retry' : 'Upload'}
                      </button>
                    ) : youtubeUploading ? (
                      <span className="text-[9px] font-semibold uppercase tracking-[0.2em] text-indigo-500">Uploading</span>
                    ) : youtubeUploaded ? (
                      <span className="text-[9px] font-semibold uppercase tracking-[0.2em] text-green-600">Uploaded</span>
                    ) : (
                      <span className="text-[9px] font-semibold uppercase tracking-[0.2em] text-gray-400">Not ready</span>
                    )}
                  </div>
                </div>

                {youtubeError && (
                  <div className="rounded-xl border border-amber-200 bg-amber-50 px-3 py-2 text-[11px] text-amber-800 font-semibold flex items-center gap-2">
                    <AlertTriangle className="w-3.5 h-3.5" />
                    {youtubeError}
                  </div>
                )}
                */}
                <div className="flex items-center justify-between">
                  <span className="text-[10px] text-gray-400">{date}</span>
                  {video.zip_url ? (
                    <div className="flex items-center gap-2">
                      {/* ── Preview button ── */}
                      <button
                        onClick={() => handlePreview(video)}
                        disabled={!!previewingId}
                        title="Preview video"
                        className="flex items-center justify-center w-7 h-7 rounded-xl border border-white/10 bg-white/5 text-gray-400 hover:text-white hover:border-white/20 transition-all disabled:opacity-40"
                      >
                        {previewingId === video.id ? (
                          <RefreshCw className="w-3 h-3 animate-spin" />
                        ) : (
                          <Play className="w-3 h-3" />
                        )}
                      </button>
                      {/* ── Download button ── */}
                      <button
                        onClick={() => handleDownload(video)}
                        className="flex items-center gap-1.5 px-3 py-1.5 rounded-xl bg-white text-black text-[10px] font-bold uppercase tracking-[0.2em] hover:bg-gray-200 transition-all btn-animated-border"
                      >
                        {downloadingId === video.id ? (
                          <RefreshCw className="w-3 h-3 animate-spin" />
                        ) : (
                          <Download className="w-3 h-3" />
                        )}
                        <span>Download</span>
                      </button>
                    </div>
                  ) : (
                    <span className="text-[10px] text-gray-400 italic">Missing MP4 URL</span>
                  )}
                </div>
              </div>
            )
          })}
        </div>
      )}

      {/* ── Floating video preview modal ── */}
      <VideoPreviewModal
        open={previewOpen}
        onClose={closePreview}
        loading={!!previewingId}
        videoUrl={previewData?.url ?? null}
        title={previewData?.video?.template || 'Generated Video'}
        subtitle={Niches.find(n => n.id === previewData?.video?.niche)?.title}
        onDownload={previewData?.video ? () => handleDownload(previewData.video) : null}
      />
    </div>
  )
}
