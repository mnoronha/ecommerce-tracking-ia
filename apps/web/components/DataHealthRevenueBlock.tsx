'use client'

import React, { useEffect, useState } from 'react'
import { CheckCircle2, Clock, AlertTriangle, XCircle, MinusCircle, ShieldCheck, Info } from 'lucide-react'

interface DataHealthSource {
  source_system: string
  source_key?: string | null
  source_state?: string | null
  health_state?: string | null
  sla_hours?: number | null
  completeness_30d?: number | null
  missing_days_30d?: number | null
  last_data_at?: string | null
  last_attempt_at?: string | null
  last_error?: string | null
}

interface DataHealthPayload {
  client_id: string
  channel_scope: 'online' | 'pos' | 'all'
  days: number
  revenue_metric_version: string
  portal_revenue_v2_data_health_enabled: boolean
  revenue_definition_note?: string | null
  mer_scope_note?: string | null
  summary: {
    net_merchandise_revenue_v2: number
    legacy_revenue_v1: number
    ad_spend_total: number
    mer_v2: number | null
    mer_v1: number | null
    partially_paid_label?: string
    partially_paid_orders_count: number
    partially_paid_amount: number
  }
  sources: DataHealthSource[]
  daily_reconciliation: Array<{ date: string }>
}

const SOURCE_LABELS: Record<string, string> = {
  shopify: 'Shopify',
  vnda: 'VNDA',
  google_ads: 'Google Ads',
  meta_ads: 'Meta Ads',
  ga4: 'Google Analytics 4',
  google_merchant: 'Google Merchant',
  merchant_center: 'Google Merchant',
  search_console: 'Search Console',
  pixel: 'Pixel Noro',
  dataforseo: 'DataForSEO',
}

const HEALTH_META: Record<
  string,
  { label: string; badgeClass: string; Icon: React.ElementType }
> = {
  HEALTHY: {
    label: 'Saudável',
    badgeClass: 'bg-emerald-500/15 text-emerald-300 border-emerald-500/30',
    Icon: CheckCircle2,
  },
  DELAYED: {
    label: 'Atrasada',
    badgeClass: 'bg-amber-500/15 text-amber-300 border-amber-500/30',
    Icon: Clock,
  },
  PARTIAL: {
    label: 'Parcial',
    badgeClass: 'bg-amber-500/15 text-amber-300 border-amber-500/30',
    Icon: AlertTriangle,
  },
  FAILED: {
    label: 'Falha',
    badgeClass: 'bg-red-500/15 text-red-300 border-red-500/30',
    Icon: XCircle,
  },
  UNCONFIGURED: {
    label: 'Não configurada',
    badgeClass: 'bg-slate-700/40 text-slate-400 border-slate-600/40',
    Icon: MinusCircle,
  },
  NOT_APPLICABLE: {
    label: 'N/A',
    badgeClass: 'bg-slate-800/60 text-slate-500 border-slate-700/40',
    Icon: MinusCircle,
  },
}

function fmtBRL(n: number): string {
  return new Intl.NumberFormat('pt-BR', { style: 'currency', currency: 'BRL' }).format(n)
}

function fmtRelativeShort(iso?: string | null): string {
  if (!iso) return '—'
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return '—'
  const diffMin = Math.max(0, Math.floor((Date.now() - d.getTime()) / 60000))
  if (diffMin < 60) return `${diffMin}min atrás`
  const h = Math.floor(diffMin / 60)
  if (h < 24) return `${h}h atrás`
  return `${Math.floor(h / 24)}d atrás`
}

