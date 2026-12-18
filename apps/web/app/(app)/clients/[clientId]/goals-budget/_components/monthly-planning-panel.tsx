'use client'

import { useState } from 'react'
import { Calculator, CalendarDays, Check, Save, TrendingUp } from 'lucide-react'

export interface MonthlyBaseline {
  period_start: string
  period_end: string
  days_with_data: number
  orders_paid_30d: number
  orders_cancelled_30d: number
  approval_rate_orders: number | null
  revenue_v2_online_30d: number | null
  revenue_v2_total_30d: number | null
  ad_spend_total_30d: number | null
  mer_online_30d: number | null
  avg_ticket_brl: number | null
  avg_shipping_brl: number | null
  sessions_30d: number | null
  conversion_rate: number | null
  cps_brl: number | null
  margin_pct: number | null
  break_even_roas: number | null
}

export interface MonthlyDailyRow {
  date: string
  is_closed: boolean
  planned_revenue_brl: number | null
  realized_revenue_brl: number | null
  planned_spend_brl: number | null
  realized_spend_brl: number | null
  orders_count: number | null
}

export interface MonthlyDailyTracking {
  month_ref: string
  days_in_month: number
  closed_days: number
  mtd_realized_revenue_brl: number
  mtd_planned_revenue_brl: number | null
  mtd_realized_spend_brl: number
  mtd_planned_spend_brl: number | null
  mtd_orders_count: number
  revenue_pacing_pct: number | null
  projected_eom_revenue_brl: number | null
  days: MonthlyDailyRow[]
}

export interface MonthlySimulationResult {
  status: string
  issues: Array<{ code: string; message: string; field?: string | null }>
  investment: number | null
  sessions: number | null
  captured_orders: number | null
  paid_orders: number | null
  selected_revenue: number | null
  mer: number | null
  roas: number | null
  cpa_paid: number | null
  payment_fee_cost_brl: number | null
  shipping_cost_brl: number | null
  net_revenue_after_fees_brl: number | null
  margin_status: 'OK' | 'UNKNOWN'
  margin_note: string | null
  break_even_roas: number | null
  estimated_contribution_brl: number | null
}

export interface MonthlyPlanOverview {
  client_id: string
  month_ref: string
  plan: {
    month_ref: string
    scope_mode: string
    revenue_base: string
    target_revenue_brl: number | null
    planned_spend_brl: number | null
    payment_fee_pct: number
    avg_shipping_brl: number
    margin_pct: number | null
    simulator_inputs?: Record<string, unknown>
    simulator_output?: MonthlySimulationResult | Record<string, never>
  } | null
  baseline: MonthlyBaseline
  daily_tracking: MonthlyDailyTracking
}

const fmtBRL = (v: number | null | undefined) =>
  v == null
    ? '—'
    : new Intl.NumberFormat('pt-BR', { style: 'currency', currency: 'BRL', maximumFractionDigits: 2 }).format(v)

