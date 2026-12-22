import { useRef, useState } from 'react'
import { useNavigate, Link, useLocation } from 'react-router-dom'
import { Helmet } from 'react-helmet-async'
import Logo from '../components/Logo'
import { motion, useScroll, useTransform, AnimatePresence } from 'framer-motion'
import {
  Zap, TrendingUp, Film, Wallet, Leaf, Ghost,
  CheckCircle, ArrowRight, Sparkles, Clock, Rocket, Search, Menu, X
} from 'lucide-react'

const plans = [
  {
    name: 'Weekly',
    price: '₹899',
    originalPrice: '₹999',
    highlight: 'Starter',
    description: 'Try the full pipeline for 7 days.',
    features: ['3 videos / day', 'All 3 niches', '7-day access'],
  },
  {
    name: 'Monthly',
    price: '₹2,999',
    originalPrice: '₹3,499',
    highlight: 'Most Popular',
    description: 'Best value for consistent creators.',
    features: ['3 videos / day', 'All 3 niches', '30-day access'],
    popular: true,
  },
  {
    name: '3 Months',
    price: '₹7,999',
    originalPrice: '₹9,999',
    highlight: 'Best Value',
    description: 'Maximum savings for serious creators.',
    features: ['3 videos / day', 'All 3 niches', '90-day access'],
  },
  {
    name: 'Priority',
    price: '₹3,499',
    originalPrice: '₹4,999',
    highlight: 'Premium',
    description: 'Priority queue + faster processing for 30 days.',
    features: ['3 videos / day', 'All 3 niches', '30-day priority access'],
  },
]

const niches = [
  { icon: Wallet, title: 'Money & Wealth', desc: 'Finance hacks, wealth engineering, and the millionaire mindset.' },
  { icon: Leaf, title: 'Healthy Foods', desc: 'Nutrition alchemy, longevity recipes, and wellness transformations.' },
  { icon: Ghost, title: 'Creepy Stories', desc: 'Urban legends, deep-web mysteries, and psychological horror.' },
]

const steps = [
  { n: '01', icon: Zap, title: 'Pick Your Niche', desc: 'Choose from Money, Health, or Creepy Stories - each pre-loaded with viral hooks.' },
  { n: '02', icon: Film, title: 'Click Generate', desc: 'Our system writes the script, voices it, and assembles the video automatically.' },
  { n: '03', icon: TrendingUp, title: 'Download & Upload', desc: 'Get a finished MP4. Upload directly to YouTube Shorts - no editing needed.' },
]

const fadeUp = {
  initial: { opacity: 0, y: 24 },
  whileInView: { opacity: 1, y: 0 },
  viewport: { once: true, margin: "-50px" },
  transition: { duration: 0.6, ease: [0.16, 1, 0.3, 1] },
}

const staggerContainer = {
  initial: {},
  whileInView: {
    transition: {
      staggerChildren: 0.15
    }
  },
  viewport: { once: true, margin: "-50px" },
}

const staggerItem = {
  initial: { opacity: 0, y: 20 },
  whileInView: { opacity: 1, y: 0 },
  transition: { duration: 0.6, ease: [0.16, 1, 0.3, 1] }
}