export default function DataHealthRevenueBlock({ clientId }: { clientId: string }) {
  const [scope, setScope] = useState<'online' | 'all'>('online')
  const [hasPos, setHasPos] = useState(false)
  const [data, setData] = useState<DataHealthPayload | null>(null)
  const [loading, setLoading] = useState(true)
  const [hidden, setHidden] = useState(false)

  useEffect(() => {
    setScope('online')
    setHasPos(false)
    setData(null)
    setHidden(false)
  }, [clientId])

  useEffect(() => {
    if (!clientId) return
    let active = true
    setLoading(true)

    fetch(`/api/v1/clients/${encodeURIComponent(clientId)}/data-health?days=30&channel_scope=${scope}`)
      .then(async (res) => {
        if (!res.ok) {
          // 403 = portal_revenue_v2_data_health_enabled is OFF for this portal client -> stay hidden cleanly
          if (active) {
            setHidden(true)
            setData(null)
          }
          return
        }
        const payload = (await res.json()) as DataHealthPayload
        if (!active) return
        setHidden(false)
        setData(payload)
        if (scope === 'online' && payload.mer_scope_note) {
          setHasPos(true)
        }
      })
      .catch(() => {
        if (active) setHidden(true)
      })
      .finally(() => {
        if (active) setLoading(false)
      })

    return () => {
      active = false
    }
  }, [clientId, scope])

  if (hidden || (!loading && !data)) return null
  if (!data) return null

  const hasRecon = Array.isArray(data.daily_reconciliation) && data.daily_reconciliation.length > 0
  const sources = Array.isArray(data.sources) ? data.sources : []
  if (!hasRecon && sources.length === 0) return null

  const { summary } = data
  const partialCount = summary.partially_paid_orders_count || 0
  const partialAmount = summary.partially_paid_amount || 0
  const partialLabel = summary.partially_paid_label || 'pendente de pagamento'

  return (
    <section
      data-testid="data-health-revenue-v2-block"
      className="rounded-xl border border-emerald-500/20 bg-[#1a1f2e] p-5 space-y-4"
    >
      {/* Header */}
      <div className="flex items-start justify-between gap-3 flex-wrap">
        <div className="flex items-center gap-2 flex-wrap">
          <ShieldCheck size={15} className="text-emerald-400 shrink-0" />
          <h2 className="text-sm font-semibold text-white">
            Receita Real (v2) &amp; Saúde das Fontes
          </h2>
          <span className="text-[10px] font-medium px-2 py-0.5 rounded-full bg-emerald-500/15 text-emerald-300 border border-emerald-500/25">
            Últimos {data.days} dias
          </span>
        </div>

        {hasPos && (
          <div className="inline-flex rounded-lg bg-[#0f1117] border border-[#2a2f3e] p-0.5 text-[11px]">
            <button
              type="button"
              onClick={() => setScope('online')}
              className={`px-2.5 py-1 rounded-md transition-colors ${
                scope === 'online'
                  ? 'bg-emerald-500/20 text-emerald-200 font-medium'
                  : 'text-slate-400 hover:text-white'
              }`}
            >
              Online
            </button>
            <button
              type="button"
              onClick={() => setScope('all')}
              className={`px-2.5 py-1 rounded-md transition-colors ${
                scope === 'all'
                  ? 'bg-emerald-500/20 text-emerald-200 font-medium'
                  : 'text-slate-400 hover:text-white'
              }`}
            >
              Total (Online + Loja Física)
            </button>
          </div>
        )}
      </div>

      {/* Receita Real v2 KPIs */}
      {hasRecon && (
        <div className="space-y-2.5">
          <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
            <div className="rounded-lg bg-[#0f1117] border border-[#2a2f3e] p-3.5">
              <p className="text-[11px] text-slate-400">
                Receita líquida de mercadoria (v2)
              </p>
              <p className="text-xl font-bold text-white mt-1">
                {fmtBRL(summary.net_merchandise_revenue_v2)}
              </p>
              <p className="text-[10px] text-slate-500 mt-0.5">
                {scope === 'all' ? 'Online + Loja Física' : 'Canal online'} · {data.daily_reconciliation.length}d reconciliados
              </p>
            </div>

            <div className="rounded-lg bg-[#0f1117] border border-[#2a2f3e] p-3.5">
              <p className="text-[11px] text-slate-400">Investimento em mídia</p>
              <p className="text-xl font-bold text-white mt-1">
                {fmtBRL(summary.ad_spend_total)}
              </p>
              <p className="text-[10px] text-slate-500 mt-0.5">
                Google Ads + Meta Ads ({data.days}d)
              </p>
            </div>

            <div className="rounded-lg bg-[#0f1117] border border-[#2a2f3e] p-3.5">
              <p className="text-[11px] text-slate-400">MER real (v2)</p>
              <p className="text-xl font-bold text-emerald-400 mt-1">
                {summary.mer_v2 != null ? `${summary.mer_v2.toFixed(2)}×` : '—'}
              </p>
              <p className="text-[10px] text-slate-500 mt-0.5">
                Receita líquida ÷ investimento total
              </p>
            </div>
          </div>

          {/* Linha separada: pendente de pagamento (partially_paid) */}
          {partialCount > 0 && (
            <div className="flex items-center justify-between gap-2 rounded-lg bg-[#0f1117]/70 border border-[#2a2f3e] px-3.5 py-2 text-xs">
              <span className="text-slate-300 capitalize">{partialLabel}</span>
              <span className="text-slate-200 font-medium">
                {partialCount} {partialCount === 1 ? 'pedido' : 'pedidos'} · {fmtBRL(partialAmount)}
              </span>
            </div>
          )}

          {/* Notas curtas canônicas */}
          {(data.revenue_definition_note || data.mer_scope_note) && (
            <div className="space-y-1 text-[11px] text-slate-400 pt-0.5">
              {data.revenue_definition_note && (
                <p className="flex items-start gap-1.5">
                  <Info size={12} className="text-slate-500 shrink-0 mt-0.5" />
                  <span>{data.revenue_definition_note}</span>
                </p>
              )}
              {data.mer_scope_note && (
                <p className="flex items-start gap-1.5 text-amber-200/85">
                  <Info size={12} className="text-amber-400 shrink-0 mt-0.5" />
                  <span>{data.mer_scope_note}</span>
                </p>
              )}
            </div>
          )}
        </div>
      )}

      {/* Saúde das Fontes */}
      {sources.length > 0 && (
        <div className="pt-2 border-t border-[#2a2f3e]">
          <p className="text-[11px] font-semibold text-slate-400 uppercase tracking-wider mb-2.5">
            Saúde das Fontes
          </p>
          <div className="grid grid-cols-2 sm:grid-cols-4 gap-2.5">
            {sources.map((src) => {
              const rawState = (src.health_state || 'UNCONFIGURED').toUpperCase()
              const meta = HEALTH_META[rawState] || HEALTH_META.UNCONFIGURED
              const Icon = meta.Icon
              const label = SOURCE_LABELS[src.source_system] || src.source_system
              return (
                <div
                  key={src.source_key || src.source_system}
                  className="rounded-lg bg-[#0f1117] border border-[#2a2f3e] p-3 flex flex-col justify-between gap-2"
                >
                  <div className="flex items-center justify-between gap-2">
                    <span className="text-xs font-medium text-slate-200 truncate">{label}</span>
                    <span
                      className={`inline-flex items-center gap-1 text-[10px] font-medium px-1.5 py-0.5 rounded border shrink-0 ${meta.badgeClass}`}
                    >
                      <Icon size={10} />
                      {meta.label}
                    </span>
                  </div>
                  <div className="flex items-center justify-between text-[10px] text-slate-500">
                    <span>{fmtRelativeShort(src.last_data_at)}</span>
                    {src.completeness_30d != null && (
                      <span>{Math.round(Number(src.completeness_30d) * 100)}% (30d)</span>
                    )}
                  </div>
                </div>
              )
            })}
          </div>
        </div>
      )}
    </section>
  )
}
