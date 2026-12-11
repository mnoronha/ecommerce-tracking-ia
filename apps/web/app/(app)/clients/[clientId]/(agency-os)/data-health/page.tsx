import Link from 'next/link'
import { redirect } from 'next/navigation'
import { ArrowLeft, CheckCircle2, AlertTriangle, XCircle, Clock, HelpCircle, RefreshCw, Calendar } from 'lucide-react'
import { createSupabaseServerClient } from '@/lib/supabase-server'
import { agencyApiFetch, AgencyApiError } from '@/lib/agency-api-client'

// ── Types ─────────────────────────────────────────────────────────────────────

interface DataHealthEntry {
  domain:                 string
  source_key?:            string
  source_system:          string
  semantic_domain?:       string
  source_state:           string
  collection_status:      string
  freshness_status:       string
  reconciliation_status:  string
  last_attempt_at?:       string
  last_data_at?:          string
  last_validated_at?:     string
  last_reconciled_at?:    string
  reconciliation_state?:  string
  reason?:                string
  checked_at:             string
}

interface DataHealthOut {
  client_id:  string
  health:     DataHealthEntry[]
  checked_at: string
}

interface PipelineHealthOut {
  client_id:       string
  last_collection: Record<string, string | null>
  certification:   Record<string, string | null>
  last_report_at?: string
  checked_at:      string
}

interface CommercialEventHit {
  id: string
  name: string
  start: string
  end: string
  overlap_start: string
  overlap_end: string
  impact: string
}

interface AlternativeComparisonOut {
  mode: 'previous_period' | 'pre_event' | 'yoy'
  label: string
  baseline_period: { start: string; end: string }
  available: boolean
  unavailable_reason?: string | null
  active?: boolean
  delta_total?: number | null
  delta_pct?: number | null
  dominant_driver?: string | null
}

interface RevenueVarianceOut {
  client_id: string
  days: number
  compare_mode?: 'previous_period' | 'pre_event' | 'yoy'
  periods: {
    baseline: { start: string; end: string }
    current: { start: string; end: string }
  }
  commercial_events?: {
    baseline: CommercialEventHit[]
    current: CommercialEventHit[]
    natural_baseline?: CommercialEventHit[]
  }
  commercial_calendar_warning?: string | null
  comparison_context_note?: string | null
  alternative_comparisons?: AlternativeComparisonOut[]
  decomposition: {
    status: string
    reason?: string | null
    baseline?: { sessions: number; orders: number; revenue: number; conversion_rate: number; aov: number }
    current?: { sessions: number; orders: number; revenue: number; conversion_rate: number; aov: number }
    delta_total?: number | null
    delta_pct?: number | null
    contributions?: { sessions: number; conversion_rate: number; aov: number } | null
    dominant_driver?: string | null
  }
  hypotheses: Array<{
    driver: string
    category: string
    confidence: string
    summary: string
  }>
  ga4_consent_note?: string | null
}

// ── Helpers ───────────────────────────────────────────────────────────────────

const STATUS_ICON: Record<string, React.ElementType> = {
  OK:         CheckCircle2,
  FRESH:      CheckCircle2,
  STALE:      Clock,
  NO_DATA:    HelpCircle,
  NOT_APPLICABLE: XCircle,
  ERROR:      AlertTriangle,
  UNKNOWN:    HelpCircle,
  DEGRADED:   AlertTriangle,
}

const STATUS_CLASS: Record<string, string> = {
  OK:             'text-emerald-400',
  FRESH:          'text-emerald-400',
  STALE:          'text-yellow-400',
  NO_DATA:        'text-slate-500',
  NOT_APPLICABLE: 'text-slate-600',
  ERROR:          'text-red-400',
  UNKNOWN:        'text-slate-500',
  DEGRADED:       'text-yellow-400',
}

function StatusPill({ status }: { status: string }) {
  const Icon  = STATUS_ICON[status] || HelpCircle
  const cls   = STATUS_CLASS[status] || 'text-slate-400'
  return (
    <span className={`inline-flex items-center gap-1 text-xs font-medium ${cls}`}>
      <Icon size={11} />
      {status}
    </span>
  )
}