const seoData = {
  'true-crime-shorts-generator': { title: 'True Crime Shorts Generator | Hubive', desc: 'Automate true crime shorts and capture audience attention instantly.' },
  'history-video-generator': { title: 'History Video Generator | Hubive', desc: 'Create engaging historical videos and shorts on autopilot.' },
  'motivational-shorts-generator': { title: 'Motivational Shorts Generator | Hubive', desc: 'Generate highly engaging motivational shorts for YouTube and TikTok.' },
  'stoicism-content-generator': { title: 'Stoicism Content Generator | Hubive', desc: 'Automate stoic quotes and philosophy shorts effortlessly.' },
  'unsolved-mysteries-generator': { title: 'Unsolved Mysteries Generator | Hubive', desc: 'Create viral unsolved mystery videos automatically.' },
  'science-facts-shorts': { title: 'Science Facts Shorts Generator | Hubive', desc: 'Turn science facts into captivating short-form videos.' },
  'space-exploration-videos': { title: 'Space Exploration Videos | Hubive', desc: 'Generate breathtaking space exploration videos automatically.' },
  'business-shorts-generator': { title: 'Business Shorts Generator | Hubive', desc: 'Create high-converting business and finance shorts.' },
  'side-hustle-video-generator': { title: 'Side Hustle Video Generator | Hubive', desc: 'Automate content creation for side hustle and money-making niches.' },
  'real-estate-shorts-generator': { title: 'Real Estate Shorts Generator | Hubive', desc: 'Showcase properties and real estate tips with automated shorts.' },
  'psychology-shorts-generator': { title: 'Psychology Shorts Generator | Hubive', desc: 'Generate intriguing psychology facts and tips shorts.' },
  'facts-top-10-generator': { title: 'Top 10 Facts Generator | Hubive', desc: 'Create highly clickable Top 10 lists and facts videos.' },
  'sleep-stories-generator': { title: 'Sleep Stories Generator | Hubive', desc: 'Automate soothing sleep stories and relaxation videos.' },
  'animal-facts-shorts': { title: 'Animal Facts Shorts | Hubive', desc: 'Generate cute and fascinating animal facts shorts.' },
  'documentary-style-videos': { title: 'Documentary Style Video Generator | Hubive', desc: 'Create mini-documentaries automatically with our video engine.' },
  'long-form-video-automation': { title: 'Long Form Video Automation | Hubive', desc: 'Automate your long-form video production from script to edit.' },
  'youtube-long-form-generator': { title: 'YouTube Long Form Generator | Hubive', desc: 'Generate fully-edited, high-retention long-form YouTube videos.' },
  'multi-platform-video-distribution': { title: 'Multi-Platform Video Distribution | Hubive', desc: 'Create once, distribute everywhere. Automate your video workflows.' },
  'bulk-video-creation': { title: 'Bulk Video Creation | Hubive', desc: 'Generate weeks of content in minutes with bulk video creation.' },
  'content-calendar-automation': { title: 'Content Calendar Automation | Hubive', desc: 'Put your content calendar on autopilot with scheduled generation.' },
  'evergreen-content-generator': { title: 'Evergreen Content Generator | Hubive', desc: 'Automate the creation of evergreen videos that generate passive views.' },
  'series-video-generator': { title: 'Series Video Generator | Hubive', desc: 'Easily create a cohesive video series automatically.' },
  'passive-income-youtube': { title: 'Passive Income YouTube Automation | Hubive', desc: 'Build a passive income stream with automated YouTube channels.' },
  'faceless-channel-monetization': { title: 'Faceless Channel Monetization | Hubive', desc: 'Tools and automation to monetize your faceless YouTube channel faster.' },
  'shorts-to-long-form-converter': { title: 'Shorts to Long Form Converter | Hubive', desc: 'Seamlessly transition your short-form ideas into long-form content.' },
  'reddit-horror-stories': { title: 'Reddit Horror Stories Video Generator | Hubive', desc: 'Turn viral Reddit horror stories into engaging videos instantly.' },
  'scary-stories-to-video': { title: 'Scary Stories to Video | Hubive', desc: 'Automate the production of scary storytelling videos.' },
  'mystery-stories-generator': { title: 'Mystery Stories Generator | Hubive', desc: 'Generate suspenseful mystery story videos on autopilot.' },
  'relationship-advice-shorts': { title: 'Relationship Advice Shorts | Hubive', desc: 'Create viral relationship and dating advice shorts.' },
  'fitness-shorts-generator': { title: 'Fitness Shorts Generator | Hubive', desc: 'Automate fitness tips, workouts, and health shorts.' },
  'nutrition-shorts-generator': { title: 'Nutrition Shorts Generator | Hubive', desc: 'Generate engaging nutrition and healthy eating shorts.' },

  'faceless-youtube-channel': { title: 'Faceless YouTube Channel Automation | Hubive', desc: 'Start a faceless YouTube channel effortlessly. Automated short-form video generation for your chosen niche.' },
  'automated-video-generation': { title: 'Automated Video Generation Engine | Hubive', desc: 'Create highly engaging videos automatically. Pick a niche and our engine handles script, voice, and editing.' },
  'youtube-shorts-generator': { title: 'YouTube Shorts Generator | Hubive', desc: 'Generate viral YouTube Shorts in seconds. Ready to upload, perfectly formatted, and fully automated.' },
  'content-automation': { title: 'Content Automation for Creators | Hubive', desc: 'Scale your content production effortlessly. Automate video creation from idea to final MP4.' },
  'faceless-video-generator': { title: 'Faceless Video Generator | Hubive', desc: 'Create stunning faceless videos automatically.' },
  'youtube-automation': { title: 'YouTube Automation Tools | Hubive', desc: 'The complete toolkit for YouTube automation.' },
  'cash-cow-youtube-channel': { title: 'Cash Cow YouTube Channel Generator | Hubive', desc: 'Launch a cash cow YouTube channel with automated videos.' },
  'viral-shorts-generator': { title: 'Viral Shorts Generator | Hubive', desc: 'Generate shorts optimized for virality across all niches.' },
  'tiktok-automation': { title: 'TikTok Automation Engine | Hubive', desc: 'Automate your TikTok content pipeline instantly.' },
  'instagram-reels-generator': { title: 'Instagram Reels Generator | Hubive', desc: 'Create engaging Instagram Reels without showing your face.' },
  'automated-shorts-creation': { title: 'Automated Shorts Creation | Hubive', desc: 'Fully automated short-form video creation platform.' },
  'faceless-channel-ideas': { title: 'Faceless Channel Ideas & Automation | Hubive', desc: 'Discover niches and automate your faceless channel.' },
  'youtube-automation-tools': { title: 'Best YouTube Automation Tools | Hubive', desc: 'The number one tool for automating YouTube shorts.' },
  'short-form-content-generator': { title: 'Short Form Content Generator | Hubive', desc: 'Transform ideas into short-form content seamlessly.' },
  'reddit-stories-to-video': { title: 'Reddit Stories to Video | Hubive', desc: 'Convert Reddit stories into viral shorts automatically.' },
  'creepy-stories-generator': { title: 'Creepy Stories Video Generator | Hubive', desc: 'Automate scary stories into captivating short videos.' },
  'finance-shorts-generator': { title: 'Finance Shorts Generator | Hubive', desc: 'Create wealth and finance shorts instantly.' },
  'health-shorts-generator': { title: 'Health & Fitness Shorts Generator | Hubive', desc: 'Generate healthy food and wellness shorts.' },
  'bulk-shorts-generator': { title: 'Bulk Shorts Generator | Hubive', desc: 'Generate YouTube shorts in bulk for your channel.' },
  'youtube-shorts-automation': { title: 'YouTube Shorts Automation | Hubive', desc: 'End-to-end automation for YouTube shorts.' },
  'faceless-content-creation': { title: 'Faceless Content Creation | Hubive', desc: 'Create content without ever stepping in front of a camera.' },
  'automated-faceless-videos': { title: 'Automated Faceless Videos | Hubive', desc: 'Turn text into faceless videos on autopilot.' },
  'youtube-cash-cow-automation': { title: 'YouTube Cash Cow Automation | Hubive', desc: 'Automate your cash cow channel strategy.' },
  'social-media-video-automation': { title: 'Social Media Video Automation | Hubive', desc: 'Automate your entire video pipeline for social media.' }
}

