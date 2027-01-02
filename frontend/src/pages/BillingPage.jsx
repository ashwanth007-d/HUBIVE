import { useState, useEffect } from 'react'
import { useOutletContext, useNavigate } from 'react-router-dom'
import {
  RefreshCw, CheckCircle, AlertCircle, Shield,
  Sparkles, Lock, Loader2, CreditCard, Calendar,
} from 'lucide-react'
import axios from 'axios'
import { API_URL } from '../lib/api'

const API = API_URL

function loadRazorpayScript() {
  return new Promise((resolve) => {
    if (window.Razorpay) { resolve(true); return }
    const script = document.createElement('script')
    script.src = 'https://checkout.razorpay.com/v1/checkout.js'
    script.onload = () => resolve(true)
    script.onerror = () => resolve(false)
    document.body.appendChild(script)
  })
}

function BillingSkeleton() {
  return (
    <div className="space-y-8 animate-pulse">
      <div className="glass-card">
        <div className="h-3 w-32 rounded-full bg-white/10" />
        <div className="h-10 w-72 rounded-2xl bg-white/10 mt-4" />
      </div>
      <div className="h-20 rounded-2xl bg-white/5 border border-white/10" />
      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
        {Array.from({ length: 4 }).map((_, i) => (
          <div key={i} className="h-80 rounded-3xl bg-white/5 border border-white/10" />
        ))}
      </div>
    </div>
  )
}

function formatBillingDate(value) {
  if (!value) return '—'
  try {
    return new Date(value).toLocaleDateString('en-US', { month: 'short', day: 'numeric', year: 'numeric' })
  } catch { return '—' }
}

