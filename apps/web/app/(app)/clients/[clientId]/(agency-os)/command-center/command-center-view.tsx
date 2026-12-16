'use client'

import { useCallback, useEffect, useMemo, useState } from 'react'
import Link from 'next/link'
import {
  Activity,
  AlertTriangle,
  ArrowLeft,
  CheckCircle2,
  Clock,
  Lock,
  RefreshCw,
  ShieldCheck,
  XCircle,
} from 'lucide-react'

interface ScopeSummary {
  available: boolean
  days: number
  orders_count: number | null
  net_merchandise_revenue_v2: number | null
  legacy_revenue_v1: number | null
  ad_spend_total: number | null
  mer_v2: number | null
  mer_v1: number | null
  partially_paid_orders_count: number
  partially_paid_amount: number
}

interface DataHealthSource {
  source_system: string
  source_key?: string | null
  source_state?: string | null
  health_state?: string | null
  completeness_30d?: number | null
  last_data_at?: string | null
  last_error?: string | null
}

interface TrackingStatus {
  status: 'HEALTHY' | 'ATTENTION' | 'DEGRADED' | 'NO_DATA'
  orders_7d: number | null
  orders_created_7d?: number | null
  cancelled_or_refunded_7d?: number
  cancellation_rate_7d?: number | null
  ga4_purchases_7d: number | null
  pagbrasil_purchases_7d?: number
  pixel_purchases_7d: number | null
  pixel_status?: string | null
  pixel_paused_since?: string | null
  capture_rate_7d: number | null
  capture_alert?: boolean
  capture_alert_reason?: string | null
  ga4_dispatch_sent_7d: number
  ga4_dispatch_failed_7d: number
  lgpd_no_consent_7d: number
  webhooks_received_7d: number
  webhooks_rejected_7d: number
  webhooks_rejected_pct: number | null
  open_tracking_alerts: number
}

interface ActionQueueItem {
  action_key: string
  subject_type: string
  subject_id: string
  state: 'PENDING_REVIEW' | 'APPROVED' | 'DISMISSED' | 'DONE'
  rules: string[]
  title: string
  recommendation?: string | null
  owner?: string | null
  severity: string
  impact_brl: number | null
  regulatory_review: boolean
  priority_of_week?: boolean
  priority_rank?: number | null
  impact_band?: 'HIGH' | 'MEDIUM' | 'LOW'
  impact_band_label?: 'Alto' | 'Médio' | 'Baixo'
  revenue_rank_30d?: number | null
  revenue_share_pct_30d?: number | null
  asset_group?: string
  memory_suppressed?: boolean
  memory_prioritized?: boolean
  suppressed_by?: Array<{ id?: string; text?: string; reason?: string }>
  memory_context?: Array<{ id?: string; type?: string; text?: string }>
  created_at?: string | null
}

interface EconomicsSummary {
  avg_margin_pct: number | null
  break_even_roas: number | null
  configured: boolean
}

interface CohortBucket {
  orders_count: number
  customers_count: number | null
  revenue_v2: number
  aov: number | null
  share_of_revenue_pct: number | null
}

interface CohortWindow {
  window_days: number
  start_date: string
  end_date: string
  total_orders: number
  total_revenue_v2: number
  email_hash_coverage_pct: number | null
  new: CohortBucket
  returning: CohortBucket
  unidentified: CohortBucket
}

interface NewVsReturningPayload {
  client_id: string
  history_earliest_date: string | null
  is_history_under_12m?: boolean
  has_pos_orders: boolean
  scopes: {
    online: Record<string, CohortWindow>
    all?: Record<string, CohortWindow>
  }
}

interface GroupedTask {
  group_key: string
  title: string
  description: string
  channel?: string
  account_label?: string
  campaign_type?: string
  steps?: string[]
  why?: string
  how_to_measure?: string
  owner?: string
  priority_tier?: 'WEEK' | 'NEXT'
  execution?: {
    completed_date: string
    measure_14d_date: string
    measure_30d_date: string
    completed_by?: string | null
  } | null
  impact_band: 'HIGH' | 'MEDIUM' | 'LOW'
  impact_band_label: 'Alto' | 'Médio' | 'Baixo'
  items_count: number
  asset_groups?: Array<{ name: string; count: number; items: ActionQueueItem[] }>
  items: ActionQueueItem[]
  ads_write: boolean
}

interface OpportunityResultControl {
  task_variation_pct?: number | null
  control_variation_pct?: number | null
  delta_vs_control_pct?: number | null
  delta_vs_control_brl?: number | null
}

interface OpportunityResult {
  id: string
  group_key: string
  window_days: number
  baseline_start: string
  baseline_end: string
  after_start: string
  after_end: string
  status: 'PENDING' | 'MEASURED' | 'INSUFFICIENT_DATA'
  metric_type: string
  before_metrics: Record<string, any>
  after_metrics: Record<string, any> & { control?: OpportunityResultControl }
  delta_value_brl: number | null
  method: string
  commercial_calendar_overlap: boolean
  commercial_events?: Array<{ window: string; name: string; start: string; end: string }>
  measured_at?: string | null
}

interface CommandCenterPayload {
  client_id: string
  days: number
  command_center_enabled: boolean
  economics?: EconomicsSummary
  revenue_definition_note?: string | null
  mer_scope_note?: string | null
  revenue_and_mer: {
    online: ScopeSummary
    total: ScopeSummary
    has_pos: boolean
  }
  data_health: {
    overall_status: string
    counts: Record<string, number>
    sources: DataHealthSource[]
  }
  tracking_status: TrackingStatus
  grouped_tasks?: GroupedTask[]
  opportunity_results?: OpportunityResult[]
  action_queue: ActionQueueItem[]
  action_queue_summary: {
    total: number
    grouped_tasks_count?: number
    pending_review: number
    approved: number
    done: number
    dismissed: number
    impact_band_criterion?: string
    impact_band_counts?: { HIGH: number; MEDIUM: number; LOW: number }
    total_pending_impact_brl: number
  }
}

function fmtBRL(val: number | null | undefined): string {
  if (val === null || val === undefined) return '—'
  return new Intl.NumberFormat('pt-BR', { style: 'currency', currency: 'BRL' }).format(val)
}