function sourceOverallStatus(s: DataHealthEntry): string {
  if ([s.source_state, s.collection_status, s.freshness_status, s.reconciliation_status].includes('ERROR')) return 'ERROR'
  if (['STALE', 'DEGRADED'].some(v => [s.source_state, s.freshness_status, s.reconciliation_status].includes(v))) return 'STALE'
  if (s.source_state === 'NO_DATA' || s.collection_status === 'NO_DATA') return 'NO_DATA'
  if (s.source_state === 'NOT_CONTRACTED' || s.source_state === 'NOT_APPLICABLE') return 'NOT_APPLICABLE'
  if (s.collection_status === 'OK' && (s.freshness_status === 'FRESH' || s.freshness_status === 'OK')) return 'OK'
  return 'UNKNOWN'
}

function fmtRelative(iso?: string | null): string {
  if (!iso) return '—'
  const d   = new Date(iso)
  const now = Date.now()
  const ms  = now - d.getTime()
  const min = Math.floor(ms / 60000)
  if (min < 60) return `${min}min atrás`
  const h = Math.floor(min / 60)
  if (h < 24) return `${h}h atrás`
  return `${Math.floor(h / 24)}d atrás`
}

// ── Page ──────────────────────────────────────────────────────────────────────

export default async function DataHealthPage({
  params,
  searchParams,
}: {
  params: Promise<{ clientId: string }>
  searchParams?: Promise<{ compare?: string | string[] }>
}) {
  const { clientId } = await params
  const resolvedSearch = searchParams ? await searchParams : {}
  const rawCompare = Array.isArray(resolvedSearch.compare) ? resolvedSearch.compare[0] : resolvedSearch.compare
  const compareMode: 'previous_period' | 'pre_event' | 'yoy' =
    rawCompare === 'pre_event' || rawCompare === 'yoy' ? rawCompare : 'previous_period'

  // Auth
  const supabase = await createSupabaseServerClient()
  const { data: { user } } = await supabase.auth.getUser()
  if (!user) redirect('/login')

  // Fetch from Agency API directly (server component — agency-only route)
  let health: DataHealthOut | null = null
  let pipeline: PipelineHealthOut | null = null
  let variance: RevenueVarianceOut | null = null
  let errorMsg: string | null = null

  try {
    ;[health, pipeline, variance] = await Promise.all([
      agencyApiFetch<DataHealthOut>(`clients/${clientId}/health`),
      agencyApiFetch<PipelineHealthOut>(`clients/${clientId}/pipeline-health`),
      agencyApiFetch<RevenueVarianceOut>(
        `clients/${clientId}/revenue-variance?days=7&compare_mode=${compareMode}`,
      ).catch(() => null),
    ])
  } catch (err) {
    if (err instanceof AgencyApiError && err.status === 404) {
      errorMsg = 'Nenhum dado de saúde encontrado para este cliente.'
    } else {
      errorMsg = 'Não foi possível carregar os dados de saúde. Tente novamente.'
    }
  }

  const sources = health?.health || []
  const domains = [...new Set(sources.map(s => s.domain))].sort()

  return (
    <div className="p-8 max-w-5xl">
      {/* Header */}
      <div className="mb-8">
        <Link href={`/clients/${clientId}/dashboard`} className="inline-flex items-center gap-1.5 text-slate-500 hover:text-white text-xs mb-4 transition-colors">
          <ArrowLeft size={12} /> Voltar
        </Link>
        <div className="flex items-start justify-between gap-4 flex-wrap">
          <div>
            <h1 className="text-xl font-bold text-white mb-1">Saúde dos Dados</h1>
            <p className="text-xs text-slate-500">
              Fontes canônicas via Agency API · fonte: Core
            </p>
          </div>
          {health?.checked_at && (
            <p className="text-xs text-slate-600 flex items-center gap-1">
              <RefreshCw size={10} />
              verificado {fmtRelative(health.checked_at)}
            </p>
          )}
        </div>
      </div>

      {errorMsg && (
        <div className="rounded-xl border border-yellow-500/20 bg-yellow-500/5 p-5 text-sm text-yellow-300 mb-6">
          {errorMsg}
        </div>
      )}

      {/* Revenue Variance Diagnosis (Shapley S x CR x AOV — Agency-only) */}
      {variance && (
        <section className="mb-8 rounded-xl border border-[#2a2f3e] bg-[#1a1f2e] p-5 space-y-4">
          <div className="flex items-start justify-between gap-4 flex-wrap">
            <div>
              <h2 className="text-sm font-semibold text-white">
                Diagnóstico de Variação de Receita (Shapley · últimos {variance.days}d vs{' '}
                {variance.compare_mode === 'pre_event'
                  ? 'período pré-evento'
                  : variance.compare_mode === 'yoy'
                    ? 'mesmo período do ano anterior'
                    : `${variance.days}d anteriores`}
                )
              </h2>
              <p className="text-xs text-slate-500 mt-0.5">
                {variance.periods.baseline.start}..{variance.periods.baseline.end} → {variance.periods.current.start}..{variance.periods.current.end}
              </p>
            </div>
            {variance.decomposition.dominant_driver && (
              <span className="text-[11px] font-medium px-2.5 py-1 rounded-full bg-indigo-500/15 text-indigo-300 border border-indigo-500/30">
                Principal driver: {
                  variance.decomposition.dominant_driver === 'sessions' ? 'Sessões'
                  : variance.decomposition.dominant_driver === 'conversion_rate' ? 'Conversão (pedidos/sessão)'
                  : variance.decomposition.dominant_driver === 'aov' ? 'Ticket Médio'
                  : 'Estável'
                }
              </span>
            )}
          </div>

          {variance.commercial_calendar_warning && (
            <div className="rounded-lg border border-amber-500/35 bg-amber-500/10 px-3.5 py-2.5 text-xs text-amber-200 flex items-start gap-2.5">
              <Calendar size={14} className="text-amber-400 shrink-0 mt-0.5" />
              <div className="space-y-1">
                <p className="font-medium text-amber-100">{variance.commercial_calendar_warning}</p>
                {variance.commercial_events && (
                  <div className="flex flex-wrap gap-1.5">
                    {[
                      ...(variance.commercial_events.baseline || []).map(ev => ({ ...ev, scope: 'base' })),
                      ...(variance.commercial_events.current || []).map(ev => ({ ...ev, scope: 'atual' })),
                    ].map(ev => (
                      <span
                        key={`${ev.scope}-${ev.id}-${ev.start}`}
                        className="inline-flex items-center px-2 py-0.5 rounded bg-amber-500/15 border border-amber-500/25 text-[10px] text-amber-200"
                      >
                        {ev.name} ({ev.scope}: {ev.overlap_start}..{ev.overlap_end})
                      </span>
                    ))}
                  </div>
                )}
              </div>
            </div>
          )}

          {variance.comparison_context_note && (
            <div className="rounded-lg border border-indigo-500/30 bg-indigo-500/10 px-3.5 py-2 text-xs text-indigo-200">
              {variance.comparison_context_note}
            </div>
          )}

          {variance.alternative_comparisons && variance.alternative_comparisons.length > 0 && (
            <div className="flex flex-wrap items-center gap-2 pt-0.5">
              <span className="text-[11px] text-slate-400 mr-1">Comparação alternativa:</span>
              {variance.alternative_comparisons.map(opt => {
                const href =
                  opt.mode === 'previous_period'
                    ? `/clients/${clientId}/data-health`
                    : `/clients/${clientId}/data-health?compare=${opt.mode}`
                if (!opt.available) {
                  return (
                    <span
                      key={opt.mode}
                      className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-lg border border-[#2a2f3e] bg-[#0f1117]/60 text-[11px] text-slate-500 cursor-not-allowed"
                      title={`Sem dados suficientes para ${opt.baseline_period.start}..${opt.baseline_period.end}`}
                    >
                      <span>{opt.label}</span>
                      <span className="text-[10px] text-slate-600">(sem dados)</span>
                    </span>
                  )
                }
                const isActive = Boolean(opt.active)
                return (
                  <Link
                    key={opt.mode}
                    href={href}
                    className={`inline-flex items-center gap-1.5 px-2.5 py-1 rounded-lg border text-[11px] transition-colors ${
                      isActive
                        ? 'border-indigo-400/60 bg-indigo-500/20 text-indigo-100 font-medium'
                        : 'border-[#2a2f3e] bg-[#0f1117] text-slate-200 hover:border-indigo-500/40 hover:text-white'
                    }`}
                  >
                    <span>{opt.label}</span>
                    <span className="text-[10px] text-slate-400">
                      ({opt.baseline_period.start.slice(5)}..{opt.baseline_period.end.slice(5)})
                    </span>
                    {opt.delta_pct !== null && opt.delta_pct !== undefined && (
                      <span
                        className={`text-[10px] font-semibold ${
                          opt.delta_pct >= 0 ? 'text-emerald-400' : 'text-red-400'
                        }`}
                      >
                        {opt.delta_pct >= 0 ? '+' : ''}
                        {opt.delta_pct.toFixed(1)}%
                      </span>
                    )}
                  </Link>
                )
              })}
            </div>
          )}

          {variance.ga4_consent_note && (
            <div className="rounded-lg border border-amber-500/25 bg-amber-500/5 px-3.5 py-2.5 text-xs text-amber-200">
              <strong>Nota sobre consentimento GA4 (LGPD):</strong> {variance.ga4_consent_note}
            </div>
          )}

          {variance.decomposition.status === 'OK' && variance.decomposition.contributions ? (
            <div className="grid grid-cols-1 sm:grid-cols-4 gap-3">
              <div className="rounded-lg bg-[#0f1117] border border-[#2a2f3e] p-3.5">
                <p className="text-[11px] text-slate-500 uppercase">Variação Total</p>
                <p className={`text-lg font-bold mt-1 ${(variance.decomposition.delta_total ?? 0) >= 0 ? 'text-emerald-400' : 'text-red-400'}`}>
                  {(variance.decomposition.delta_total ?? 0) >= 0 ? '+' : ''}
                  R$ {(variance.decomposition.delta_total ?? 0).toLocaleString('pt-BR', { minimumFractionDigits: 2 })}
                </p>
                {variance.decomposition.delta_pct !== null && variance.decomposition.delta_pct !== undefined && (
                  <p className="text-[11px] text-slate-400 mt-0.5">
                    {variance.decomposition.delta_pct >= 0 ? '+' : ''}{variance.decomposition.delta_pct.toFixed(1)}%
                  </p>
                )}
              </div>
              {(
                [
                  ['Sessões', variance.decomposition.contributions.sessions],
                  ['Conversão', variance.decomposition.contributions.conversion_rate],
                  ['Ticket Médio', variance.decomposition.contributions.aov],
                ] as Array<[string, number]>
              ).map(([label, val]) => (
                <div key={label} className="rounded-lg bg-[#0f1117] border border-[#2a2f3e] p-3.5">
                  <p className="text-[11px] text-slate-500 uppercase">Efeito {label}</p>
                  <p className={`text-base font-semibold mt-1 ${val >= 0 ? 'text-emerald-400' : 'text-red-400'}`}>
                    {val >= 0 ? '+' : ''}R$ {val.toLocaleString('pt-BR', { minimumFractionDigits: 2 })}
                  </p>
                </div>
              ))}
            </div>
          ) : (
            <p className="text-xs text-slate-400">
              Dados insuficientes para decomposição Shapley neste período ({variance.decomposition.reason || 'sem sessões GA4 ou receita'}).
            </p>
          )}

          {variance.hypotheses.length > 0 && (
            <div className="space-y-1.5 pt-1">
              <p className="text-[11px] font-semibold text-slate-400 uppercase tracking-wider">Hipóteses Determinísticas</p>
              <ul className="space-y-1.5">
                {variance.hypotheses.map((h, idx) => (
                  <li key={idx} className="text-xs text-slate-300 flex items-start gap-2">
                    <span className="text-[10px] font-semibold px-1.5 py-0.5 rounded bg-slate-800 text-slate-300 uppercase shrink-0">
                      {h.category}
                    </span>
                    <span>{h.summary}</span>
                  </li>
                ))}
              </ul>
            </div>
          )}
        </section>
      )}

      {/* Pipeline summary */}
      {pipeline && (
        <section className="mb-8">
          <h2 className="text-xs font-semibold text-slate-400 uppercase tracking-wider mb-3">Última Coleta por Domínio</h2>
          <div className="grid grid-cols-2 sm:grid-cols-4 gap-3">
            {Object.entries(pipeline.last_collection).map(([domain, at]) => (
              <div key={domain} className="bg-[#1a1f2e] rounded-xl p-4">
                <p className="text-xs text-slate-500 uppercase tracking-wide mb-1">{domain}</p>
                <p className="text-sm font-medium text-white">{fmtRelative(at)}</p>
                {pipeline.certification[domain] && (
                  <p className="text-xs text-emerald-400 mt-1">{pipeline.certification[domain]}</p>
                )}
              </div>
            ))}
          </div>
          {pipeline.last_report_at && (
            <p className="text-xs text-slate-500 mt-3">
              Último snapshot de métricas: {fmtRelative(pipeline.last_report_at)}
            </p>
          )}
        </section>
      )}

      {/* Sources by domain */}
      {domains.length > 0 && (
        <section>
          <h2 className="text-xs font-semibold text-slate-400 uppercase tracking-wider mb-3">Fontes por Domínio</h2>
          {domains.map(domain => {
            const domainSources = sources.filter(s => s.domain === domain)
            return (
              <div key={domain} className="mb-6">
                <h3 className="text-xs font-medium text-slate-500 uppercase tracking-wide mb-2">{domain}</h3>
                <div className="bg-[#1a1f2e] rounded-xl overflow-hidden">
                  <table className="w-full text-sm">
                    <thead>
                      <tr className="border-b border-[#2a2f3e]">
                        <th className="text-left px-4 py-2.5 text-xs text-slate-500 font-medium">Fonte</th>
                        <th className="text-left px-4 py-2.5 text-xs text-slate-500 font-medium">Saúde</th>
                        <th className="text-left px-4 py-2.5 text-xs text-slate-500 font-medium">Último dado</th>
                        <th className="text-left px-4 py-2.5 text-xs text-slate-500 font-medium">Detalhes</th>
                      </tr>
                    </thead>
                    <tbody>
                      {domainSources.map(s => {
                        const overall = sourceOverallStatus(s)
                        const hasIssue = overall === 'ERROR' || overall === 'STALE'
                        return (
                          <tr key={s.source_key || s.source_system} className="border-b border-[#2a2f3e] last:border-0">
                            <td className="px-4 py-3">
                              <p className="text-xs font-medium text-slate-300">{s.source_system}</p>
                              {s.semantic_domain && (
                                <p className="text-[10px] text-slate-600">{s.semantic_domain}</p>
                              )}
                            </td>
                            <td className="px-4 py-3">
                              <StatusPill status={overall} />
                            </td>
                            <td className="px-4 py-3 text-xs text-slate-500">{fmtRelative(s.last_data_at)}</td>
                            <td className="px-4 py-3">
                              {hasIssue && s.reason && (
                                <p className="text-[10px] text-red-400 max-w-[200px] truncate" title={s.reason}>{s.reason}</p>
                              )}
                              {!hasIssue && (
                                <span className="text-[10px] text-slate-600">
                                  {s.collection_status} · {s.freshness_status}
                                </span>
                              )}
                            </td>
                          </tr>
                        )
                      })}
                    </tbody>
                  </table>
                </div>
              </div>
            )
          })}
        </section>
      )}

      {!errorMsg && sources.length === 0 && (
        <div className="bg-[#1a1f2e] border border-[#2a2f3e] rounded-xl p-12 text-center">
          <HelpCircle size={32} className="text-slate-600 mx-auto mb-3" />
          <p className="text-slate-400">Nenhuma fonte de dados registrada ainda.</p>
        </div>
      )}
    </div>
  )
}
