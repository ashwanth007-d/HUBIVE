import { useEffect } from 'react'
import { Link } from 'react-router-dom'
import { motion } from 'framer-motion'
import { ArrowLeft, ShieldCheck, Clock } from 'lucide-react'
import Logo from '../components/Logo'

export default function LegalPage({ title, updatedAt, intro, sections }) {
  useEffect(() => { window.scrollTo(0, 0) }, [])

  return (
    <div className="min-h-screen relative overflow-x-hidden selection:bg-purple-500/30 selection:text-white">
      {/* ── Glow orb ── */}
      <div className="glow-orb-purple w-[32rem] h-44 left-1/2 -translate-x-1/2 top-0 absolute" />

      {/* ── Header ── */}
      <header className="sticky top-0 z-50 glass-header">
        <div className="w-full px-4 sm:px-6 md:px-8 lg:px-12 h-16 flex items-center justify-between gap-6">
          {/* Logo */}
          <Link to="/" className="flex items-center gap-3 shrink-0">
            <Logo size={36} caption="Batch Renderer" />
          </Link>

          {/* Back button */}
          <Link
            to="/"
            className="inline-flex items-center gap-2 px-4 py-1.5 rounded-full border border-white/10 bg-white/5 text-xs font-semibold text-gray-400 hover:text-white hover:border-white/20 transition-all"
          >
            <ArrowLeft className="w-3.5 h-3.5" />
            Back
          </Link>
        </div>
      </header>

      {/* ── Content ── */}
      <motion.main
        initial={{ opacity: 0, y: 12 }}
        animate={{ opacity: 1, y: 0 }}
        transition={{ duration: 0.35, ease: 'easeOut' }}
        className="relative z-10 w-full px-4 sm:px-6 md:px-8 lg:px-12 py-10 md:py-14"
      >
        {/* Hero card */}
        <section className="glass-card !hover:bg-white/5 mb-8">
          <div className="flex items-center gap-2 mb-5">
            <span className="inline-flex items-center gap-2 px-3 py-1.5 rounded-full bg-white/5 border border-white/10 text-[10px] font-bold uppercase tracking-[0.25em] text-gray-400">
              <ShieldCheck className="w-3.5 h-3.5 text-purple-400" />
              Legal Notice
            </span>
            <span className="text-[10px] font-semibold uppercase tracking-[0.25em] text-gray-500">
              Updated {updatedAt}
            </span>
          </div>

          <h1 className="text-4xl md:text-5xl font-semibold tracking-tight font-space leading-tight text-white">
            {title}
          </h1>
          <p className="mt-4 text-sm md:text-base text-gray-400 leading-relaxed w-full">
            {intro}
          </p>
        </section>

        {/* Section cards */}
        <div className="space-y-4">
          {sections.map((section, i) => (
            <motion.div
              key={section.title}
              initial={{ opacity: 0, y: 8 }}
              animate={{ opacity: 1, y: 0 }}
              transition={{ delay: 0.05 * i, duration: 0.3, ease: 'easeOut' }}
              className="bg-white/5 border border-white/10 rounded-3xl p-6 md:p-7"
            >
              <h2 className="text-base font-semibold font-space tracking-tight text-white">
                {section.title}
              </h2>
              <div className="mt-3 space-y-3 text-sm text-gray-400 leading-relaxed">
                {section.paragraphs.map((paragraph) => (
                  <p key={paragraph}>{paragraph}</p>
                ))}
              </div>
              {section.items?.length ? (
                <ul className="mt-4 space-y-2 text-sm text-gray-400 leading-relaxed">
                  {section.items.map((item) => (
                    <li key={item} className="flex gap-3">
                      <span className="mt-1.75 h-1.5 w-1.5 shrink-0 rounded-full bg-purple-500" />
                      <span>{item}</span>
                    </li>
                  ))}
                </ul>
              ) : null}
            </motion.div>
          ))}
        </div>
      </motion.main>

      {/* ── Footer ── */}
      <footer className="w-full px-4 sm:px-6 md:px-8 lg:px-12 pb-10 mt-6 flex flex-wrap justify-between items-center gap-6">
        <p className="text-[10px] text-gray-500">© 2026 Hubive. All rights reserved.</p>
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