const STATUS_BADGE: Record<string, string> = {
  HEALTHY: 'bg-emerald-500/15 text-emerald-300 border-emerald-500/30',
  ATTENTION: 'bg-amber-500/15 text-amber-300 border-amber-500/30',
  DEGRADED: 'bg-red-500/15 text-red-300 border-red-500/30',
  DELAYED: 'bg-amber-500/15 text-amber-300 border-amber-500/30',
  PARTIAL: 'bg-amber-500/15 text-amber-300 border-amber-500/30',
  FAILED: 'bg-red-500/15 text-red-300 border-red-500/30',
  NO_DATA: 'bg-slate-700/40 text-slate-400 border-slate-600/40',
  UNCONFIGURED: 'bg-slate-800/60 text-slate-500 border-slate-700/40',
  NOT_APPLICABLE: 'bg-slate-800/60 text-slate-500 border-slate-700/40',
}

const SEV_BADGE: Record<string, string> = {
  CRITICAL: 'bg-red-500/20 text-red-300 border-red-500/40',
  HIGH: 'bg-orange-500/15 text-orange-300 border-orange-500/30',
  MEDIUM: 'bg-amber-500/15 text-amber-300 border-amber-500/30',
  LOW: 'bg-slate-700/40 text-slate-300 border-slate-600/40',
}

const STATE_LABEL: Record<string, string> = {
  PENDING_REVIEW: 'Pendente',
  APPROVED: 'Aprovada',
  DONE: 'Concluída',
  DISMISSED: 'Descartada',
}

type QueueFilter = 'all' | 'OP-01' | 'OP-02' | 'OP-05' | 'FEED-GTIN' | 'AI_PRESENCE' | 'pending'