export default function LandingPage() {
  const navigate = useNavigate()
  const location = useLocation()
  const [mobileMenuOpen, setMobileMenuOpen] = useState(false)

  const { scrollY } = useScroll()
  const yHeroGlow = useTransform(scrollY, [0, 500], [0, 150])

  const timelineRef = useRef(null)
  const { scrollYProgress: scrollYProgressTimeline } = useScroll({
    target: timelineRef,
    offset: ["start center", "end center"]
  })

  const pathKey = location.pathname.split('/').filter(Boolean).pop()
  const currentSeo = seoData[pathKey] || { 
    title: "Hubive — Automated Video Engine", 
    desc: "Type your niche or topic idea, and we’ll turn it into a viral YouTube Short instantly." 
  }

  return (
    <div className="min-h-screen bg-[#050505] text-gray-200 relative overflow-clip selection:bg-purple-500/30 selection:text-white">
      <Helmet>
        <title>{currentSeo.title}</title>
        <meta name="description" content={currentSeo.desc} />
      </Helmet>
      
      {/* Nav */}
      <motion.header
        initial={{ y: -20, opacity: 0 }}
        animate={{ y: 0, opacity: 1 }}
        transition={{ duration: 0.5 }}
        className="fixed inset-x-0 top-0 z-50 bg-[#050505]/80 backdrop-blur-md border-b border-white/10"
      >
        <div className="max-w-7xl mx-auto px-6 h-16 flex items-center justify-between">
          {/* Logo */}
          <Logo size={36} />

          {/* Desktop anchor links */}
          <div className="hidden md:flex items-center gap-2">
            {['Features', 'Niches', 'Pricing'].map(label => (
              <motion.a
                whileHover={{ scale: 1.05 }}
                whileTap={{ scale: 0.95 }}
                key={label}
                href={`#${label.toLowerCase()}`}
                className="px-4 py-2 rounded-full text-xs font-semibold text-gray-400 hover:text-white hover:bg-white/5 border border-transparent transition-all"
              >
                {label}
              </motion.a>
            ))}
          </div>

          {/* Right: CTA buttons + mobile hamburger */}
          <div className="flex items-center gap-2">
            <motion.button
              whileHover={{ scale: 1.05 }}
              whileTap={{ scale: 0.95 }}
              onClick={() => navigate('/login')}
              className="hidden sm:block px-4 py-2 rounded-full text-xs font-semibold text-gray-400 hover:text-white transition-colors btn-animated-border"
            >
              Sign In
            </motion.button>
            <motion.button
              whileHover={{ scale: 1.05 }}
              whileTap={{ scale: 0.95 }}
              onClick={() => navigate('/login')}
              className="px-5 py-2.5 rounded-full text-xs font-bold bg-white text-black hover:bg-gray-200 transition-colors shadow-[0_0_15px_rgba(255,255,255,0.15)] btn-animated-border"
            >
              Get Started
            </motion.button>

            {/* Hamburger — mobile only */}
            <button
              onClick={() => setMobileMenuOpen(v => !v)}
              className="md:hidden w-9 h-9 flex items-center justify-center rounded-xl bg-white/5 border border-white/10 text-gray-400 hover:text-white transition-colors"
              aria-label="Toggle menu"
            >
              {mobileMenuOpen ? <X className="w-4 h-4" /> : <Menu className="w-4 h-4" />}
            </button>
          </div>
        </div>

        {/* Mobile dropdown menu */}
        <AnimatePresence>
          {mobileMenuOpen && (
            <motion.div
              key="mobile-menu"
              initial={{ height: 0, opacity: 0 }}
              animate={{ height: 'auto', opacity: 1 }}
              exit={{ height: 0, opacity: 0 }}
              transition={{ duration: 0.22, ease: 'easeInOut' }}
              className="md:hidden overflow-hidden border-t border-white/10 bg-[#050505]/95 backdrop-blur-md"
            >
              <div className="px-6 py-4 flex flex-col gap-1">
                {['Features', 'Niches', 'Pricing'].map(label => (
                  <a
                    key={label}
                    href={`#${label.toLowerCase()}`}
                    onClick={() => setMobileMenuOpen(false)}
                    className="px-4 py-3 rounded-xl text-sm font-semibold text-gray-300 hover:text-white hover:bg-white/5 transition-all"
                  >
                    {label}
                  </a>
                ))}
                <button
                  onClick={() => { setMobileMenuOpen(false); navigate('/login') }}
                  className="mt-2 w-full px-4 py-3 rounded-xl text-sm font-semibold text-gray-400 hover:text-white hover:bg-white/5 text-left transition-all"
                >
                  Sign In
                </button>
              </div>
            </motion.div>
          )}
        </AnimatePresence>
      </motion.header>

      {/* Vibe Inspired Hero */}
      <section className="relative flex min-h-[500px] w-full flex-col items-center justify-center rounded-md pt-32 pb-20 sm:min-h-[650px] overflow-visible">
        
        {/* Animated Background Orbs */}
        <div className="absolute inset-0 z-0 flex w-full flex-1 scale-x-50 items-center justify-center sm:scale-x-90 sm:scale-y-125 pointer-events-none">
          <motion.div 
            animate={{ 
              scale: [1, 1.1, 1],
              opacity: [0.4, 0.6, 0.4]
            }}
            transition={{ duration: 8, repeat: Infinity, ease: "easeInOut" }}
            style={{ y: yHeroGlow }}
            className="absolute inset-auto z-50 h-44 w-[32rem] -translate-y-1/2 rounded-full blur-[100px] bg-purple-600/70"
          ></motion.div>
          <motion.div 
            animate={{ 
              scale: [1, 1.25, 1],
              opacity: [0.6, 0.9, 0.6]
            }}
            transition={{ duration: 10, repeat: Infinity, ease: "easeInOut", delay: 1 }}
            style={{ y: yHeroGlow, width: '12rem' }}
            className="absolute inset-auto z-30 h-44 -translate-y-[6rem] rounded-full blur-[80px] bg-indigo-500/80" 
          ></motion.div>
          <div className="absolute inset-auto z-40 h-44 w-full -translate-y-[12.5rem] bg-[#050505] opacity-80"></div>
        </div>
        
        <div className="relative z-10 flex flex-col items-center px-5 w-full">
          <motion.div 
            variants={staggerContainer}
            initial="initial"
            animate="whileInView"
            className="mx-auto mt-4 max-w-7xl px-6 text-center sm:mt-0 lg:px-8 w-full"
          >
            <div className="mx-auto max-w-5xl">
              <motion.div variants={staggerItem} className="inline-flex items-center gap-2 px-3 py-1.5 rounded-full bg-white/5 border border-white/10 text-[10px] font-bold uppercase tracking-[0.2em] text-purple-300 mb-8 backdrop-blur-md">
                <img src="/apple-touch-icon.jpeg" alt="" className="w-4 h-4 rounded-md" />
                Hubive Studio
              </motion.div>
              
              <motion.h1 variants={staggerItem} className="text-5xl font-semibold tracking-tighter lg:text-7xl xl:text-[80px] mx-auto bg-linear-to-b/srgb from-white via-white to-white/40 bg-clip-text pb-4 text-transparent font-space leading-[1.1]">
                No Creative? No Problem. <br />We’ve got you covered.
              </motion.h1>
              
              <motion.div variants={staggerItem} className="mt-5">
                <p className="mx-auto max-w-2xl text-lg lg:text-xl leading-8 text-gray-400">
                  Type your niche or topic idea, and we’ll turn it into a viral YouTube Short instantly.
                </p>
              </motion.div>

              {/* Animated CTA Replacement */}
              <motion.div 
                variants={staggerItem} 
                className="mx-auto mt-12 mb-10 w-full flex flex-col items-center justify-center"
              >
                <motion.button
                  whileHover={{ scale: 1.05, boxShadow: "0 0 40px rgba(168,85,247,0.5)" }}
                  whileTap={{ scale: 0.95 }}
                  onClick={() => navigate('/login')}
                  className="relative group px-10 py-4 rounded-full bg-white text-black font-bold text-lg hover:bg-gray-100 transition-all shadow-[0_0_20px_rgba(255,255,255,0.15)] flex items-center gap-3 btn-animated-border"
                >
                  <span className="relative z-10 flex items-center gap-2">
                    Start Generating Now <ArrowRight className="w-5 h-5 group-hover:translate-x-1 transition-transform" />
                  </span>
                </motion.button>
                
                <motion.ul variants={staggerItem} className="mt-8 flex justify-center space-x-10 text-sm font-medium text-white/50 flex-wrap gap-y-4">
                  <li className="flex items-center gap-x-2"><CheckCircle className="h-4 w-4 text-purple-400" />Video ready in less than 30s</li>
                  <li className="flex items-center gap-x-2"><CheckCircle className="h-4 w-4 text-purple-400" />Passes YouTube Filters</li>
                  <li className="flex items-center gap-x-2"><CheckCircle className="h-4 w-4 text-purple-400" />Fully automated pipeline</li>
                </motion.ul>
              </motion.div>
            </div>
          </motion.div>
        </div>
      </section>

      {/* How it works */}
      <section id="features" className="max-w-7xl mx-auto px-6 py-24 relative z-10">
        <motion.div {...fadeUp}>
          <div className="mb-12 text-center">
            <p className="text-[10px] uppercase tracking-[0.3em] text-purple-400 font-semibold">How It Works</p>
            <h2 className="text-3xl md:text-5xl font-semibold font-space mt-3 tracking-tight text-white">Three steps to a finished video.</h2>
          </div>
          
          <div ref={timelineRef} className="relative max-w-4xl mx-auto py-10 mt-10">
            {/* The dotted center line */}
            <div className="absolute left-[30px] md:left-1/2 top-0 bottom-0 w-0 md:-translate-x-1/2 border-l-2 border-dashed border-white/10 z-0"></div>
            
            {/* The solid green scroll progress line */}
            <motion.div 
              className="absolute left-[29px] md:left-1/2 top-0 bottom-0 w-[4px] md:-translate-x-1/2 bg-green-500 z-0 origin-top shadow-[0_0_15px_rgba(34,197,94,0.6)]"
              style={{ scaleY: scrollYProgressTimeline }}
            ></motion.div>

            <div className="flex flex-col gap-12 md:gap-24 relative z-10">
              {steps.map((s, index) => {
                const isEven = index % 2 === 0
                return (
                  <motion.div
                    key={s.n}
                    initial={{ opacity: 0, y: 50 }}
                    whileInView={{ opacity: 1, y: 0 }}
                    viewport={{ once: true, margin: "-100px" }}
                    transition={{ duration: 0.6, ease: [0.16, 1, 0.3, 1] }}
                    className={`flex flex-col md:flex-row items-center w-full ${isEven ? 'md:flex-row-reverse' : ''}`}
                  >
                    {/* Spacer for desktop criss-cross */}
                    <div className="hidden md:block md:w-1/2"></div>
                    
                    {/* Timeline dot */}
                    <div className="absolute left-[30px] md:left-1/2 top-1/2 -translate-x-1/2 -translate-y-1/2 w-5 h-5 rounded-full border-[4px] border-[#050505] bg-green-500 z-10 shadow-[0_0_10px_rgba(34,197,94,0.5)]"></div>
                    
                    {/* The card */}
                    <div className={`w-full pl-16 md:pl-0 md:w-1/2 ${isEven ? 'md:pr-16 text-left md:text-right' : 'md:pl-16 text-left'} relative`}>
                      <div className="bg-white/5 border border-white/10 backdrop-blur-sm rounded-3xl p-8 hover:bg-white/10 transition-colors shadow-lg text-left inline-block w-full">
                        <div className={`flex items-start gap-4 mb-6 ${isEven ? 'md:flex-row-reverse' : ''}`}>
                          <div className="w-14 h-14 rounded-2xl bg-purple-500/10 border border-purple-500/20 flex items-center justify-center shrink-0">
                            <s.icon className="w-6 h-6 text-purple-400" />
                          </div>
                          <span className="text-5xl font-bold font-space text-white/50 leading-none mt-1">{s.n}</span>
                        </div>
                        <h3 className={`text-2xl font-semibold font-space text-white mb-2 ${isEven ? 'md:text-right text-left' : 'text-left'}`}>{s.title}</h3>
                        <p className={`text-sm text-gray-400 leading-relaxed ${isEven ? 'md:text-right text-left' : 'text-left'}`}>{s.desc}</p>
                      </div>
                    </div>
                  </motion.div>
                )
              })}
            </div>
          </div>
        </motion.div>
      </section>

      {/* Niches */}
      <section id="niches" className="max-w-7xl mx-auto px-6 py-24 relative z-10">
        <motion.div {...fadeUp} className="mb-12 text-center">
          <p className="text-[10px] uppercase tracking-[0.3em] text-purple-400 font-semibold">Content Niches</p>
          <h2 className="text-3xl md:text-5xl font-semibold font-space mt-3 tracking-tight text-white">Endless viral possibilities.</h2>
          <p className="mt-5 text-base text-gray-400 max-w-xl mx-auto leading-relaxed">
            Choose from proven niches. Each generation is optimized for maximum engagement.
          </p>
        </motion.div>
        
        <motion.div 
          variants={staggerContainer}
          initial="initial"
          whileInView="whileInView"
          className="grid grid-cols-1 md:grid-cols-2 gap-6"
        >
          {niches.map((n) => {
            const isCustom = n.title === 'Your Custom Idea';
            return (
              <motion.div
                key={n.title}
                variants={staggerItem}
                whileHover={{ scale: 1.02, y: -4 }}
                className={`relative overflow-hidden rounded-[32px] p-6 md:py-6 md:px-8 transition-all duration-500 group cursor-default ${
                  isCustom
                    ? 'bg-gradient-to-br from-purple-900/20 via-purple-900/10 to-transparent border border-purple-500/30 hover:border-purple-400/50 shadow-[0_0_30px_rgba(168,85,247,0.15)] hover:shadow-[0_0_50px_rgba(168,85,247,0.3)]'
                    : 'bg-white/5 border border-white/10 hover:bg-white/10 shadow-lg'
                }`}
              >
                {/* Background Glow */}
                <div className={`absolute -top-20 -right-20 w-64 h-64 blur-[80px] rounded-full transition-colors duration-700 pointer-events-none ${
                  isCustom ? 'bg-purple-500/30 group-hover:bg-purple-500/40' : 'bg-white/5 group-hover:bg-purple-500/10'
                }`} />
                
                <div className="relative z-10 flex flex-col sm:flex-row items-start gap-6">
                  <div className={`w-14 h-14 rounded-2xl flex items-center justify-center shrink-0 transition-all duration-500 ${
                    isCustom
                      ? 'bg-purple-500/20 border border-purple-500/40 shadow-[0_0_15px_rgba(168,85,247,0.4)] group-hover:bg-purple-500/30'
                      : 'bg-white/5 border border-white/10 group-hover:bg-purple-500/10 group-hover:border-purple-500/20'
                  }`}>
                    <n.icon className={`w-6 h-6 transition-colors duration-300 ${isCustom ? 'text-purple-300 group-hover:text-purple-200' : 'text-white group-hover:text-purple-300'}`} />
                  </div>
                  <div className="mt-2 sm:mt-0">
                    <div className="flex items-center gap-3 mb-2">
                      <h3 className={`text-2xl font-semibold font-space transition-colors ${isCustom ? 'text-purple-100' : 'text-white group-hover:text-purple-100'}`}>{n.title}</h3>
                      {isCustom && (
                        <span className="px-2 py-1 rounded-md bg-purple-500/20 border border-purple-500/30 text-[9px] uppercase tracking-wider font-bold text-purple-300">New</span>
                      )}
                    </div>
                    <p className={`text-base leading-relaxed ${isCustom ? 'text-purple-200/70' : 'text-gray-400'}`}>{n.desc}</p>
                  </div>
                </div>
              </motion.div>
            )
          })}
        </motion.div>
      </section>

      {/* Pricing */}
      <section id="pricing" className="max-w-7xl mx-auto px-6 py-28 relative z-10 border-t border-white/5 mt-10">
        <motion.div {...fadeUp} className="mb-14 text-center">
          <p className="text-[10px] uppercase tracking-[0.3em] text-purple-400 font-semibold">Pricing</p>
          <h2 className="text-3xl md:text-5xl font-semibold font-space mt-3 tracking-tight text-white">Simple, transparent plans.</h2>
          <p className="mt-5 text-base text-gray-400">Pay once. Generate daily. Cancel anytime.</p>
        </motion.div>
        
        <motion.div 
          variants={staggerContainer}
          initial="initial"
          whileInView="whileInView"
          className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-6"
        >
          {plans.map((plan) => (
            <motion.div
              key={plan.price}
              variants={staggerItem}
              whileHover={{ y: -8 }}
              className="group rounded-[32px] flex flex-col p-5 backdrop-blur-md transition-all duration-300 bg-white/5 border border-white/10 shadow-lg hover:bg-purple-600/15 hover:border-purple-500/50 hover:shadow-[0_0_40px_rgba(168,85,247,0.2)]"
            >
              <div>
                <p className="text-[10px] font-bold uppercase tracking-[0.25em] text-gray-500 group-hover:text-purple-300 transition-colors">
                  {plan.highlight}
                </p>
                <h3 className="text-2xl font-semibold font-space mt-3 text-white flex items-center gap-2">
                  {plan.name}
                  {plan.popular && (
                    <span className="px-2 py-1 rounded-md bg-purple-500/20 border border-purple-500/30 text-[9px] uppercase tracking-wider font-bold text-purple-300">Recommended</span>
                  )}
                  {plan.highlight === 'Premium' && (
                    <span className="px-2 py-1 rounded-md bg-purple-500/20 border border-purple-500/30 text-[9px] uppercase tracking-wider font-bold text-purple-300">Priority</span>
                  )}
                </h3>
                {plan.originalPrice && (
                  <p className="text-xs mt-3 line-through text-gray-500">
                    {plan.originalPrice}
                  </p>
                )}
                <p className="text-4xl font-semibold font-space mt-1 text-white">{plan.price}</p>
                <p className="text-xs md:text-[13px] mt-3 leading-relaxed text-gray-400 tracking-tight whitespace-nowrap overflow-hidden text-ellipsis">
                  {plan.description}
                </p>
              </div>
              <div className="flex-1 mt-6 pt-6 border-t border-white/10 group-hover:border-purple-500/30 transition-colors space-y-4">
                {plan.features.map(f => (
                  <div key={f} className="flex items-center gap-3 text-sm">
                    <Sparkles className="w-4 h-4 shrink-0 text-gray-500 group-hover:text-purple-400 transition-colors" />
                    <span className="text-gray-300">{f}</span>
                  </div>
                ))}
              </div>
              <motion.button
                whileHover={{ scale: 1.02 }}
                whileTap={{ scale: 0.98 }}
                onClick={() => navigate('/login')}
                className="mt-6 w-full py-3 rounded-2xl text-sm font-semibold transition-all bg-white/10 text-white group-hover:bg-purple-500 group-hover:shadow-[0_0_20px_rgba(168,85,247,0.4)] btn-animated-border"
              >
                Get Started
              </motion.button>
            </motion.div>
          ))}
        </motion.div>
      </section>

      {/* CTA */}
      <section className="max-w-5xl mx-auto px-6 py-28 relative z-10">
        <motion.div
          {...fadeUp}
          className="bg-gradient-to-br from-zinc-900 via-zinc-800 to-zinc-900 border border-white/10 rounded-[48px] p-12 md:p-24 text-center shadow-2xl relative overflow-hidden"
        >
          <motion.div 
            animate={{ rotate: 360 }}
            transition={{ duration: 40, repeat: Infinity, ease: "linear" }}
            className="absolute top-1/2 left-1/2 w-[50rem] h-[50rem] -translate-x-1/2 -translate-y-1/2 bg-purple-500/10 blur-[100px] rounded-full pointer-events-none"
          ></motion.div>
          
          <motion.div 
            whileHover={{ scale: 1.1, rotate: 15 }}
            className="relative z-10 w-20 h-20 rounded-3xl bg-black border border-white/20 flex items-center justify-center mx-auto mb-10 backdrop-blur-md"
          >
            <img src="/apple-touch-icon.jpeg" alt="Logo" className="w-14 h-14 rounded-2xl" />
          </motion.div>
          <h2 className="relative z-10 text-4xl md:text-6xl font-semibold font-space tracking-tight text-white leading-[1.1]">
            Ready to start generating?
          </h2>
          <p className="relative z-10 mt-6 text-lg text-gray-400 max-w-xl mx-auto leading-relaxed">
            Create an account and launch your first video in under 2 minutes. No editing skills, no camera, no crew.
          </p>
          <motion.button
            whileHover={{ scale: 1.05 }}
            whileTap={{ scale: 0.95 }}
            onClick={() => navigate('/login')}
            className="relative z-10 mt-10 inline-flex items-center gap-3 px-10 py-5 rounded-full bg-white text-black font-semibold text-base hover:bg-gray-200 transition-all shadow-[0_0_40px_rgba(255,255,255,0.2)] btn-animated-border group"
          >
            Start Free Trial
            <ArrowRight className="w-5 h-5 group-hover:translate-x-1 transition-transform" />
          </motion.button>
          
          <div className="relative z-10 mt-12 flex flex-wrap items-center justify-center gap-4">
            {['Single Workspace', 'Unified Output', 'Secure Sessions'].map(t => (
              <span key={t} className="px-5 py-2 rounded-full border border-white/10 bg-white/5 text-[10px] font-bold uppercase tracking-[0.2em] text-gray-400 backdrop-blur-md">
                {t}
              </span>
            ))}
          </div>
        </motion.div>
      </section>

      {/* Footer */}
      <footer className="border-t border-white/5 py-10 relative z-10 bg-[#050505]">
        <div className="max-w-7xl mx-auto px-6 flex flex-col md:flex-row items-center justify-between gap-6">
          <Logo size={40} />

          <div className="flex items-center gap-6 text-xs font-semibold text-gray-400">
            <Link to="/privacy-policy" className="hover:text-white transition-colors">Privacy Policy</Link>
            <Link to="/terms-of-service" className="hover:text-white transition-colors">Terms of Service</Link>
          </div>

          <div className="inline-flex items-center gap-3 px-4 py-2.5 bg-white/5 border border-white/10 rounded-xl text-xs font-bold text-gray-400">
            <span className="w-6 h-6 rounded-lg bg-white/10 flex items-center justify-center">
              <Clock className="w-3.5 h-3.5 text-white" />
            </span>
            <span>© 2026 Hubive. All rights reserved.</span>
          </div>
        </div>
      </footer>
    </div>
  )
}