export function MonthlyPlanningPanel({
  clientId,
  initialOverview,
}: {
  clientId: string
  initialOverview: MonthlyPlanOverview | null
}) {
  const [overview, setOverview] = useState<MonthlyPlanOverview | null>(initialOverview)
  const base = overview?.baseline
  const saved = overview?.plan
  const daily = overview?.daily_tracking

  const [monthRef, setMonthRef] = useState(overview?.month_ref ?? new Date().toISOString().slice(0, 7))
  const [direction, setDirection] = useState<'inverse' | 'direct'>(
    (saved?.simulator_inputs?.direction as 'inverse' | 'direct') ?? 'inverse',
  )
  const [scopeMode, setScopeMode] = useState<'blended' | 'media'>(
    (saved?.scope_mode as 'blended' | 'media') ?? 'blended',
  )
  const [revenueBase, setRevenueBase] = useState<'paid' | 'captured' | 'net'>(
    (saved?.revenue_base as 'paid' | 'captured' | 'net') ?? 'paid',
  )
  const [targetRevenue, setTargetRevenue] = useState(
    saved?.target_revenue_brl != null ? String(saved.target_revenue_brl) : String(base?.revenue_v2_online_30d ?? ''),
  )
  const [plannedSpend, setPlannedSpend] = useState(
    saved?.planned_spend_brl != null ? String(saved.planned_spend_brl) : String(base?.ad_spend_total_30d ?? ''),
  )
  const [cps, setCps] = useState(
    saved?.simulator_inputs?.cps != null ? String(saved.simulator_inputs.cps) : String(base?.cps_brl ?? '2.00'),
  )
  const [convRate, setConvRate] = useState(
    saved?.simulator_inputs?.conversion_rate != null
      ? String(saved.simulator_inputs.conversion_rate)
      : String(base?.conversion_rate ?? '0.015'),
  )
  const [avgTicket, setAvgTicket] = useState(
    saved?.simulator_inputs?.average_ticket != null
      ? String(saved.simulator_inputs.average_ticket)
      : String(base?.avg_ticket_brl ?? ''),
  )
  const [paymentFeePct, setPaymentFeePct] = useState(
    saved?.payment_fee_pct != null ? String(saved.payment_fee_pct) : '3.5',
  )
  const [avgShipping, setAvgShipping] = useState(
    saved?.avg_shipping_brl != null ? String(saved.avg_shipping_brl) : String(base?.avg_shipping_brl ?? '0'),
  )
  const [marginPct, setMarginPct] = useState(
    saved?.margin_pct != null
      ? String(saved.margin_pct)
      : base?.margin_pct != null
        ? String(base.margin_pct)
        : '',
  )

  const [simResult, setSimResult] = useState<MonthlySimulationResult | null>(
    saved?.simulator_output && 'status' in saved.simulator_output
      ? (saved.simulator_output as MonthlySimulationResult)
      : null,
  )
  const [busy, setBusy] = useState(false)
  const [savedMsg, setSavedMsg] = useState<string | null>(null)
  const [errMsg, setErrMsg] = useState<string | null>(null)
  const [showAllDays, setShowAllDays] = useState(false)

  if (!overview || !base || !daily) return null

  function buildSimPayload() {
    return {
      scope_mode: scopeMode,
      direction,
      revenue_base: revenueBase,
      target_revenue: direction === 'inverse' ? targetRevenue || null : targetRevenue || null,
      investment: direction === 'direct' ? plannedSpend || null : null,
      cps: cps || null,
      conversion_rate: convRate || null,
      average_ticket: avgTicket || null,
      approval_rate_value: String(base?.approval_rate_orders ?? 1),
      approval_rate_orders: String(base?.approval_rate_orders ?? 1),
      reversal_rate: '0',
      payment_fee_pct: paymentFeePct || '0',
      avg_shipping_brl: avgShipping || '0',
      margin_pct: marginPct.trim() ? marginPct.trim() : null,
    }
  }

  async function handleSimulate() {
    setBusy(true)
    setErrMsg(null)
    setSavedMsg(null)
    try {
      const res = await fetch(`/api/monthly-plan/${encodeURIComponent(clientId)}/simulate`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(buildSimPayload()),
      })
      const data = await res.json()
      if (!res.ok) {
        setErrMsg(data?.detail || data?.error || 'Erro ao simular')
      } else {
        setSimResult(data)
        if (direction === 'inverse' && data.investment != null) {
          setPlannedSpend(String(data.investment))
        } else if (direction === 'direct' && data.selected_revenue != null) {
          setTargetRevenue(String(data.selected_revenue))
        }
      }
    } catch {
      setErrMsg('Falha de conexão ao simular')
    } finally {
      setBusy(false)
    }
  }

  async function handleSave() {
    setBusy(true)
    setErrMsg(null)
    setSavedMsg(null)
    try {
      const res = await fetch(
        `/api/monthly-plan/${encodeURIComponent(clientId)}?month=${encodeURIComponent(monthRef)}`,
        {
          method: 'PUT',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            month_ref: monthRef,
            scope_mode: scopeMode,
            revenue_base: revenueBase,
            target_revenue_brl: targetRevenue ? Number(targetRevenue) : null,
            planned_spend_brl: plannedSpend ? Number(plannedSpend) : null,
            payment_fee_pct: paymentFeePct ? Number(paymentFeePct) : 0,
            avg_shipping_brl: avgShipping ? Number(avgShipping) : 0,
            margin_pct: marginPct.trim() ? Number(marginPct.trim()) : null,
            simulator_inputs: buildSimPayload(),
          }),
        },
      )
      if (!res.ok) {
        const d = await res.json().catch(() => ({}))
        setErrMsg(d?.detail || d?.error || 'Erro ao salvar plano')
        return
      }
      const fresh = await fetch(
        `/api/monthly-plan/${encodeURIComponent(clientId)}?month=${encodeURIComponent(monthRef)}`,
      )
      if (fresh.ok) {
        setOverview(await fresh.json())
      }
      setSavedMsg('Plano mensal salvo')
    } catch {
      setErrMsg('Falha ao salvar plano mensal')
    } finally {
      setBusy(false)
    }
  }

  const visibleDays = showAllDays ? daily.days : daily.days.filter(d => d.is_closed).slice(-10)

  return (
    <section className="mb-8 space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h2 className="text-sm font-semibold text-slate-400 uppercase tracking-wider flex items-center gap-2">
          <CalendarDays size={14} /> Planejamento Mensal ({monthRef})
        </h2>
        <div className="flex items-center gap-2 text-xs text-slate-400">
          <span>Base 30d: {base.period_start} → {base.period_end}</span>
        </div>
      </div>

      {/* Linha de base 30d */}
      <div className="grid grid-cols-2 md:grid-cols-6 gap-3">
        <div className="bg-[#1a1f2e] border border-[#2a2f3e] rounded-xl p-3">
          <div className="text-xs text-slate-500">Receita v2 online (30d)</div>
          <div className="text-base font-semibold text-white">{fmtBRL(base.revenue_v2_online_30d)}</div>
        </div>
        <div className="bg-[#1a1f2e] border border-[#2a2f3e] rounded-xl p-3">
          <div className="text-xs text-slate-500">Investimento (30d)</div>
          <div className="text-base font-semibold text-white">{fmtBRL(base.ad_spend_total_30d)}</div>
        </div>
        <div className="bg-[#1a1f2e] border border-[#2a2f3e] rounded-xl p-3">
          <div className="text-xs text-slate-500">MER online (30d)</div>
          <div className="text-base font-semibold text-white">{base.mer_online_30d != null ? `${base.mer_online_30d}×` : '—'}</div>
        </div>
        <div className="bg-[#1a1f2e] border border-[#2a2f3e] rounded-xl p-3">
          <div className="text-xs text-slate-500">Ticket médio</div>
          <div className="text-base font-semibold text-white">{fmtBRL(base.avg_ticket_brl)}</div>
        </div>
        <div className="bg-[#1a1f2e] border border-[#2a2f3e] rounded-xl p-3">
          <div className="text-xs text-slate-500">Pedidos pagos (30d)</div>
          <div className="text-base font-semibold text-white">{base.orders_paid_30d}</div>
        </div>
        <div className="bg-[#1a1f2e] border border-[#2a2f3e] rounded-xl p-3">
          <div className="text-xs text-slate-500">Margem / Break-even</div>
          <div className="text-base font-semibold text-white">
            {base.margin_pct != null ? `${base.margin_pct}% (${base.break_even_roas ?? '—'}×)` : 'Margem não informada'}
          </div>
        </div>
      </div>

      {/* Simulador + Custos */}
      <div className="bg-[#1a1f2e] border border-[#2a2f3e] rounded-xl p-5 space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-2 text-sm font-semibold text-white">
            <Calculator size={15} /> Simulador de Meta e Taxas
          </div>
          <div className="flex items-center gap-2">
            <input
              type="month"
              value={monthRef}
              onChange={e => setMonthRef(e.target.value)}
              className="bg-[#0f131f] border border-[#2a2f3e] rounded-lg px-2.5 py-1 text-xs text-white"
            />
            <select
              value={direction}
              onChange={e => setDirection(e.target.value as 'inverse' | 'direct')}
              className="bg-[#0f131f] border border-[#2a2f3e] rounded-lg px-2.5 py-1 text-xs text-white"
            >
              <option value="inverse">Modo inverso (meta → verba)</option>
              <option value="direct">Modo direto (verba → receita)</option>
            </select>
            <select
              value={scopeMode}
              onChange={e => setScopeMode(e.target.value as 'blended' | 'media')}
              className="bg-[#0f131f] border border-[#2a2f3e] rounded-lg px-2.5 py-1 text-xs text-white"
            >
              <option value="blended">Blended</option>
              <option value="media">Mídia</option>
            </select>
            <select
              value={revenueBase}
              onChange={e => setRevenueBase(e.target.value as 'paid' | 'captured' | 'net')}
              className="bg-[#0f131f] border border-[#2a2f3e] rounded-lg px-2.5 py-1 text-xs text-white"
            >
              <option value="paid">Base paga</option>
              <option value="captured">Base captada</option>
              <option value="net">Base líquida</option>
            </select>
          </div>
        </div>

        <div className="grid grid-cols-2 md:grid-cols-4 gap-3 text-xs">
          <label className="space-y-1">
            <span className="text-slate-400">Meta de receita (R$)</span>
            <input value={targetRevenue} onChange={e => setTargetRevenue(e.target.value)}
              className="w-full bg-[#0f131f] border border-[#2a2f3e] rounded-lg px-3 py-1.5 text-white" />
          </label>
          <label className="space-y-1">
            <span className="text-slate-400">Verba planejada (R$)</span>
            <input value={plannedSpend} onChange={e => setPlannedSpend(e.target.value)}
              className="w-full bg-[#0f131f] border border-[#2a2f3e] rounded-lg px-3 py-1.5 text-white" />
          </label>
          <label className="space-y-1">
            <span className="text-slate-400">CPS (R$/sessão)</span>
            <input value={cps} onChange={e => setCps(e.target.value)}
              className="w-full bg-[#0f131f] border border-[#2a2f3e] rounded-lg px-3 py-1.5 text-white" />
          </label>
          <label className="space-y-1">
            <span className="text-slate-400">Taxa de conversão (decimal)</span>
            <input value={convRate} onChange={e => setConvRate(e.target.value)}
              className="w-full bg-[#0f131f] border border-[#2a2f3e] rounded-lg px-3 py-1.5 text-white" />
          </label>
          <label className="space-y-1">
            <span className="text-slate-400">Ticket médio (R$)</span>
            <input value={avgTicket} onChange={e => setAvgTicket(e.target.value)}
              className="w-full bg-[#0f131f] border border-[#2a2f3e] rounded-lg px-3 py-1.5 text-white" />
          </label>
          <label className="space-y-1">
            <span className="text-slate-400">Taxa de pagamento (%)</span>
            <input value={paymentFeePct} onChange={e => setPaymentFeePct(e.target.value)}
              className="w-full bg-[#0f131f] border border-[#2a2f3e] rounded-lg px-3 py-1.5 text-white" />
          </label>
          <label className="space-y-1">
            <span className="text-slate-400">Frete médio/pedido (R$)</span>
            <input value={avgShipping} onChange={e => setAvgShipping(e.target.value)}
              className="w-full bg-[#0f131f] border border-[#2a2f3e] rounded-lg px-3 py-1.5 text-white" />
          </label>
          <label className="space-y-1">
            <span className="text-slate-400">Margem (%) — opcional</span>
            <input value={marginPct} placeholder="Margem não informada" onChange={e => setMarginPct(e.target.value)}
              className="w-full bg-[#0f131f] border border-[#2a2f3e] rounded-lg px-3 py-1.5 text-white placeholder:text-slate-600" />
          </label>
        </div>

        <div className="flex flex-wrap items-center gap-3">
          <button
            type="button"
            disabled={busy}
            onClick={handleSimulate}
            className="px-3.5 py-1.5 rounded-lg bg-indigo-600 hover:bg-indigo-500 text-xs font-medium text-white disabled:opacity-50"
          >
            Simular cenário
          </button>
          <button
            type="button"
            disabled={busy}
            onClick={handleSave}
            className="px-3.5 py-1.5 rounded-lg bg-emerald-600 hover:bg-emerald-500 text-xs font-medium text-white flex items-center gap-1.5 disabled:opacity-50"
          >
            <Save size={13} /> Salvar plano de {monthRef}
          </button>
          {savedMsg && <span className="text-xs text-emerald-400 flex items-center gap-1"><Check size={13} /> {savedMsg}</span>}
          {errMsg && <span className="text-xs text-rose-400">{errMsg}</span>}
        </div>

        {simResult && (
          <div className="border-t border-[#2a2f3e] pt-4 grid grid-cols-2 md:grid-cols-6 gap-3 text-xs">
            <div>
              <div className="text-slate-500">Status</div>
              <div className="font-semibold text-white">{simResult.status}</div>
            </div>
            <div>
              <div className="text-slate-500">Verba / Receita</div>
              <div className="font-semibold text-white">{fmtBRL(simResult.investment)} → {fmtBRL(simResult.selected_revenue)}</div>
            </div>
            <div>
              <div className="text-slate-500">MER projetado / CPA</div>
              <div className="font-semibold text-white">{simResult.mer != null ? `${simResult.mer}×` : '—'} · {fmtBRL(simResult.cpa_paid)}</div>
            </div>
            <div>
              <div className="text-slate-500">Taxas + Frete</div>
              <div className="font-semibold text-white">{fmtBRL((simResult.payment_fee_cost_brl ?? 0) + (simResult.shipping_cost_brl ?? 0))}</div>
            </div>
            <div>
              <div className="text-slate-500">Receita líquida pós-taxas</div>
              <div className="font-semibold text-white">{fmtBRL(simResult.net_revenue_after_fees_brl)}</div>
            </div>
            <div>
              <div className="text-slate-500">Break-even / Lucro</div>
              <div className="font-semibold text-white">
                {simResult.margin_status === 'UNKNOWN'
                  ? 'Margem não informada'
                  : `${simResult.break_even_roas ?? '—'}× · ${fmtBRL(simResult.estimated_contribution_brl)}`}
              </div>
            </div>
          </div>
        )}
      </div>

      {/* Acompanhamento diário */}
      <div className="bg-[#1a1f2e] border border-[#2a2f3e] rounded-xl overflow-hidden">
        <div className="px-5 py-3 border-b border-[#2a2f3e] flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-2 text-sm font-semibold text-white">
            <TrendingUp size={15} /> Acompanhamento diário ({daily.closed_days}/{daily.days_in_month} dias fechados)
          </div>
          <div className="flex flex-wrap items-center gap-4 text-xs text-slate-300">
            <span>Realizado MTD: <strong>{fmtBRL(daily.mtd_realized_revenue_brl)}</strong></span>
            <span>Planejado MTD: <strong>{fmtBRL(daily.mtd_planned_revenue_brl)}</strong></span>
            <span>Pace: <strong>{daily.revenue_pacing_pct != null ? `${daily.revenue_pacing_pct}%` : '—'}</strong></span>
            <span>Projeção EOM: <strong>{fmtBRL(daily.projected_eom_revenue_brl)}</strong></span>
            <button
              type="button"
              onClick={() => setShowAllDays(v => !v)}
              className="text-indigo-400 hover:underline"
            >
              {showAllDays ? 'Últimos 10 dias' : 'Ver mês completo'}
            </button>
          </div>
        </div>
        <table className="w-full text-xs">
          <thead>
            <tr className="border-b border-[#2a2f3e] text-slate-500 uppercase">
              <th className="px-4 py-2 text-left">Data</th>
              <th className="px-4 py-2 text-right">Meta dia</th>
              <th className="px-4 py-2 text-right">Receita v2</th>
              <th className="px-4 py-2 text-right">Verba dia</th>
              <th className="px-4 py-2 text-right">Gasto real</th>
              <th className="px-4 py-2 text-right">Pedidos</th>
            </tr>
          </thead>
          <tbody>
            {visibleDays.map(d => (
              <tr key={d.date} className="border-b border-[#2a2f3e]/50 text-slate-300">
                <td className="px-4 py-2 font-mono">{d.date}</td>
                <td className="px-4 py-2 text-right">{fmtBRL(d.planned_revenue_brl)}</td>
                <td className="px-4 py-2 text-right text-white">{fmtBRL(d.realized_revenue_brl)}</td>
                <td className="px-4 py-2 text-right">{fmtBRL(d.planned_spend_brl)}</td>
                <td className="px-4 py-2 text-right">{fmtBRL(d.realized_spend_brl)}</td>
                <td className="px-4 py-2 text-right">{d.orders_count ?? '—'}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  )
}