export function CommandCenterView({ clientId }: { clientId: string }) {
  const [data, setData] = useState<CommandCenterPayload | null>(null)
  const [loading, setLoading] = useState(true)
  const [disabledFlag, setDisabledFlag] = useState(false)
  const [errorMsg, setErrorMsg] = useState<string | null>(null)
  const [filter, setFilter] = useState<QueueFilter>('all')
  const [busyKey, setBusyKey] = useState<string | null>(null)
  const [marginInput, setMarginInput] = useState<string>('')
  const [savingMargin, setSavingMargin] = useState(false)
  const [cohortData, setCohortData] = useState<NewVsReturningPayload | null>(null)
  const [cohortScope, setCohortScope] = useState<'online' | 'all'>('online')
  const [queueViewMode, setQueueViewMode] = useState<'grouped' | 'items'>('grouped')
  const [expandedGroups, setExpandedGroups] = useState<Record<string, boolean>>({})
  const [showNextTasks, setShowNextTasks] = useState(false)
  const [completionDates, setCompletionDates] = useState<Record<string, string>>({})
  const [completingGroup, setCompletingGroup] = useState<string | null>(null)

  const loadData = useCallback(async () => {
    setLoading(true)
    setErrorMsg(null)
    setDisabledFlag(false)
    try {
      const res = await fetch(`/api/command-center/${encodeURIComponent(clientId)}?days=30`, {
        cache: 'no-store',
      })
      if (res.status === 403) {
        const body = await res.json().catch(() => ({}))
        const msg = JSON.stringify(body)
        if (msg.includes('command_center_disabled')) {
          setDisabledFlag(true)
          setData(null)
          return
        }
        setErrorMsg('Acesso restrito à equipe da agência.')
        return
      }
      if (!res.ok) {
        setErrorMsg(`Erro ao carregar Command Center (HTTP ${res.status}).`)
        return
      }
      const payload = (await res.json()) as CommandCenterPayload
      setData(payload)
      setMarginInput(
        payload.economics?.avg_margin_pct != null
          ? String(payload.economics.avg_margin_pct)
          : '',
      )
      try {
        const cohortRes = await fetch(
          `/api/command-center/${encodeURIComponent(clientId)}/new-vs-returning`,
        )
        if (cohortRes.ok) {
          setCohortData((await cohortRes.json()) as NewVsReturningPayload)
        }
      } catch {
        // non-blocking auxiliary card
      }
    } catch {
      setErrorMsg('Falha de conexão ao carregar Command Center.')
    } finally {
      setLoading(false)
    }
  }, [clientId])

  useEffect(() => {
    loadData()
  }, [loadData])

  async function handleStateChange(actionKey: string, nextState: ActionQueueItem['state']) {
    setBusyKey(actionKey)
    try {
      const encoded = actionKey.split('/').map(encodeURIComponent).join('/')
      const res = await fetch(
        `/api/command-center/${encodeURIComponent(clientId)}/action-queue/${encoded}`,
        {
          method: 'PATCH',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ state: nextState }),
        },
      )
      if (res.ok) {
        await loadData()
      }
    } finally {
      setBusyKey(null)
    }
  }

  async function handleSaveMargin() {
    setSavingMargin(true)
    try {
      const trimmed = marginInput.trim().replace(',', '.')
      const parsed = trimmed === '' ? null : Number(trimmed)
      if (parsed !== null && (!Number.isFinite(parsed) || parsed <= 0 || parsed > 100)) {
        setErrorMsg('Margem média deve estar entre 0,01% e 100%.')
        return
      }
      const res = await fetch(
        `/api/command-center/${encodeURIComponent(clientId)}/economics`,
        {
          method: 'PUT',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ avg_margin_pct: parsed }),
        },
      )
      if (res.ok) {
        await loadData()
      } else {
        setErrorMsg(`Falha ao salvar margem (HTTP ${res.status}).`)
      }
    } finally {
      setSavingMargin(false)
    }
  }

  async function handleCompleteGroupedTask(gt: GroupedTask) {
    const todayIso = new Date().toISOString().slice(0, 10)
    const cdate = completionDates[gt.group_key] || todayIso
    setCompletingGroup(gt.group_key)
    try {
      const res = await fetch(
        `/api/command-center/${encodeURIComponent(clientId)}/grouped-tasks/${encodeURIComponent(gt.group_key)}/complete`,
        {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            completed_date: cdate,
            item_keys: gt.items.map((it) => it.action_key),
          }),
        },
      )
      if (res.ok) {
        await loadData()
      }
    } finally {
      setCompletingGroup(null)
    }
  }

  const filteredQueue = useMemo(() => {
    if (!data) return []
    return data.action_queue.filter((item) => {
      if (filter === 'pending') {
        return item.state === 'PENDING_REVIEW' || item.state === 'APPROVED'
      }
      if (filter === 'OP-01' || filter === 'OP-02' || filter === 'OP-05' || filter === 'FEED-GTIN' || filter === 'AI_PRESENCE') {
        return item.rules.includes(filter)
      }
      return true
    })
  }, [data, filter])

  return (
    <div className="p-8 max-w-6xl space-y-6">
      <div className="flex items-start justify-between gap-4 flex-wrap">
        <div>
          <Link
            href={`/clients/${clientId}/dashboard`}
            className="inline-flex items-center gap-1.5 text-slate-500 hover:text-white text-xs mb-3 transition-colors"
          >
            <ArrowLeft size={12} /> Voltar à Visão Geral
          </Link>
          <h1 className="text-xl font-bold text-white flex items-center gap-2">
            <ShieldCheck size={18} className="text-indigo-400" />
            Command Center
          </h1>
          <p className="text-xs text-slate-500 mt-0.5">
            Uso interno · Fila priorizada por impacto, Data Health, Receita v2, MER e Rastreamento
          </p>
        </div>
        <button
          type="button"
          onClick={loadData}
          disabled={loading}
          className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg border border-[#2a2f3e] bg-[#1a1f2e] text-xs text-slate-300 hover:text-white transition-colors disabled:opacity-50"
        >
          <RefreshCw size={12} className={loading ? 'animate-spin' : ''} />
          Atualizar
        </button>
      </div>

      {disabledFlag && (
        <div className="rounded-xl border border-slate-700/60 bg-[#1a1f2e] p-8 text-center space-y-2">
          <Lock size={28} className="text-slate-500 mx-auto" />
          <p className="text-sm font-semibold text-white">Command Center desativado para este cliente</p>
          <p className="text-xs text-slate-400">
            A flag interna <code className="text-slate-300">command_center_enabled</code> está desligada em{' '}
            <code className="text-slate-300">core_client_truth</code>.
          </p>
        </div>
      )}

      {errorMsg && (
        <div className="rounded-xl border border-red-500/30 bg-red-500/10 p-4 text-xs text-red-200">
          {errorMsg}
        </div>
      )}

      {data && (
        <>
          {/* Top operational strip */}
          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-3.5">
            {/* Receita v2 + MER Online */}
            <div className="rounded-xl border border-[#2a2f3e] bg-[#1a1f2e] p-4 space-y-1">
              <p className="text-[11px] text-slate-400">Receita v2 Online ({data.days}d)</p>
              <p className="text-xl font-bold text-white">
                {fmtBRL(data.revenue_and_mer.online.net_merchandise_revenue_v2)}
              </p>
              <p className="text-xs text-emerald-400 font-medium">
                MER Online:{' '}
                {data.revenue_and_mer.online.mer_v2 != null
                  ? `${data.revenue_and_mer.online.mer_v2.toFixed(2)}×`
                  : '—'}
              </p>
              <p className="text-[10px] text-slate-500">
                Mídia: {fmtBRL(data.revenue_and_mer.online.ad_spend_total)} ·{' '}
                {data.revenue_and_mer.online.orders_count ?? '—'} pedidos
              </p>
            </div>

            {/* Receita v2 + MER Total */}
            <div className="rounded-xl border border-[#2a2f3e] bg-[#1a1f2e] p-4 space-y-1">
              <p className="text-[11px] text-slate-400">Receita v2 &amp; MER Total ({data.days}d)</p>
              {data.revenue_and_mer.total.available ? (
                <>
                  <p className="text-xl font-bold text-white">
                    {fmtBRL(data.revenue_and_mer.total.net_merchandise_revenue_v2)}
                  </p>
                  <p className="text-xs text-indigo-300 font-medium">
                    MER Total:{' '}
                    {data.revenue_and_mer.total.mer_v2 != null
                      ? `${data.revenue_and_mer.total.mer_v2.toFixed(2)}×`
                      : '—'}
                  </p>
                  <p className="text-[10px] text-slate-500">
                    Online + Loja Física · {data.revenue_and_mer.total.orders_count ?? '—'} pedidos
                  </p>
                </>
              ) : (
                <>
                  <p className="text-xl font-bold text-white">
                    {fmtBRL(data.revenue_and_mer.online.net_merchandise_revenue_v2)}
                  </p>
                  <p className="text-xs text-slate-400">
                    MER Total = Online (sem loja física)
                  </p>
                </>
              )}
            </div>

            {/* Data Health */}
            <div className="rounded-xl border border-[#2a2f3e] bg-[#1a1f2e] p-4 space-y-2">
              <div className="flex items-center justify-between gap-2">
                <p className="text-[11px] text-slate-400">Data Health</p>
                <span
                  className={`text-[10px] font-semibold px-2 py-0.5 rounded-full border ${
                    STATUS_BADGE[data.data_health.overall_status] || STATUS_BADGE.NO_DATA
                  }`}
                >
                  {data.data_health.overall_status}
                </span>
              </div>
              <div className="flex flex-wrap gap-1.5">
                {data.data_health.sources.map((s) => (
                  <span
                    key={s.source_key || s.source_system}
                    className={`text-[10px] px-2 py-0.5 rounded border ${
                      STATUS_BADGE[(s.health_state || 'UNCONFIGURED').toUpperCase()] ||
                      STATUS_BADGE.UNCONFIGURED
                    }`}
                  >
                    {s.source_system}: {s.health_state || 'UNCONFIGURED'}
                  </span>
                ))}
              </div>
            </div>

            {/* Status do Rastreamento */}
            <div className="rounded-xl border border-[#2a2f3e] bg-[#1a1f2e] p-4 space-y-1.5">
              <div className="flex items-center justify-between gap-2">
                <p className="text-[11px] text-slate-400 flex items-center gap-1">
                  <Activity size={11} /> Rastreamento (7d)
                </p>
                <span
                  className={`text-[10px] font-semibold px-2 py-0.5 rounded-full border ${
                    STATUS_BADGE[data.tracking_status.status] || STATUS_BADGE.NO_DATA
                  }`}
                >
                  {data.tracking_status.status}
                </span>
              </div>
              <p
                className={`text-sm font-semibold flex items-center gap-1.5 ${
                  data.tracking_status.capture_alert
                    ? 'text-amber-300'
                    : 'text-white'
                }`}
                title={
                  data.tracking_status.capture_alert_reason ||
                  'ecommercePurchases no GA4 ÷ pedidos online criados no período (inclui cancelados/reembolsados)'
                }
              >
                {data.tracking_status.capture_alert && (
                  <AlertTriangle size={13} className="text-amber-400 shrink-0" />
                )}
                <span>
                  Captura GA4:{' '}
                  {data.tracking_status.capture_rate_7d != null
                    ? `${(data.tracking_status.capture_rate_7d * 100).toFixed(1)}%`
                    : '—'}
                </span>
              </p>
              {data.tracking_status.capture_alert && (
                <p className="text-[10px] text-amber-300/90">
                  Alerta: captura fora da faixa esperada (70%–110%)
                </p>
              )}
              <p className="text-[10px] text-slate-400">
                GA4: {data.tracking_status.ga4_purchases_7d ?? '—'} · Pixel:{' '}
                {data.tracking_status.pixel_status === 'PAUSED' &&
                data.tracking_status.pixel_paused_since
                  ? `pausado desde ${data.tracking_status.pixel_paused_since
                      .slice(5, 10)
                      .split('-')
                      .reverse()
                      .join('/')}`
                  : (data.tracking_status.pixel_purchases_7d ?? '—')}{' '}
                ·{' '}
                <span
                  title="Todos os pedidos online criados em 7d (inclui cancelados/reembolsados)"
                  className="cursor-help"
                >
                  Pedidos: {data.tracking_status.orders_created_7d ?? data.tracking_status.orders_7d ?? '—'}
                </span>
              </p>
              <p className="text-[10px] text-slate-500">
                Webhooks rejeitados:{' '}
                {data.tracking_status.webhooks_rejected_pct != null
                  ? `${data.tracking_status.webhooks_rejected_pct}%`
                  : '—'}{' '}
                ·{' '}
                <span title="Alertas técnicos TR-01 e RV-01" className="cursor-help">
                  Alertas de rastreamento e receita: {data.tracking_status.open_tracking_alerts}
                </span>
              </p>
            </div>
          </div>

          {data.mer_scope_note && (
            <div className="rounded-lg border border-amber-500/25 bg-amber-500/5 px-3.5 py-2 text-xs text-amber-200/90">
              {data.mer_scope_note}
            </div>
          )}

          {/* Economics Mínimo (editável) */}
          <section className="rounded-xl border border-[#2a2f3e] bg-[#1a1f2e] p-4 flex items-center justify-between gap-4 flex-wrap">
            <div>
              <h2
                title="OP-02 / economics: ROAS de equilíbrio = 1 / margem"
                className="text-xs font-semibold text-white cursor-help"
              >
                Margem e ponto de equilíbrio
              </h2>
              <p className="text-[11px] text-slate-400 mt-0.5">
                {data.economics?.configured && data.economics.break_even_roas != null
                  ? `ROAS de equilíbrio: ${data.economics.break_even_roas.toFixed(2)}× (1 / ${data.economics.avg_margin_pct}% margem).`
                  : 'Sem margem cadastrada: usando o corte padrão de 40% do ROAS da conta.'}
              </p>
            </div>
            <div className="flex items-center gap-2">
              <label className="text-[11px] text-slate-400" htmlFor="avg-margin-input">
                Margem média (%)
              </label>
              <input
                id="avg-margin-input"
                type="text"
                inputMode="decimal"
                placeholder="ex: 25"
                value={marginInput}
                onChange={(e) => setMarginInput(e.target.value)}
                className="w-24 rounded-lg border border-[#2a2f3e] bg-[#0f1117] px-2.5 py-1.5 text-xs text-white focus:outline-none focus:border-indigo-500"
              />
              <button
                type="button"
                disabled={savingMargin}
                onClick={handleSaveMargin}
                className="px-3 py-1.5 rounded-lg bg-indigo-600 hover:bg-indigo-500 text-xs font-medium text-white disabled:opacity-50"
              >
                {savingMargin ? 'Salvando...' : 'Salvar'}
              </button>
            </div>
          </section>

          {/* Novos x Recorrentes (30/60/90d) */}
          {cohortData && (
            <section className="rounded-xl border border-[#2a2f3e] bg-[#1a1f2e] p-4 space-y-3">
              <div className="flex items-center justify-between gap-3 flex-wrap">
                <div>
                  <h2
                    title="Calculado com Receita v2 e identificação por email_hash"
                    className="text-xs font-semibold text-white cursor-help"
                  >
                    Clientes novos × recorrentes
                  </h2>
                  <p className="text-[11px] text-slate-400">
                    Histórico desde{' '}
                    {cohortData.history_earliest_date
                      ? cohortData.history_earliest_date.split('-').reverse().join('/')
                      : '—'}
                    {cohortData.is_history_under_12m && cohortData.history_earliest_date && (
                      <span className="ml-1.5 text-amber-300">
                        (&lt; 12 meses — clientes antigos podem aparecer como novos)
                      </span>
                    )}
                  </p>
                </div>
                {cohortData.has_pos_orders && (
                  <div className="flex items-center gap-1 text-[11px]">
                    {(['online', 'all'] as const).map((sc) => (
                      <button
                        key={sc}
                        type="button"
                        onClick={() => setCohortScope(sc)}
                        className={`px-2.5 py-1 rounded-md border transition-colors ${
                          cohortScope === sc
                            ? 'bg-indigo-600/20 border-indigo-500/40 text-indigo-300'
                            : 'bg-[#0f1117] border-[#2a2f3e] text-slate-400 hover:text-white'
                        }`}
                      >
                        {sc === 'online' ? 'Online' : 'Total (Online + POS)'}
                      </button>
                    ))}
                  </div>
                )}
              </div>
              <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
                {(['30d', '60d', '90d'] as const).map((wk) => {
                  const w =
                    cohortData.scopes[cohortScope]?.[wk] ??
                    cohortData.scopes.online?.[wk]
                  if (!w) return null
                  return (
                    <div
                      key={wk}
                      className="rounded-lg border border-[#2a2f3e] bg-[#0f1117] p-3 space-y-2"
                    >
                      <div className="flex items-center justify-between">
                        <span className="text-xs font-semibold text-white">{wk}</span>
                        <span className="text-[10px] text-slate-500">
                          {w.total_orders} pedidos · {fmtBRL(w.total_revenue_v2)}
                        </span>
                      </div>
                      <div className="space-y-1 text-[11px]">
                        <div className="flex justify-between text-emerald-300">
                          <span>Novos ({w.new.orders_count})</span>
                          <span>
                            {fmtBRL(w.new.revenue_v2)} (
                            {w.new.share_of_revenue_pct != null
                              ? `${w.new.share_of_revenue_pct}%`
                              : '—'}
                            )
                          </span>
                        </div>
                        <div className="flex justify-between text-indigo-300">
                          <span>Recorrentes ({w.returning.orders_count})</span>
                          <span>
                            {fmtBRL(w.returning.revenue_v2)} (
                            {w.returning.share_of_revenue_pct != null
                              ? `${w.returning.share_of_revenue_pct}%`
                              : '—'}
                            )
                          </span>
                        </div>
                        {w.unidentified.orders_count > 0 && (
                          <div className="flex justify-between text-slate-400">
                            <span title="Pedidos sem email_hash identificado" className="cursor-help">
                              Sem e-mail identificado ({w.unidentified.orders_count})
                            </span>
                            <span>{fmtBRL(w.unidentified.revenue_v2)}</span>
                          </div>
                        )}
                      </div>
                    </div>
                  )
                })}
              </div>
            </section>
          )}

          {/* Action Queue */}
          <section className="rounded-xl border border-[#2a2f3e] bg-[#1a1f2e] p-5 space-y-4">
            <div className="flex items-center justify-between gap-3 flex-wrap">
              <div>
                <h2 className="text-sm font-semibold text-white">
                  Fila de Ações ({data.grouped_tasks?.length ?? 0} tarefas agrupadas · {data.action_queue_summary.total} itens)
                </h2>
                <p
                  className="text-xs text-slate-400 mt-0.5 cursor-help"
                  title={
                    data.action_queue_summary.impact_band_criterion ||
                    'Alto: top 20 de receita v2 30d ou ≥ 5% da receita; Médio: top 21–100 ou 1–5%; Baixo: demais.'
                  }
                >
                  Faixas de impacto (passe o mouse para ver o critério):{' '}
                  <strong className="text-emerald-300">
                    Alto {data.action_queue_summary.impact_band_counts?.HIGH ?? 0}
                  </strong>{' '}
                  ·{' '}
                  <strong className="text-amber-300">
                    Médio {data.action_queue_summary.impact_band_counts?.MEDIUM ?? 0}
                  </strong>{' '}
                  ·{' '}
                  <strong className="text-slate-300">
                    Baixo {data.action_queue_summary.impact_band_counts?.LOW ?? 0}
                  </strong>{' '}
                  · {data.action_queue_summary.pending_review} pendentes · {data.action_queue_summary.done} concluídas
                </p>
              </div>
              <div className="flex items-center gap-2 flex-wrap">
                <div className="flex rounded-lg border border-[#2a2f3e] bg-[#0f1117] p-0.5 text-[11px]">
                  <button
                    type="button"
                    onClick={() => setQueueViewMode('grouped')}
                    className={`px-2.5 py-1 rounded-md transition-colors ${
                      queueViewMode === 'grouped'
                        ? 'bg-indigo-600 text-white font-medium'
                        : 'text-slate-400 hover:text-white'
                    }`}
                  >
                    Tarefas agrupadas
                  </button>
                  <button
                    type="button"
                    onClick={() => setQueueViewMode('items')}
                    className={`px-2.5 py-1 rounded-md transition-colors ${
                      queueViewMode === 'items'
                        ? 'bg-indigo-600 text-white font-medium'
                        : 'text-slate-400 hover:text-white'
                    }`}
                  >
                    Por produto ({data.action_queue_summary.total})
                  </button>
                </div>
                {queueViewMode === 'items' && (
                  <div className="flex flex-wrap gap-1.5 text-xs">
                {(
                  [
                    ['all', 'Todas'],
                    ['pending', 'Em aberto'],
                    ['OP-01', 'OP-01'],
                    ['OP-02', 'OP-02'],
                    ['OP-05', 'OP-05'],
                    ['FEED-GTIN', 'FEED-GTIN'],
                    ['AI_PRESENCE', 'AI Presence'],
                  ] as Array<[QueueFilter, string]>
                ).map(([key, label]) => (
                  <button
                    key={key}
                    type="button"
                    onClick={() => setFilter(key)}
                    className={`px-2.5 py-1 rounded-lg border transition-colors ${
                      filter === key
                        ? 'border-indigo-400/60 bg-indigo-500/20 text-indigo-100 font-medium'
                        : 'border-[#2a2f3e] bg-[#0f1117] text-slate-400 hover:text-white'
                    }`}
                  >
                    {label}
                  </button>
                ))}
              </div>
                )}
              </div>
            </div>

            {queueViewMode === 'grouped' ? (
              <div className="space-y-4">
                {(data.grouped_tasks || []).length === 0 ? (
                  <p className="text-xs text-slate-500 py-6 text-center">
                    Nenhuma tarefa agrupada disponível.
                  </p>
                ) : (
                  (() => {
                    const allTasks = data.grouped_tasks || []
                    const weekTasks = allTasks.filter((t, idx) =>
                      t.priority_tier ? t.priority_tier === 'WEEK' : idx < 3,
                    )
                    const nextTasks = allTasks.filter((t, idx) =>
                      t.priority_tier ? t.priority_tier !== 'WEEK' : idx >= 3,
                    )
                    const renderCard = (gt: GroupedTask) => {
                      const isOpen = !!expandedGroups[gt.group_key]
                      const todayIso = new Date().toISOString().slice(0, 10)
                      const dateVal = completionDates[gt.group_key] || gt.execution?.completed_date || todayIso
                      const bandClass =
                        gt.impact_band === 'HIGH'
                          ? 'bg-emerald-500/15 text-emerald-300 border-emerald-500/40'
                          : gt.impact_band === 'MEDIUM'
                            ? 'bg-amber-500/15 text-amber-300 border-amber-500/40'
                            : 'bg-slate-700/40 text-slate-300 border-slate-600/40'
                      return (
                        <div
                          key={gt.group_key}
                          className="rounded-lg border border-[#2a2f3e] bg-[#0f1117] p-4 space-y-3"
                        >
                          <div className="flex items-start justify-between gap-4 flex-wrap">
                            <div className="space-y-1.5 flex-1 min-w-[260px]">
                              <div className="flex items-center gap-2 flex-wrap">
                                <span
                                  title={
                                    data.action_queue_summary.impact_band_criterion ||
                                    'Alto: top 20 receita v2 30d ou ≥5%; Médio: top 21–100 ou 1–5%; Baixo: demais.'
                                  }
                                  className={`text-[10px] font-semibold px-2 py-0.5 rounded border cursor-help ${bandClass}`}
                                >
                                  Impacto {gt.impact_band_label}
                                </span>
                                {gt.items_count > 0 && (
                                  <span className="text-[10px] px-2 py-0.5 rounded bg-indigo-500/15 text-indigo-300 border border-indigo-500/30">
                                    {gt.items_count} {gt.items_count === 1 ? 'produto' : 'produtos'}
                                  </span>
                                )}
                                {gt.owner && (
                                  <span className="text-[10px] px-2 py-0.5 rounded bg-slate-800 text-slate-300 border border-slate-700">
                                    Responsável: {gt.owner}
                                  </span>
                                )}
                                {gt.execution && (
                                  <span className="text-[10px] px-2 py-0.5 rounded bg-emerald-500/15 text-emerald-300 border border-emerald-500/30">
                                    Feita em {gt.execution.completed_date.split('-').reverse().join('/')} · Medir em{' '}
                                    {gt.execution.measure_14d_date.split('-').reverse().join('/')} (14d) e{' '}
                                    {gt.execution.measure_30d_date.split('-').reverse().join('/')} (30d)
                                  </span>
                                )}
                              </div>
                              <p className="text-sm font-semibold text-white">{gt.title}</p>
                              {(gt.channel || gt.account_label || gt.campaign_type) && (
                                <p className="text-[11px] text-indigo-200/90">
                                  <strong>Canal:</strong> {gt.channel || '—'} ·{' '}
                                  <strong>Conta:</strong> {gt.account_label || '—'} ·{' '}
                                  <strong>Tipo:</strong> {gt.campaign_type || '—'}
                                </p>
                              )}
                              {gt.why && (
                                <p className="text-[11px] text-slate-300">
                                  <strong>Por que:</strong> {gt.why}
                                </p>
                              )}
                              {gt.steps && gt.steps.length > 0 && (
                                <ul className="text-[11px] text-slate-400 list-disc pl-4 space-y-0.5">
                                  {gt.steps.map((st, idx) => (
                                    <li key={idx}>{st}</li>
                                  ))}
                                </ul>
                              )}
                              {gt.how_to_measure && (
                                <p className="text-[11px] text-slate-400">
                                  <strong>Como medir:</strong> {gt.how_to_measure}
                                </p>
                              )}
                            </div>

                            <div className="flex flex-col items-end gap-2 shrink-0">
                              <button
                                type="button"
                                onClick={() =>
                                  setExpandedGroups((prev) => ({
                                    ...prev,
                                    [gt.group_key]: !prev[gt.group_key],
                                  }))
                                }
                                className="px-3 py-1.5 rounded-lg border border-[#2a2f3e] bg-[#1a1f2e] text-[11px] text-slate-300 hover:text-white"
                              >
                                {isOpen ? 'Ocultar produtos' : `Ver produtos (${gt.items_count})`}
                              </button>
                              <div className="flex items-center gap-1.5">
                                <input
                                  type="date"
                                  value={dateVal}
                                  onChange={(e) =>
                                    setCompletionDates((prev) => ({
                                      ...prev,
                                      [gt.group_key]: e.target.value,
                                    }))
                                  }
                                  className="rounded border border-[#2a2f3e] bg-[#1a1f2e] px-2 py-1 text-[11px] text-slate-200"
                                />
                                <button
                                  type="button"
                                  disabled={completingGroup === gt.group_key}
                                  onClick={() => handleCompleteGroupedTask(gt)}
                                  className="px-2.5 py-1 rounded bg-emerald-600/80 hover:bg-emerald-600 text-[11px] font-medium text-white disabled:opacity-50"
                                >
                                  {completingGroup === gt.group_key ? 'Salvando...' : 'Marcar como feita'}
                                </button>
                              </div>
                            </div>
                          </div>

                          {isOpen && (
                            <div className="border-t border-[#2a2f3e] pt-3 space-y-2">
                              {gt.asset_groups && gt.asset_groups.length > 0 ? (
                                gt.asset_groups.map((ag) => (
                                  <div key={ag.name} className="space-y-1.5">
                                    <p className="text-[11px] font-semibold text-indigo-300">
                                      Grupo de recursos: {ag.name} ({ag.count})
                                    </p>
                                    <div className="grid grid-cols-1 sm:grid-cols-2 gap-1.5">
                                      {ag.items.map((it) => (
                                        <div
                                          key={it.action_key}
                                          className="rounded border border-[#2a2f3e] bg-[#1a1f2e] px-2.5 py-1.5 flex items-center justify-between gap-2 text-[11px]"
                                        >
                                          <span className="text-slate-200 truncate">{it.title}</span>
                                          <span className="text-[10px] text-slate-400 shrink-0">
                                            {it.impact_band_label || '—'} · #{it.subject_id}
                                          </span>
                                        </div>
                                      ))}
                                    </div>
                                  </div>
                                ))
                              ) : (
                                <div className="grid grid-cols-1 sm:grid-cols-2 gap-1.5">
                                  {gt.items.map((it) => (
                                    <div
                                      key={it.action_key}
                                      className="rounded border border-[#2a2f3e] bg-[#1a1f2e] px-2.5 py-1.5 flex items-center justify-between gap-2 text-[11px]"
                                    >
                                      <span className="text-slate-200 truncate">{it.title}</span>
                                      <span className="text-[10px] text-slate-400 shrink-0">
                                        {it.impact_band_label || '—'} · #{it.subject_id}
                                      </span>
                                    </div>
                                  ))}
                                </div>
                              )}
                            </div>
                          )}
                        </div>
                      )
                    }
                    return (
                      <>
                        <div className="space-y-3">
                          <p className="text-[11px] font-semibold uppercase tracking-wider text-amber-300">
                            Tarefas da semana ({weekTasks.length})
                          </p>
                          {weekTasks.map(renderCard)}
                        </div>
                        {nextTasks.length > 0 && (
                          <div className="pt-2 space-y-3">
                            <button
                              type="button"
                              onClick={() => setShowNextTasks((v) => !v)}
                              className="w-full flex items-center justify-between rounded-lg border border-[#2a2f3e] bg-[#0f1117] px-4 py-2.5 text-xs font-medium text-slate-300 hover:text-white"
                            >
                              <span>Próximas ({nextTasks.length})</span>
                              <span className="text-[11px] text-slate-500">
                                {showNextTasks ? 'Recolher' : 'Expandir'}
                              </span>
                            </button>
                            {showNextTasks && <div className="space-y-3">{nextTasks.map(renderCard)}</div>}
                          </div>
                        )}
                      </>
                    )
                  })()
                )}
              </div>
            ) : filteredQueue.length === 0 ? (
              <p className="text-xs text-slate-500 py-6 text-center">
                Nenhum item na fila para o filtro selecionado.
              </p>
            ) : (
              <div className="space-y-2.5">
                {filteredQueue.map((item) => {
                  const isBusy = busyKey === item.action_key
                  return (
                    <div
                      key={item.action_key}
                      className="rounded-lg border border-[#2a2f3e] bg-[#0f1117] p-3.5 flex items-start justify-between gap-4 flex-wrap"
                    >
                      <div className="space-y-1 flex-1 min-w-[260px]">
                        <div className="flex items-center gap-1.5 flex-wrap">
                          {item.rules.map((r) => (
                            <span
                              key={r}
                              className="text-[10px] font-semibold px-1.5 py-0.5 rounded bg-indigo-500/15 text-indigo-300 border border-indigo-500/30"
                            >
                              {r}
                            </span>
                          ))}
                          <span
                            className={`text-[10px] font-semibold px-1.5 py-0.5 rounded border ${
                              SEV_BADGE[item.severity] || SEV_BADGE.MEDIUM
                            }`}
                          >
                            {item.severity}
                          </span>
                          <span className="text-[10px] px-1.5 py-0.5 rounded bg-slate-800 text-slate-300">
                            {STATE_LABEL[item.state] || item.state}
                          </span>
                          {item.priority_of_week && (
                            <span className="text-[10px] font-semibold px-1.5 py-0.5 rounded bg-amber-500/20 text-amber-200 border border-amber-400/40">
                              Prioridade da semana #{item.priority_rank}
                            </span>
                          )}
                          {item.regulatory_review && (
                            <span className="text-[10px] px-1.5 py-0.5 rounded bg-amber-500/15 text-amber-300 border border-amber-500/30">
                              Revisão regulatória
                            </span>
                          )}
                          {item.memory_suppressed && (
                            <span
                              title={item.suppressed_by?.[0]?.reason || item.suppressed_by?.[0]?.text || ''}
                              className="text-[10px] px-1.5 py-0.5 rounded bg-slate-700/60 text-slate-300 border border-slate-600"
                            >
                              Suprimido pela memória
                            </span>
                          )}
                          {item.memory_prioritized && !item.memory_suppressed && (
                            <span
                              title={item.memory_context?.[0]?.text || ''}
                              className="text-[10px] px-1.5 py-0.5 rounded bg-emerald-500/15 text-emerald-300 border border-emerald-500/30"
                            >
                              Priorizado pela memória
                            </span>
                          )}
                        </div>
                        <p className="text-xs font-medium text-white">{item.title}</p>
                        {item.recommendation && (
                          <p className="text-[11px] text-slate-400">{item.recommendation}</p>
                        )}
                      </div>

                      <div className="flex items-center gap-3 shrink-0">
                        <div
                          className="text-right cursor-help"
                          title={
                            data.action_queue_summary.impact_band_criterion ||
                            'Alto: top 20 receita v2 30d ou ≥5%; Médio: top 21–100 ou 1–5%; Baixo: demais.'
                          }
                        >
                          <p className="text-[10px] text-slate-500 uppercase">Impacto</p>
                          <p
                            className={`text-sm font-bold ${
                              item.impact_band === 'HIGH'
                                ? 'text-emerald-400'
                                : item.impact_band === 'MEDIUM'
                                  ? 'text-amber-300'
                                  : 'text-slate-300'
                            }`}
                          >
                            {item.impact_band_label || 'Baixo'}
                          </p>
                        </div>

                        <div className="flex items-center gap-1">
                          {item.state === 'PENDING_REVIEW' && (
                            <button
                              type="button"
                              disabled={isBusy}
                              onClick={() => handleStateChange(item.action_key, 'APPROVED')}
                              title="Aprovar"
                              className="p-1.5 rounded border border-indigo-500/30 bg-indigo-500/10 text-indigo-300 hover:bg-indigo-500/20 disabled:opacity-50"
                            >
                              <Clock size={12} />
                            </button>
                          )}
                          {item.state !== 'DONE' && (
                            <button
                              type="button"
                              disabled={isBusy}
                              onClick={() => handleStateChange(item.action_key, 'DONE')}
                              title="Marcar concluída"
                              className="p-1.5 rounded border border-emerald-500/30 bg-emerald-500/10 text-emerald-300 hover:bg-emerald-500/20 disabled:opacity-50"
                            >
                              <CheckCircle2 size={12} />
                            </button>
                          )}
                          {item.state !== 'DISMISSED' && (
                            <button
                              type="button"
                              disabled={isBusy}
                              onClick={() => handleStateChange(item.action_key, 'DISMISSED')}
                              title="Descartar"
                              className="p-1.5 rounded border border-slate-700 bg-slate-800/70 text-slate-400 hover:text-red-300 disabled:opacity-50"
                            >
                              <XCircle size={12} />
                            </button>
                          )}
                        </div>
                      </div>
                    </div>
                  )
                })}
              </div>
            )}
          </section>

          {data.opportunity_results && data.opportunity_results.length > 0 && (
            <section className="rounded-xl border border-[#2a2f3e] bg-[#1a1f2e] p-5 space-y-3">
              <div className="flex items-center justify-between gap-2 flex-wrap">
                <div>
                  <h2 className="text-sm font-semibold text-white">
                    Resultados Medidos (14d / 30d — Antes × Depois)
                  </h2>
                  <p className="text-xs text-slate-400">
                    Comparação automática contra a janela anterior de mesmo tamanho após marcar a tarefa como feita.
                  </p>
                </div>
              </div>
              <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
                {data.opportunity_results.map((res) => (
                  <div
                    key={res.id || `${res.group_key}-${res.window_days}-${res.after_start}`}
                    className="rounded-lg border border-[#2a2f3e] bg-[#0f1117] p-3.5 space-y-2"
                  >
                    <div className="flex items-center justify-between gap-2 flex-wrap">
                      <span className="text-xs font-semibold text-white">
                        {res.group_key} · {res.window_days}d
                      </span>
                      <div className="flex items-center gap-1.5">
                        {res.commercial_calendar_overlap && (
                          <span
                            title={
                              (res.commercial_events || [])
                                .map((e) => `${e.name} (${e.window})`)
                                .join(', ') || 'Sobreposição com data comercial'
                            }
                            className="text-[10px] px-2 py-0.5 rounded bg-amber-500/15 text-amber-300 border border-amber-500/30 cursor-help"
                          >
                            Calendário comercial
                          </span>
                        )}
                        <span
                          className={`text-[10px] px-2 py-0.5 rounded border ${
                            res.status === 'MEASURED'
                              ? 'bg-emerald-500/15 text-emerald-300 border-emerald-500/30'
                              : 'bg-slate-800 text-slate-300 border-slate-700'
                          }`}
                        >
                          {res.status === 'MEASURED' ? 'Medido' : 'Aguardando janela'}
                        </span>
                      </div>
                    </div>
                    <p className="text-[11px] text-slate-400">
                      Antes: {res.baseline_start.split('-').reverse().join('/')}–
                      {res.baseline_end.split('-').reverse().join('/')} · Depois:{' '}
                      {res.after_start.split('-').reverse().join('/')}–
                      {res.after_end.split('-').reverse().join('/')}
                    </p>
                    <div className="grid grid-cols-2 gap-2 text-[11px]">
                      <div className="rounded bg-[#1a1f2e] p-2">
                        <p className="text-slate-400 font-medium">Antes</p>
                        {res.before_metrics?.revenue_v2 != null && (
                          <p className="text-slate-200">
                            Receita: {fmtBRL(Number(res.before_metrics.revenue_v2))} ·{' '}
                            {res.before_metrics.units ?? 0} un
                          </p>
                        )}
                        {res.before_metrics?.spend != null && (
                          <p className="text-slate-400">
                            Gasto: {fmtBRL(Number(res.before_metrics.spend))} · ROAS:{' '}
                            {res.before_metrics.roas != null ? `${res.before_metrics.roas}×` : '—'}
                          </p>
                        )}
                        {res.before_metrics?.approved_offers != null && (
                          <p className="text-slate-400">
                            Ofertas aprovadas: {res.before_metrics.approved_offers}
                          </p>
                        )}
                        {res.before_metrics?.pagbrasil_purchases != null && (
                          <p className="text-slate-400">
                            PagBrasil: {res.before_metrics.pagbrasil_purchases} compras
                          </p>
                        )}
                      </div>
                      <div className="rounded bg-[#1a1f2e] p-2">
                        <p className="text-slate-400 font-medium">Depois</p>
                        {res.status !== 'MEASURED' ? (
                          <p className="text-slate-500">Disponível após {res.after_end.split('-').reverse().join('/')}</p>
                        ) : (
                          <>
                            {res.after_metrics?.revenue_v2 != null && (
                              <p className="text-slate-200">
                                Receita: {fmtBRL(Number(res.after_metrics.revenue_v2))} ·{' '}
                                {res.after_metrics.units ?? 0} un
                              </p>
                            )}
                            {res.after_metrics?.spend != null && (
                              <p className="text-slate-400">
                                Gasto: {fmtBRL(Number(res.after_metrics.spend))} · ROAS:{' '}
                                {res.after_metrics.roas != null ? `${res.after_metrics.roas}×` : '—'}
                              </p>
                            )}
                            {res.after_metrics?.approved_offers != null && (
                              <p className="text-slate-400">
                                Ofertas aprovadas: {res.after_metrics.approved_offers}
                              </p>
                            )}
                            {res.after_metrics?.pagbrasil_purchases != null && (
                              <p className="text-slate-400">
                                PagBrasil: {res.after_metrics.pagbrasil_purchases} compras
                              </p>
                            )}
                          </>
                        )}
                      </div>
                    </div>
                    {res.delta_value_brl != null && (
                      <div className="space-y-0.5 text-xs">
                        <p className="font-semibold text-emerald-300">
                          Variação observada: {res.delta_value_brl >= 0 ? '+' : ''}
                          {fmtBRL(res.delta_value_brl)}
                          {res.after_metrics?.control?.task_variation_pct != null &&
                            ` (${res.after_metrics.control.task_variation_pct >= 0 ? '+' : ''}${res.after_metrics.control.task_variation_pct}%)`}
                        </p>
                        {res.after_metrics?.control?.control_variation_pct != null && (
                          <p className="text-[11px] text-slate-300">
                            Restante da conta (controle):{' '}
                            {res.after_metrics.control.control_variation_pct >= 0 ? '+' : ''}
                            {res.after_metrics.control.control_variation_pct}% · Variação acima do
                            restante da conta:{' '}
                            <strong>
                              {res.after_metrics.control.delta_vs_control_pct != null
                                ? `${res.after_metrics.control.delta_vs_control_pct >= 0 ? '+' : ''}${res.after_metrics.control.delta_vs_control_pct} p.p.`
                                : '—'}
                              {res.after_metrics.control.delta_vs_control_brl != null
                                ? ` (${res.after_metrics.control.delta_vs_control_brl >= 0 ? '+' : ''}${fmtBRL(res.after_metrics.control.delta_vs_control_brl)})`
                                : ''}
                            </strong>
                          </p>
                        )}
                      </div>
                    )}
                  </div>
                ))}
              </div>
            </section>
          )}
        </>
      )}
    </div>
  )
}
