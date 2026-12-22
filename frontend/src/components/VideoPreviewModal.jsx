import { useEffect, useRef } from 'react'
import { motion, AnimatePresence } from 'framer-motion'
import { X, Download, Loader2 } from 'lucide-react'

/**
 * Floating video preview modal.
 *
 * Props:
 *  open        – boolean, controls visibility
 *  onClose     – () => void
 *  videoUrl    – string | null  (presigned / blob URL of the mp4)
 *  title       – string  (video title shown in header)
 *  subtitle    – string  (optional niche / topic label)
 *  onDownload  – () => void | null  (omit to hide the download button)
 *  loading     – boolean  (show spinner while URL is being fetched)
 */
export default function VideoPreviewModal({
  open,
  onClose,
  videoUrl,
  title,
  subtitle,
  onDownload,
  loading = false,
}) {
  const videoRef = useRef(null)

  // Pause video when modal is closed
  useEffect(() => {
    if (!open && videoRef.current) {
      videoRef.current.pause()
      videoRef.current.currentTime = 0
    }
  }, [open])

  return (
    <AnimatePresence>
      {open && (
        <>
          {/* ── Backdrop ── */}
          <motion.div
            key="preview-backdrop"
            initial={{ opacity: 0 }}
            animate={{ opacity: 1 }}
            exit={{ opacity: 0 }}
            transition={{ duration: 0.2 }}
            onClick={onClose}
            className="fixed inset-0 bg-black/75 backdrop-blur-sm z-[60]"
          />

          {/* ── Floating panel ── */}
          <motion.div
            key="preview-panel"
            initial={{ opacity: 0, y: 32, scale: 0.96 }}
            animate={{ opacity: 1, y: 0, scale: 1 }}
            exit={{ opacity: 0, y: 32, scale: 0.96 }}
            transition={{ type: 'spring', stiffness: 320, damping: 28 }}
            className="fixed z-[61] inset-x-4 bottom-4 md:inset-auto md:bottom-6 md:right-6 md:w-[340px]"
          >
            <div className="bg-[#111111] border border-white/10 rounded-3xl overflow-hidden shadow-[0_28px_64px_rgba(0,0,0,0.65)]">

              {/* Header */}
              <div className="flex items-center justify-between px-5 py-4 border-b border-white/[0.07]">
                <div className="min-w-0 pr-3">
                  <p className="text-[9px] uppercase tracking-[0.3em] text-gray-500">
                    {subtitle || 'Preview'}
                  </p>
                  <p className="text-sm font-semibold text-white truncate mt-0.5">
                    {title || 'Generated Video'}
                  </p>
                </div>
                <button
                  onClick={onClose}
                  aria-label="Close preview"
                  className="shrink-0 w-8 h-8 rounded-full border border-white/10 flex items-center justify-center text-gray-400 hover:text-white hover:border-white/20 transition-all"
                >
                  <X className="w-4 h-4" />
                </button>
              </div>

              {/* Video area — portrait 9 ∶ 16, capped at 55 vh */}
              <div className="relative bg-black w-full" style={{ maxHeight: '55vh', aspectRatio: '9/16' }}>
                {loading ? (
                  <div className="absolute inset-0 flex items-center justify-center">
                    <Loader2 className="w-8 h-8 text-gray-500 animate-spin" />
                  </div>
                ) : videoUrl ? (
                  <video
                    ref={videoRef}
                    src={videoUrl}
                    controls
                    autoPlay
                    playsInline
                    className="w-full h-full object-contain"
                  />
                ) : (
                  <div className="absolute inset-0 flex flex-col items-center justify-center gap-2">
                    <p className="text-gray-500 text-sm">No preview available</p>
                  </div>
                )}
              </div>

              {/* Footer — download CTA */}
              {onDownload && !loading && (
                <div className="px-4 py-4 border-t border-white/[0.07]">
                  <button
                    onClick={() => {
                      onDownload()
                      onClose()
                    }}
                    className="w-full px-5 py-3 bg-white text-[#111111] font-bold text-[11px] uppercase tracking-[0.2em] rounded-2xl flex items-center justify-center gap-2 hover:bg-gray-100 active:scale-[0.98] transition-all"
                  >
                    <Download className="w-4 h-4" />
                    Download Video
                  </button>
                </div>
              )}
            </div>
          </motion.div>
        </>
      )}
    </AnimatePresence>
  )
}