export default function BillingPage() {
  const {
    session, billingPlans, billingCurrentPlan, billingLoading, razorpayConfigured,
    setBillingCurrentPlan, loadBilling, isAdmin, freeTrial,
    detectedCurrency,
  } = useOutletContext()

  const paymentsAvailable = Boolean(razorpayConfigured)
  const isUSD = detectedCurrency === 'USD'
  const navigate = useNavigate()

  const [payingPlanId, setPayingPlanId] = useState('')
  const [statusMsg, setStatusMsg] = useState(null)

  useEffect(() => {
    if (paymentsAvailable) loadRazorpayScript()
  }, [paymentsAvailable])

  const authHeaders = () => ({ Authorization: `Bearer ${session?.access_token}` })
  const currentPlanId = billingCurrentPlan?.plan_id || 'free'
  const hasActivePlan = billingCurrentPlan?.is_active

  // ── Free trial state ───────────────────────────────────────────────
  const ft = freeTrial || {}
  const hasEverPurchased = ft.ever_purchased || (billingCurrentPlan?.plan_id && billingCurrentPlan.plan_id !== 'free')
  const trialExhausted = ft.trial_exhausted || (ft.trial_used ?? 0) >= (ft.trial_limit ?? 3)
  const trialRemaining = ft.trial_remaining ?? 3
  const trialLimit = ft.trial_limit ?? 3
  const trialUsed = ft.trial_used ?? 0
  const showTrialBanner = !hasEverPurchased && !trialExhausted

  // ── Razorpay checkout ──────────────────────────────────────────────
  const handlePayPlan = async (plan) => {
    if (!paymentsAvailable) {
      setStatusMsg({ type: 'error', text: 'Online payments are currently unavailable. Please contact support or an administrator.' })
      return
    }
    setStatusMsg(null)
    setPayingPlanId(plan.id)

    try {
      const loaded = await loadRazorpayScript()
      if (!loaded) {
        setStatusMsg({ type: 'error', text: 'Failed to load payment gateway. Check your connection and try again.' })
        setPayingPlanId('')
        return
      }

      const { data: checkout } = await axios.post(
        `${API}/api/billing/checkout`,
        { plan_id: plan.id },
        { headers: authHeaders() },
      )

      const inrOptions = {
        method: { upi: true },
        config: {
          display: {
            blocks: { upi: { name: 'UPI / QR', instruments: [{ method: 'upi' }] } },
            sequence: ['block.upi'],
            preferences: { show_default_blocks: true },
          },
        },
      }

      const options = {
        key: checkout.key_id,
        amount: checkout.order.amount,
        currency: checkout.order.currency,
        name: 'Hubive',
        description: checkout.plan.name,
        order_id: checkout.order.id,
        prefill: checkout.prefill,
        theme: { color: '#7c3aed' },
        ...(isUSD ? {} : inrOptions),
        modal: { ondismiss: () => setPayingPlanId('') },
        handler: async (response) => {
          try {
            const { data } = await axios.post(
              `${API}/api/billing/confirm`,
              {
                plan_id: plan.id,
                razorpay_order_id: response.razorpay_order_id,
                razorpay_payment_id: response.razorpay_payment_id,
                razorpay_signature: response.razorpay_signature,
              },
              { headers: authHeaders() },
            )
            setBillingCurrentPlan(data.current_plan)
            await loadBilling(true)
            setStatusMsg({ type: 'success', text: `${plan.name} plan activated!` })
          } catch (err) {
            const msg = err?.response?.data?.detail || 'Payment verification failed. Contact support.'
            setStatusMsg({ type: 'error', text: msg })
          } finally {
            setPayingPlanId('')
          }
        },
      }

      const rzp = new window.Razorpay(options)
      rzp.on('payment.failed', (resp) => {
        setStatusMsg({ type: 'error', text: resp?.error?.description || 'Payment failed. Please try again.' })
        setPayingPlanId('')
      })
      rzp.open()
    } catch (err) {
      const msg = err?.response?.data?.detail || 'Could not initiate payment. Please try again.'
      setStatusMsg({ type: 'error', text: msg })
      setPayingPlanId('')
    }
  }

  // ── Plan card ──────────────────────────────────────────────────────
  const renderPlanCard = (plan, gridClass = '') => {
    const isCurrent = currentPlanId === plan.id && hasActivePlan
    const isPaying = payingPlanId === plan.id
    const isPopular = plan.id === '1_month'

    return (
      <article
        key={plan.id}
        className={`glass-card flex flex-col h-full transition-all ${gridClass} ${
          isCurrent
            ? 'border-purple-500/50 shadow-[0_0_0_1px_rgba(168,85,247,0.2),0_18px_36px_rgba(99,102,241,0.15)]'
            : isPopular
            ? 'border-purple-500/30 shadow-[0_8px_24px_rgba(99,102,241,0.1)]'
            : 'border-white/10 hover:border-white/20'
        }`}
      >
        {/* Header */}
        <div className="flex items-start justify-between gap-3">
          <div className="min-w-0">
            <p className="text-[10px] uppercase tracking-[0.3em] text-gray-500">{plan.highlight}</p>
            <h3 className="text-2xl font-semibold font-space mt-1.5 text-white truncate">{plan.name}</h3>
          </div>
          <div className="shrink-0 flex flex-col items-end gap-1.5">
            {isCurrent && (
              <span className="px-2.5 py-1 rounded-full text-[9px] font-bold uppercase tracking-[0.25em] bg-purple-500 text-white">
                Active
              </span>
            )}
            {isPopular && !isCurrent && (
              <span className="px-2.5 py-1 rounded-full text-[9px] font-bold uppercase tracking-[0.25em] bg-white/10 border border-white/20 text-gray-300">
                Popular
              </span>
            )}
          </div>
        </div>

        {/* Pricing */}
        <div className="mt-4">
          {plan.original_price_label && (
            <div className="flex items-center gap-2 mb-1">
              <span className="text-xs line-through text-gray-500">{plan.original_price_label}</span>
              <span className="px-1.5 py-0.5 rounded text-[9px] font-bold uppercase tracking-[0.15em] bg-amber-400/15 text-amber-300 border border-amber-400/20">
                ☀ Offer
              </span>
            </div>
          )}
          <p className="text-3xl font-space text-white">{plan.price_label}</p>
          <p className="text-xs mt-1.5 text-gray-400 leading-relaxed">{plan.description}</p>
        </div>

        {/* Features */}
        <div className="mt-5 pt-5 border-t border-white/8 space-y-2.5 flex-1">
          {plan.features.map((feature) => (
            <div key={feature} className="flex items-start gap-2.5">
              <Sparkles className="w-3.5 h-3.5 mt-0.5 shrink-0 text-purple-400" />
              <span className="text-xs text-gray-300 leading-relaxed">{feature}</span>
            </div>
          ))}
        </div>

        {/* Active plan details */}
        {isCurrent && (
          <div className="mt-4 pt-4 border-t border-white/8 space-y-2">
            <div className="flex items-center justify-between text-xs">
              <span className="text-gray-500 flex items-center gap-1.5">
                <CreditCard className="w-3 h-3" /> Paid
              </span>
              <span className="font-semibold text-white">{formatBillingDate(billingCurrentPlan?.paid_at)}</span>
            </div>
            <div className="flex items-center justify-between text-xs">
              <span className="text-gray-500 flex items-center gap-1.5">
                <Calendar className="w-3 h-3" /> Expires
              </span>
              <span className="font-semibold text-white">{formatBillingDate(billingCurrentPlan?.current_period_end)}</span>
            </div>
          </div>
        )}

        {/* CTA */}
        <button
          onClick={() => handlePayPlan(plan)}
          disabled={isCurrent || !!payingPlanId || !paymentsAvailable}
          className={`mt-5 w-full py-3 rounded-2xl text-sm font-semibold transition-all flex items-center justify-center gap-2 ${
            isCurrent
              ? 'bg-purple-600/20 border border-purple-500/30 text-white cursor-default'
              : !paymentsAvailable
              ? 'bg-white/10 border border-white/15 text-gray-400 cursor-not-allowed'
              : isPopular
              ? 'bg-purple-600 text-white hover:bg-purple-700 shadow-[0_4px_14px_rgba(124,58,237,0.4)] disabled:opacity-50 disabled:cursor-not-allowed'
              : 'bg-white text-black hover:bg-gray-100 disabled:opacity-50 disabled:cursor-not-allowed'
          }`}
        >
          {isPaying
            ? <><Loader2 className="w-4 h-4 animate-spin" /> Opening…</>
            : isCurrent
            ? 'Current Plan'
            : !paymentsAvailable
            ? 'Payments Unavailable'
            : `Pay ${plan.price_label}`
          }
        </button>
      </article>
    )
  }

  // ── Loading ────────────────────────────────────────────────────────
  if (billingLoading) return <BillingSkeleton />

  // ── Admin view ─────────────────────────────────────────────────────
  if (isAdmin) {
    return (
      <div className="space-y-6">
        <section className="glass-card">
          <p className="text-[10px] uppercase tracking-[0.3em] text-gray-500">Billing</p>
          <h2 className="text-4xl md:text-5xl font-semibold tracking-tight leading-[1.05] font-space text-white mt-2">
            Admin Account
          </h2>
          <p className="text-sm text-gray-400 mt-3 max-w-xl">
            Admins have unlimited video generation — no plan or daily limit applies.
          </p>
        </section>

        <div className="grid grid-cols-1 sm:grid-cols-3 gap-4">
          {[
            { icon: Shield, label: 'Access Level', value: 'Unlimited', sub: 'No daily cap', color: 'text-purple-400', bg: 'bg-purple-500/10 border-purple-500/20' },
            { icon: Sparkles, label: 'Daily Limit', value: 'None', sub: 'Generate freely', color: 'text-green-400', bg: 'bg-green-500/10 border-green-500/20' },
            { icon: CreditCard, label: 'Billing', value: 'Waived', sub: 'Admin privilege', color: 'text-amber-400', bg: 'bg-amber-500/10 border-amber-500/20' },
          ].map(({ icon: Icon, label, value, sub, color, bg }) => (
            <div key={label} className="glass-card flex items-start gap-4">
              <div className={`w-10 h-10 rounded-xl border flex items-center justify-center shrink-0 ${bg}`}>
                <Icon className={`w-5 h-5 ${color}`} />
              </div>
              <div>
                <p className="text-[10px] uppercase tracking-[0.3em] text-gray-500">{label}</p>
                <p className="text-xl font-semibold font-space text-white mt-1">{value}</p>
                <p className="text-xs text-gray-500 mt-0.5">{sub}</p>
              </div>
            </div>
          ))}
        </div>
      </div>
    )
  }

  // ── User view ──────────────────────────────────────────────────────
  return (
    <div className="space-y-6">

      {/* Page header */}
      <section className="glass-card">
        <div className="flex flex-col lg:flex-row lg:items-end lg:justify-between gap-6">
          <div>
            <p className="text-[10px] uppercase tracking-[0.3em] text-gray-500">Billing</p>
            <h2 className="text-4xl md:text-5xl font-semibold tracking-tight leading-[1.05] font-space mt-2 text-white">
              Choose the plan that fits your volume.
            </h2>
            <p className="text-sm text-gray-400 mt-3 max-w-2xl">
              All plans include 3 videos/day across all niches.{' '}
              {isUSD
                ? 'Pay securely via card or international wallet — activates immediately.'
                : 'Pay instantly via UPI or QR — activates immediately.'}
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-2 shrink-0">
            <span className="px-3 py-1.5 rounded-full border border-white/10 bg-white/5 text-[10px] font-semibold uppercase tracking-[0.3em] text-white">
              {billingCurrentPlan?.plan_name || 'Free'}
            </span>
            <span className={`px-3 py-1.5 rounded-full border text-[10px] font-semibold uppercase tracking-[0.3em] ${
              hasActivePlan
                ? 'border-green-500/30 bg-green-500/10 text-green-400'
                : 'border-white/10 bg-white/5 text-gray-400'
            }`}>
              {hasActivePlan ? 'Active' : 'Inactive'}
            </span>
          </div>
        </div>
      </section>

      {/* Payment gateway availability notice */}
      {!paymentsAvailable && (
        <div className="flex items-start gap-3 rounded-2xl border border-amber-500/25 bg-amber-500/10 px-5 py-4 text-sm text-amber-200">
          <AlertCircle className="w-4 h-4 shrink-0 mt-0.5 text-amber-400" />
          <div>
            <p className="font-semibold text-amber-100">Online payments are currently unavailable</p>
            <p className="text-xs text-amber-200/80 mt-1">
              Paid checkout is disabled while the payment gateway is not configured. Your free trial and existing plan remain active, and administrators can assign plans manually.
            </p>
          </div>
        </div>
      )}

      {/* Status toast */}
      {statusMsg && (
        <div className={`flex items-center gap-3 rounded-2xl border px-5 py-4 text-sm ${
          statusMsg.type === 'success'
            ? 'border-green-500/20 bg-green-500/10 text-green-300'
            : 'border-red-500/20 bg-red-500/10 text-red-300'
        }`}>
          {statusMsg.type === 'success'
            ? <CheckCircle className="w-4 h-4 shrink-0 text-green-400" />
            : <AlertCircle className="w-4 h-4 shrink-0 text-red-400" />
          }
          {statusMsg.text}
        </div>
      )}

      {/*
        ── Plan grid ───────────────────────────────────────────────────
        Desktop (lg): 6-column grid → Row 1: 3 cards (span-2 each)
                                       Row 2: 2 cards (span-2, centered via col-start-2)
        Tablet (sm):  2-column flow  → cards stack naturally 2-per-row
        Mobile:       single column
      */}
      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-6 gap-4">

        {/* Free Trial card */}
        {(() => {
          const isLocked = hasEverPurchased || trialExhausted
          return (
            <article className={`glass-card flex flex-col h-full lg:col-span-2 ${isLocked ? 'opacity-60' : ''}`}>
              {/* Header */}
              <div className="flex items-start justify-between gap-3">
                <div>
                  <p className="text-[10px] uppercase tracking-[0.3em] text-gray-500">Try it free</p>
                  <h3 className="text-2xl font-semibold font-space mt-1.5 text-white">Free Trial</h3>
                </div>
                {isLocked
                  ? <span className="flex items-center gap-1 px-2.5 py-1 rounded-full text-[9px] font-bold uppercase tracking-[0.25em] bg-white/5 border border-white/10 text-gray-500 shrink-0">
                      <Lock className="w-2.5 h-2.5" />Locked
                    </span>
                  : <span className="px-2.5 py-1 rounded-full text-[9px] font-bold uppercase tracking-[0.25em] bg-white/10 border border-white/20 text-white shrink-0">
                      Free
                    </span>
                }
              </div>

              {/* Price */}
              <div className="mt-4">
                <p className="text-3xl font-space text-white">₹0</p>
                <p className="text-xs mt-1.5 text-gray-400 leading-relaxed">
                  {hasEverPurchased
                    ? 'Only for first-time users.'
                    : trialExhausted
                    ? `All ${trialLimit} free videos used.`
                    : '3 watermarked videos · no card needed.'}
                </p>
              </div>

              {/* Pip progress — only when active */}
              {!isLocked && (
                <div className="mt-3 flex items-center gap-1.5">
                  {Array.from({ length: trialLimit }).map((_, i) => (
                    <div
                      key={i}
                      className={`h-1.5 flex-1 rounded-full transition-colors ${
                        i < trialUsed ? 'bg-gray-700' : 'bg-purple-500'
                      }`}
                    />
                  ))}
                </div>
              )}

              {/* Features */}
              <div className="mt-5 pt-5 border-t border-white/8 space-y-2.5 flex-1">
                {['3 videos total', 'All 3 niches', 'Watermark on videos', 'No payment required'].map((f) => (
                  <div key={f} className="flex items-start gap-2.5">
                    <Sparkles className="w-3.5 h-3.5 mt-0.5 shrink-0 text-purple-400" />
                    <span className="text-xs text-gray-400 leading-relaxed">{f}</span>
                  </div>
                ))}
              </div>

              {/* CTA */}
              <button
                onClick={() => !isLocked && navigate('/dashboard/generate')}
                disabled={isLocked}
                className={`mt-5 w-full py-3 rounded-2xl text-sm font-semibold transition-all ${
                  isLocked
                    ? 'bg-white/10 border border-white/20 text-white cursor-not-allowed'
                    : 'bg-white text-black hover:bg-gray-100'
                }`}
              >
                {isLocked ? 'Not Available' : `Start Free Trial (${trialRemaining} left)`}
              </button>
            </article>
          )
        })()}

        {/* Row 1 — paid plans 1 & 2 (Weekly, Monthly) */}
        {billingPlans.slice(0, 2).map((plan) => renderPlanCard(plan, 'lg:col-span-2'))}

        {/* Row 2 — paid plans 3 & 4 (3 Months, Priority) centered in the 6-col grid */}
        {billingPlans[2] && renderPlanCard(billingPlans[2], 'lg:col-span-2 lg:col-start-2')}
        {billingPlans[3] && renderPlanCard(billingPlans[3], 'lg:col-span-2')}
      </div>

      {/* Fine print */}
      <p className="text-center text-[11px] text-gray-600">
        Payments processed by Razorpay · Plans are one-time, non-recurring · No refunds on partial use
        {isUSD ? ' · Prices shown in USD' : ' · Prices shown in INR'}
      </p>
    </div>
  )
}
