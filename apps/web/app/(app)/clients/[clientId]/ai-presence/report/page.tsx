'use client'

import { useEffect, useState } from 'react'
import { flushSync } from 'react-dom'
import { PresencePlanReport, type PresenceClientPlan } from '@/components/ai-presence-client-plan'
import Link from 'next/link'
import { useParams } from 'next/navigation'
import {
  AlertTriangle,
  ArrowLeft,
  CalendarClock,
  CheckCircle2,
  FileText,
  FileWarning,
  Info,
  Loader2,
  MessageSquareQuote,
  Printer,
  ShieldAlert,
  Sparkles,
  Store,
  Tag,
  Users,
  Wrench,
  XCircle,
} from 'lucide-react'

interface CompetitorEntry {
  name: string
  domain: string
  mentions: number
}

interface MissedExample {
  platform: string
  platform_label: string
  prompt: string
  excerpt: string
  date?: string
}

interface PlainActionItem {
  title: string
  why: string
  regulatory_review: boolean
  urls?: string[]
}

interface ClientViewPayload {
  ai_collection_date?: string | null
  period_label: string
  ga4_period_label?: string
  tracking_status_label: string
  provisional_plain_notice: string | null
  opening_highlights: string[]
  collection_rounds?: Array<{ date: string; mentioned: number; total: number }>
  collection_rounds_label?: string | null
  collection_heading?: string | null
  site_source_rounds?: Array<{ date: string; cited: number; total: number }>
  analytics_consent_note?: string | null
  catalog_destinations?: {
    snapshot: string
    approved: { shopping?: number; free_listings?: number }
    same_approved: boolean
    retail_rejected: number
    ads_only_restricted: number
    includes_video: boolean
  } | null
  site_performance?: { mobile_main_content_ms: number | null; desktop_blocking_ms: number | null }
  ai_funnel: {
    window_days: number
    period_label: string
    ai_collection_date?: string | null
    ai_presence_mentioned: number | null
    ai_presence_total: number | null
    ai_traffic_available: boolean
    ai_sessions: number | null
    ai_purchases?: number | null
    ai_conversions: number | null
    ai_revenue: number | null
    attribution_disclaimer: string
  }
  missed_examples: MissedExample[]
  competitors_split: {
    competitor_stores: CompetitorEntry[]
    cited_brands: CompetitorEntry[]
    editorial_sources?: CompetitorEntry[]
    marketplaces?: CompetitorEntry[]
  }
  action_plan: {
    client_team_title: string
    client_team_items: PlainActionItem[]
    norolabs_team_title: string
    norolabs_team_items: PlainActionItem[]
  }
  next_steps: string
  methodology_plain: string
}

interface ReportPayload {
  client_plan?: PresenceClientPlan | null
  version: string
  can_approve_delivery?: boolean
  report_status: string
  approved_for_delivery: boolean
  draft_banner: string | null
  cfm_notice: string | null
  provisional_notice: string | null
  client: {
    id: string
    client_id?: string | null
    pixel_id?: string | null
    name: string | null
    vertical: string
    domain: string | null
  }
  audit: {
    id: string
    score_total: number | null
    audit_coverage: number | null
    confidence: string | null
    score_is_provisional: boolean
    baseline_period_start: string | null
    baseline_period_end: string | null
    finished_at: string | null
  } | null
  areas: Array<{
    key: string
    label: string
    score: number | null
    state: string
    status_label: string
  }>
  ai_visibility: {
    available: boolean
    non_brand_appearance_rate?: number | null
    appearance_period?: { minimum: number; maximum: number; rounds: unknown[] } | null
    non_brand_share_of_voice?: number | null
    non_brand_mentioned_count?: number | null
    non_brand_valid_responses?: number | null
    non_brand_top_competitors?: Array<{ domain: string; mentions: number }>
    brand_presence_info?: { total?: number; mentioned?: number; appearance_rate?: number | null } | null
    by_intent?: Record<
      string,
      { total?: number; mentioned?: number; appearance_rate?: number | null; share_of_voice?: number | null }
    >
    by_platform?: Record<
      string,
      {
        non_brand_appearance_rate?: number | null
        non_brand_mentioned?: number
        non_brand_total?: number
        non_brand_share_of_voice?: number | null
      }
    >
    cfm_regulated: boolean
    allow_promotional_comparison: boolean
  }
  source_map?: {
    available: boolean
    collection_date: string | null
    summary: {
      missed_non_brand_total: number
      refused_count: number
      missed_with_sources: number
      missed_without_sources: number
      unique_domains: number
      total_url_citations: number
    }
    by_category: Array<{
      key: string
      label: string
      unique_domains: number
      responses_cited: number
      url_citations: number
    }>
    domains: Array<{
      domain: string
      display_name: string
      category: string
      category_label: string
      responses_cited: number
      url_citations: number
      platform_labels: string[]
      question_type_labels: string[]
      sample_urls: string[]
    }>
  } | null
  feed_by_channel: {
    available: boolean
    reason?: string
    snapshot_date?: string | null
    online: {
      total_products: number | null
      approved_only: number | null
      disapproved_products: number | null
      products_with_errors: number | null
      missing_gtin: number | null
      missing_gtin_pct: number | null
      share_of_total_missing_gtin: number | null
      custom_labels_pct: number | null
    } | null
    local: {
      total_products: number | null
      products_blocked_or_pending: number | null
      error_rate: number | null
      root_cause: string
      missing_gtin: number | null
      missing_gtin_pct: number | null
      share_of_total_missing_gtin: number | null
      custom_labels_pct: number | null
    } | null
  } | null
  presence_to_revenue: {
    ai_traffic_available: boolean
    ai_traffic_reason: string | null
    window_days: number
    ai_sessions: number | null
    ai_conversions: number | null
    ai_revenue: number | null
    gsc_available: boolean
    gsc_reason: string | null
    gsc_impressions: number | null
    gsc_clicks: number | null
  } | null
  quick_wins: Array<{
    id: string
    severity: string
    owner: string | null
    summary: string
    recommendation: string | null
    regulatory_review: boolean
  }>
  unknown_gaps: Array<{
    check_id: string
    area: string
    reason: string
  }>
  methodology_note: string
  client_view?: ClientViewPayload
}

const PLATFORM_LABELS: Record<string, string> = {
  chatgpt: 'ChatGPT',
  gemini: 'Gemini',
  ai_mode: 'Google AI Mode',
  perplexity: 'Perplexity',
}

function fmtPct(v: number | null | undefined, digits = 1): string {
  if (v === null || v === undefined || Number.isNaN(Number(v))) return 'Sem dado'
  return `${(Number(v) * 100).toFixed(digits).replace('.', ',')}%`
}

function fmtScore(v: number | null | undefined): string {
  if (v === null || v === undefined || Number.isNaN(Number(v))) return '—'
  return Number(v).toFixed(1).replace('.', ',')
}

function fmtInt(v: number | null | undefined): string {
  if (v === null || v === undefined || Number.isNaN(Number(v))) return 'Sem dado'
  return Number(v).toLocaleString('pt-BR')
}

function fmtBRL(v: number | null | undefined, rounded = false): string {
  if (v === null || v === undefined || Number.isNaN(Number(v))) return 'Sem dado'
  return Number(v).toLocaleString('pt-BR', {
    style: 'currency',
    currency: 'BRL',
    maximumFractionDigits: rounded ? 0 : 2,
    minimumFractionDigits: rounded ? 0 : 2,
  })
}

export default function AiPresenceReportDraftPage() {
  const params = useParams()
  const clientId = params.clientId as string

  const [result, setResult] = useState<{ clientId: string; report: ReportPayload } | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const [viewMode, setViewMode] = useState<'client' | 'annex'>('client')
  const [decisionPending, setDecisionPending] = useState(false)
  const [decisionError, setDecisionError] = useState<string | null>(null)

  useEffect(() => {
    const controller = new AbortController()
    async function load() {
      setLoading(true)
      setError(null)
      try {
        const res = await fetch(`/api/client-proxy/presence/${encodeURIComponent(clientId)}/report`, {
          cache: 'no-store',
          signal: controller.signal,
        })
        if (!res.ok) {
          const body = await res.json().catch(() => ({}))
          throw new Error(body?.detail || `Erro HTTP ${res.status}`)
        }
        const report: ReportPayload = await res.json()
        if (!controller.signal.aborted) setResult({ clientId, report })
      } catch (e) {
        if (!controller.signal.aborted) setError(e instanceof Error ? e.message : 'Falha ao carregar rascunho de relatório.')
      } finally {
        if (!controller.signal.aborted) setLoading(false)
      }
    }
    void load()
    return () => controller.abort()
  }, [clientId])

  const report = result?.clientId === clientId ? result.report : null

  if (loading) {
    return (
      <div className="flex items-center justify-center py-28">
        <Loader2 size={28} className="animate-spin text-indigo-400" />
      </div>
    )
  }

  if (error || !report) {
    return (
      <div className="max-w-3xl mx-auto p-8">
        <div className="bg-rose-500/10 border border-rose-500/30 rounded-xl p-6 text-sm text-rose-300 flex items-center gap-2">
          <XCircle size={18} />
          <span>{error || 'Relatório indisponível.'}</span>
        </div>
      </div>
    )
  }

  const isClinic = report.client.vertical === 'clinica'
  const cv = report.client_view
  const clientName = report.client.name || clientId
  const isEnutri = [report.client.client_id, report.client.pixel_id].includes('enutri-4sph')
  const isDraftPrint = viewMode === 'annex' || !report.approved_for_delivery

  async function decideDelivery() {
    if (!report || decisionPending) return
    const approved = !report.approved_for_delivery
    if (!window.confirm(approved ? 'Aprovar esta versão para envio?' : 'Revogar a aprovação desta versão?')) return
    setDecisionPending(true)
    setDecisionError(null)
    try {
      const res = await fetch(`/api/client-proxy/presence/${encodeURIComponent(report.client.id)}/report/approval`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ version: report.version, approved }),
      })
      if (!res.ok) {
        const body = await res.json().catch(() => ({}))
        throw new Error(body?.detail || body?.error || 'Não foi possível salvar a decisão.')
      }
      setResult((current) => current?.clientId === clientId && current.report.version === report.version
        ? { clientId, report: { ...current.report, approved_for_delivery: approved } } : current)
    } catch (e) {
      setDecisionError(e instanceof Error ? e.message : 'Não foi possível salvar a decisão.')
    } finally {
      setDecisionPending(false)
    }
  }

  async function printCurrentReport() {
    if (!report || decisionPending) return
    setDecisionPending(true)
    setDecisionError(null)
    try {
      const res = await fetch(`/api/client-proxy/presence/${encodeURIComponent(report.client.id)}/report`, { cache: 'no-store' })
      if (!res.ok) throw new Error('Não foi possível verificar a versão atual antes de imprimir.')
      const current: ReportPayload = await res.json()
      if (current.client.id !== report.client.id) throw new Error('O cliente do relatório mudou.')
      if (document.getElementById('presence-print-report')?.dataset.clientId !== clientId) return
      flushSync(() => setResult({ clientId, report: current }))
      if (current.version !== report.version) {
        setDecisionError('O relatório mudou. Revise a versão atual antes de imprimir.')
        return
      }
      window.print()
    } catch (e) {
      setDecisionError(e instanceof Error ? e.message : 'Não foi possível preparar o PDF.')
    } finally {
      setDecisionPending(false)
    }
  }

  return (
    <div id="presence-print-report" data-client-id={clientId} className="max-w-4xl mx-auto px-6 py-6 space-y-6">
      <style>{`
        @media print {
          @page { size: A4; margin: 13mm; }
          body:has(#presence-print-report) :is(div, main):has(#presence-print-report) {
            max-height: none !important; height: auto !important; overflow: visible !important;
          }
          body:has(#presence-print-report) *:not(:has(#presence-print-report)):not(#presence-print-report):not(#presence-print-report *) {
            display: none !important;
          }
          body:has(#presence-print-report), #presence-print-report, #presence-print-report * {
            background: white !important; color: #172033 !important; box-shadow: none !important;
            border-color: #d6dce4 !important;
          }
          #presence-print-report { max-width: none; padding: 0; }
          #presence-print-report :is(h1,h2,h3,h4,h5) { break-after: avoid; }
          #presence-print-report :is(tr,li) { break-inside: avoid; }
        }
      `}</style>
      {/* Top action bar (hidden when printing) */}
      <div className="flex flex-wrap items-center justify-between gap-3 print:hidden">
        <Link
          href={`/clients/${clientId}/ai-presence`}
          className="inline-flex items-center gap-1.5 text-xs text-slate-400 hover:text-white"
        >
          <ArrowLeft size={14} />
          Voltar ao diagnóstico AI Presence
        </Link>

        <div className="flex flex-wrap items-center gap-2">
          <div className="inline-flex rounded-lg bg-[#151b27] border border-[#2a2f3e] p-0.5 text-xs">
            <button
              type="button"
              onClick={() => setViewMode('client')}
              className={`px-3 py-1.5 rounded-md font-medium transition-colors ${
                viewMode === 'client'
                  ? 'bg-indigo-600 text-white'
                  : 'text-slate-400 hover:text-white'
              }`}
            >
              Versão para o cliente
            </button>
            <button
              type="button"
              onClick={() => setViewMode('annex')}
              className={`px-3 py-1.5 rounded-md font-medium transition-colors ${
                viewMode === 'annex'
                  ? 'bg-indigo-600 text-white'
                  : 'text-slate-400 hover:text-white'
              }`}
            >
              Anexo técnico
            </button>
          </div>

          <button
            type="button"
            onClick={printCurrentReport}
            disabled={decisionPending}
            className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-lg bg-indigo-600 hover:bg-indigo-500 text-white text-xs font-medium"
          >
            <Printer size={14} />
            Imprimir / Salvar PDF
          </button>
        </div>
      </div>

      {isDraftPrint && (
        <p className="hidden print:block text-xs font-semibold">
          {viewMode === 'annex' ? 'Anexo técnico · uso interno' : 'Rascunho para revisão interna · envio pendente de aprovação'}
        </p>
      )}

      {/* Mandatory Draft Banner (internal review only) */}
      <div className="bg-amber-500/15 border-2 border-amber-500/50 rounded-xl p-4 flex items-center gap-3 print:hidden">
        <FileWarning size={20} className="text-amber-400 shrink-0" />
        <div className="text-xs">
          {!report.approved_for_delivery && (
            <p className="font-bold text-amber-300 tracking-wide">{report.draft_banner || 'Rascunho para revisão interna'}</p>
          )}
          <p className="text-amber-100/80 mt-0.5">
            Aprovado para envio externo:{' '}
            <strong>{report.approved_for_delivery ? 'Sim' : 'Não (aguarda revisão humana)'}</strong>
          </p>
          {report.can_approve_delivery && report.audit && viewMode === 'client' && (
            <button type="button" onClick={decideDelivery} disabled={decisionPending} className="mt-2 rounded border border-amber-400 px-2 py-1 font-medium disabled:opacity-50">
              {report.approved_for_delivery ? 'Revogar aprovação' : 'Aprovar para envio'}
            </button>
          )}
          {decisionError && <p role="alert" className="mt-2">{decisionError}</p>}
        </div>
      </div>

      {/* ================================================================= */}
      {/* VIEW 1: CLIENT-FACING 2-PAGE TEMPLATE (PLAIN LANGUAGE, ZERO JARGON) */}
      {/* ================================================================= */}
      {viewMode === 'client' && cv ? (
        <div className="space-y-6">
          {/* PÁGINA 1 — O QUE ENCONTRAMOS */}
          <article className="bg-[#151b27] border border-[#2a2f3e] rounded-2xl p-7 space-y-6">
            <header className="border-b border-[#2a2f3e] pb-5 flex flex-col sm:flex-row sm:items-end sm:justify-between gap-4">
              <div>
                <p className="text-[11px] uppercase tracking-widest text-indigo-400 font-semibold">
                  NoroLabs · Diagnóstico de Presença em Inteligência Artificial e Google
                </p>
                <h1 className="text-2xl font-bold text-white mt-1">{clientName}</h1>
                <p className="text-xs text-slate-400 mt-1">
                  {cv.collection_heading ? `${cv.collection_heading} · ` : ''}
                  Google Analytics: {cv.ga4_period_label || cv.period_label} · O que encontramos
                </p>
              </div>
              <div className="flex flex-wrap items-center gap-2">
                <span className="inline-flex items-center gap-1.5 px-3 py-1 rounded-full text-xs font-medium bg-emerald-500/15 text-emerald-300 border border-emerald-500/30">
                  <CheckCircle2 size={13} />
                  {cv.tracking_status_label}
                </span>
              </div>
            </header>

            {cv.provisional_plain_notice && (
              <div className="bg-amber-500/10 border border-amber-500/35 rounded-lg p-3.5 text-xs text-amber-200 flex items-start gap-2.5">
                <AlertTriangle size={16} className="text-amber-400 shrink-0 mt-0.5" />
                <span>{cv.provisional_plain_notice}</span>
              </div>
            )}

            {isClinic && (
              <div className="bg-sky-500/10 border border-sky-500/30 rounded-lg p-3.5 text-xs text-sky-200 flex items-start gap-2.5">
                <ShieldAlert size={16} className="text-sky-400 shrink-0 mt-0.5" />
                <span>
                  Relatório informativo preparado dentro das diretrizes do Conselho Federal de Medicina (CFM), sem
                  comparações promocionais. Toda publicação recomendada passa por revisão médica prévia.
                </span>
              </div>
            )}

            {/* Opening Highlights */}
            <section className="space-y-3">
              <div className="flex items-center gap-2">
                <Sparkles size={16} className="text-indigo-400" />
                <h2 className="text-base font-semibold text-white">O que encontramos</h2>
              </div>
              <ul className="space-y-2.5">
                {cv.opening_highlights.map((sentence, idx) => (
                  <li
                    key={idx}
                    className="bg-[#0f1117] border border-[#23293a] rounded-xl p-4 text-sm text-slate-200 leading-relaxed flex items-start gap-3"
                  >
                    <span className="w-6 h-6 rounded-full bg-indigo-500/20 text-indigo-300 text-xs font-bold flex items-center justify-center shrink-0 mt-0.5">
                      {idx + 1}
                    </span>
                    <span>{sentence}</span>
                  </li>
                ))}
              </ul>
            </section>

            {/* Simple AI Funnel (AI only — no organic Search Console mixed in) */}
            <section className="space-y-2.5">
              <h2 className="text-sm font-semibold text-white">
                Da presença nas IAs até visitas e compras (Google Analytics: {cv.ai_funnel.period_label})
              </h2>
              <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
                <div className="bg-[#0f1117] border border-[#23293a] rounded-xl p-4">
                  <p className="text-xs text-slate-400">
                    Aparições nas IAs sem citar a marca
                  </p>
                  {(cv.collection_rounds_label || cv.ai_funnel.ai_collection_date) && (
                    <p className="text-[11px] text-slate-400">{cv.collection_rounds_label || cv.ai_funnel.ai_collection_date}</p>
                  )}
                  <p className="text-xl font-bold text-white mt-1">
                    {cv.ai_funnel.ai_presence_mentioned !== null && cv.ai_funnel.ai_presence_total
                      ? `${cv.ai_funnel.ai_presence_mentioned} de ${cv.ai_funnel.ai_presence_total} respostas`
                      : 'Sem dado'}
                  </p>
                </div>
                <div className="bg-[#0f1117] border border-[#23293a] rounded-xl p-4">
                  <p className="text-xs text-slate-400">Visitas vindas de IAs (28 dias)</p>
                  <p className="text-xl font-bold text-white mt-1">
                    {cv.ai_funnel.ai_traffic_available ? fmtInt(cv.ai_funnel.ai_sessions) : 'Sem dado'}
                  </p>
                  {cv.ai_funnel.ai_traffic_available && (
                    <p className="text-[11px] text-slate-400 mt-0.5">
                      {cv.ai_funnel.ai_purchases !== null && cv.ai_funnel.ai_purchases !== undefined
                        ? `${fmtInt(cv.ai_funnel.ai_purchases)} ${cv.ai_funnel.ai_purchases === 1 ? 'compra registrada' : 'compras registradas'}`
                        : `${fmtInt(cv.ai_funnel.ai_conversions)} eventos de conversão`}
                    </p>
                  )}
                </div>
                <div className="bg-[#0f1117] border border-[#23293a] rounded-xl p-4">
                  <p className="text-xs text-slate-400">Vendas em visitas vindas de IAs</p>
                  <p className="text-xl font-bold text-emerald-400 mt-1">
                    {cv.ai_funnel.ai_traffic_available ? fmtBRL(cv.ai_funnel.ai_revenue, true) : 'Sem dado'}
                  </p>
                  <p className="text-[11px] text-slate-400 mt-0.5">Atribuição de sessão no Google Analytics</p>
                </div>
              </div>
              <p className="text-[11px] text-slate-400">{cv.ai_funnel.attribution_disclaimer}</p>
              {cv.analytics_consent_note && <p className="text-[11px] text-slate-400">{cv.analytics_consent_note}</p>}
            </section>

            {/* Real Examples where the client did NOT appear */}
            {cv.missed_examples.length > 0 && (
              <section className="space-y-3">
                <div className="flex items-center gap-2">
                  <MessageSquareQuote size={16} className="text-amber-400" />
                  <h2 className="text-sm font-semibold text-white">
                    Exemplos reais em que {clientName} não foi citada
                  </h2>
                </div>
                <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
                  {cv.missed_examples.map((ex, idx) => (
                    <div
                      key={idx}
                      className="bg-[#0f1117] border border-[#23293a] rounded-xl p-4 space-y-2.5 text-xs"
                    >
                      <div className="flex items-center justify-between gap-2">
                        <span className="px-2 py-0.5 rounded bg-indigo-500/15 text-indigo-300 font-semibold text-[11px]">
                          {ex.platform_label}{ex.date ? ` · ${ex.date.split('-').reverse().join('/')}` : ''}
                        </span>
                        <span className="text-[11px] text-amber-300">Sem menção à marca</span>
                      </div>
                      <div>
                        <p className="text-[11px] uppercase tracking-wider text-slate-500">Pergunta feita à IA</p>
                        <p className="text-sm font-medium text-white mt-0.5">&ldquo;{ex.prompt}&rdquo;</p>
                      </div>
                      <div>
                        <p className="text-[11px] uppercase tracking-wider text-slate-500">Trecho da resposta</p>
                        <p className="text-slate-300 leading-relaxed mt-0.5 italic">&ldquo;{ex.excerpt}&rdquo;</p>
                      </div>
                    </div>
                  ))}
                </div>
              </section>
            )}

            {!!cv.collection_rounds?.length && (
              <section className="space-y-1 text-xs">
                <h2 className="text-sm font-semibold text-white">Aparições sem a marca por rodada</h2>
                <ul className="space-y-1">
                  {cv.collection_rounds.map((round) => (
                    <li key={round.date}>{round.date.split('-').reverse().join('/')}: {round.mentioned} de {round.total} respostas</li>
                  ))}
                </ul>
              </section>
            )}

            {!!cv.site_source_rounds?.length && (
              <section className="space-y-1 text-xs">
                <h2 className="text-sm font-semibold text-white">Site de {clientName} citado como fonte</h2>
                <p>{cv.site_source_rounds.map((round) =>
                  `${round.date.split('-').reverse().join('/')}: ${round.cited} de ${round.total} respostas`
                ).join(' · ')}.</p>
                {cv.site_source_rounds.length > 1 && (
                  <p>Total: {cv.site_source_rounds.reduce((n, r) => n + r.cited, 0)} de {cv.site_source_rounds.reduce((n, r) => n + r.total, 0)} respostas.</p>
                )}
              </section>
            )}

            {(cv.site_performance?.mobile_main_content_ms != null || cv.site_performance?.desktop_blocking_ms != null) && (
              <section className="space-y-1 text-xs">
                <h2 className="text-sm font-semibold text-white">Velocidade do site</h2>
                {cv.site_performance.mobile_main_content_ms != null && (
                  <p>No celular, o conteúdo principal levou {(cv.site_performance.mobile_main_content_ms / 1000).toLocaleString('pt-BR', { minimumFractionDigits: 1, maximumFractionDigits: 1 })} s para aparecer.</p>
                )}
                {cv.site_performance.desktop_blocking_ms != null && (
                  <p>No computador, os scripts bloquearam a resposta da página por {cv.site_performance.desktop_blocking_ms.toLocaleString('pt-BR')} ms no teste.</p>
                )}
              </section>
            )}

            {!isClinic && report.feed_by_channel?.available && report.feed_by_channel.online && (
              <section className="space-y-1 text-xs">
                <h2 className="text-sm font-semibold text-white">Catálogo do Google</h2>
                <p>{report.feed_by_channel.snapshot_date && `Posição em ${report.feed_by_channel.snapshot_date.split('-').reverse().join('/')} · `}Loja online</p>
                {cv.catalog_destinations ? (
                  <>
                    {cv.catalog_destinations.same_approved ? (
                      <p>Shopping e listagens gratuitas: {fmtInt(cv.catalog_destinations.approved.shopping)} aprovados.</p>
                    ) : (
                      <>
                        <p>Shopping: {fmtInt(cv.catalog_destinations.approved.shopping)} aprovados.</p>
                        <p>Listagens gratuitas: {fmtInt(cv.catalog_destinations.approved.free_listings)} aprovados.</p>
                      </>
                    )}
                    {cv.catalog_destinations.retail_rejected > 0 && (
                      <p>{fmtInt(cv.catalog_destinations.retail_rejected)} produtos com reprovação no Shopping ou nas listagens gratuitas.</p>
                    )}
                    {cv.catalog_destinations.ads_only_restricted > 0 && (
                      <p>
                        {fmtInt(cv.catalog_destinations.ads_only_restricted)} produtos têm restrição apenas em destinos de anúncios
                        {isEnutri ? ' (principalmente Demand Gen/Display, com restrições relacionadas à política de saúde do Google)' : ''}.
                        {cv.catalog_destinations.includes_video ? ' O detalhamento inclui anúncios em vídeo.' : ''}
                        {' '}Esses produtos seguem aprovados no Shopping e nas listagens gratuitas. A restrição é do anúncio, sem bloqueio direto da presença nas IAs.
                      </p>
                    )}
                  </>
                ) : <p>Status por destino sem dados neste retrato.</p>}
                {!isEnutri && report.feed_by_channel.online.missing_gtin != null && (
                  <p>{fmtInt(report.feed_by_channel.online.missing_gtin)} itens online sem código de barras registrado.</p>
                )}
                {report.feed_by_channel.local?.products_blocked_or_pending != null && (
                  <p>Loja física: {fmtInt(report.feed_by_channel.local.products_blocked_or_pending)} pendentes ou bloqueados.</p>
                )}
              </section>
            )}

            {/* Competitors split: Competitor stores vs Cited brands */}
            {(cv.competitors_split.competitor_stores.length > 0 ||
              cv.competitors_split.cited_brands.length > 0 ||
              Boolean(cv.competitors_split.editorial_sources?.length || cv.competitors_split.marketplaces?.length)) && (
              <section className="space-y-3">
                <h2 className="text-sm font-semibold text-white">
                  {isClinic ? 'Fontes e clínicas mais citadas nas respostas' : 'Quem aparece no lugar'}
                </h2>
                <div className={`grid grid-cols-1 ${isClinic ? '' : 'md:grid-cols-2'} gap-3`}>
                  <div className="bg-[#0f1117] border border-[#23293a] rounded-xl p-4 space-y-2.5">
                    <div className="flex items-center gap-2 text-xs font-semibold text-indigo-300">
                      <Store size={14} />
                      <span>{isClinic ? 'Clínicas e portais citados' : 'Lojas concorrentes'}</span>
                    </div>
                    {cv.competitors_split.competitor_stores.length === 0 ? (
                      <p className="text-xs text-slate-500">Nenhuma loja concorrente destacada nesta rodada.</p>
                    ) : (
                      <ul className="space-y-1.5 text-xs">
                        {cv.competitors_split.competitor_stores.map((s) => (
                          <li key={s.domain} className="flex items-center justify-between text-slate-200">
                            <span>{s.name}</span>
                            <span className="text-slate-400">{s.mentions} citações</span>
                          </li>
                        ))}
                      </ul>
                    )}
                  </div>

                  {!isClinic && (
                    <div className="bg-[#0f1117] border border-[#23293a] rounded-xl p-4 space-y-2.5">
                      <div className="flex items-center gap-2 text-xs font-semibold text-sky-300">
                        <Tag size={14} />
                        <span>Marcas citadas (fabricantes)</span>
                      </div>
                      {cv.competitors_split.cited_brands.length === 0 ? (
                        <p className="text-xs text-slate-500">Nenhuma marca fabricante citada separadamente.</p>
                      ) : (
                        <ul className="space-y-1.5 text-xs">
                          {cv.competitors_split.cited_brands.map((b) => (
                            <li key={b.domain} className="flex items-center justify-between text-slate-200">
                              <span>{b.name}</span>
                              <span className="text-slate-400">{b.mentions} citações</span>
                            </li>
                          ))}
                        </ul>
                      )}
                    </div>
                  )}
                </div>
                {!!cv.competitors_split.marketplaces?.length && (
                  <p className="text-[11px] text-slate-400">Marketplaces: {cv.competitors_split.marketplaces.map((e) => `${e.name} (${e.mentions})`).join(', ')}.</p>
                )}
                {(cv.competitors_split.editorial_sources?.length ?? 0) > 0 && (
                  <p className="text-[11px] text-slate-400">
                    Outras fontes citadas:{' '}
                    {cv.competitors_split.editorial_sources!
                      .map((e) => `${e.name} (${e.mentions} citações)`)
                      .join(', ')}
                    .
                  </p>
                )}
              </section>
            )}
          </article>

          {/* PÁGINA 2 — O QUE FAZER */}
          <article className="bg-[#151b27] border border-[#2a2f3e] rounded-2xl p-7 space-y-6">
            <header className="border-b border-[#2a2f3e] pb-4 flex items-end justify-between">
              <div>
                <p className="text-[11px] uppercase tracking-widest text-indigo-400 font-semibold">
                  {clientName} · Plano de Ação
                </p>
                <h2 className="text-xl font-bold text-white mt-1">O que fazer agora</h2>
              </div>
            </header>

            {report.client_plan && <PresencePlanReport plan={report.client_plan} />}

            <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
              {/* Equipe do Cliente */}
              <section className="bg-[#0f1117] border border-[#23293a] rounded-xl p-5 space-y-3">
                <div className="flex items-center gap-2 text-sm font-semibold text-white">
                  <Wrench size={15} className="text-amber-400" />
                  <h3>{cv.action_plan.client_team_title}</h3>
                </div>
                {cv.action_plan.client_team_items.length === 0 ? (
                  <p className="text-xs text-slate-400">Nenhuma ação pendente para a equipe técnica do cliente nesta rodada.</p>
                ) : (
                  <ul className="space-y-3">
                    {cv.action_plan.client_team_items.map((item, idx) => (
                      <li key={idx} className="border-l-2 border-amber-400/60 pl-3 space-y-1">
                        <p className="text-sm font-medium text-white">{item.title}</p>
                        <p className="text-xs text-slate-300 leading-relaxed">{item.why}</p>
                      </li>
                    ))}
                  </ul>
                )}
              </section>

              {/* NoroLabs */}
              <section className="bg-[#0f1117] border border-[#23293a] rounded-xl p-5 space-y-3">
                <div className="flex items-center gap-2 text-sm font-semibold text-white">
                  <Users size={15} className="text-indigo-400" />
                  <h3>{cv.action_plan.norolabs_team_title}</h3>
                </div>
                {cv.action_plan.norolabs_team_items.length === 0 ? (
                  <p className="text-xs text-slate-400">Nenhuma ação pendente para a NoroLabs nesta rodada.</p>
                ) : (
                  <ul className="space-y-3">
                    {cv.action_plan.norolabs_team_items.map((item, idx) => (
                      <li key={idx} className="border-l-2 border-indigo-400/60 pl-3 space-y-1">
                        <p className="text-sm font-medium text-white">
                          {item.title}
                          {item.regulatory_review && (
                            <span className="ml-2 text-[10px] px-1.5 py-0.5 rounded bg-sky-500/15 text-sky-300">
                              Revisão médica
                            </span>
                          )}
                        </p>
                        <p className="text-xs text-slate-300 leading-relaxed">{item.why}</p>
                        {!!item.urls?.length && (
                          <ul className="space-y-1 text-xs">
                            {item.urls.map((url) => <li key={url}><a href={url} className="break-all underline">{url}</a></li>)}
                          </ul>
                        )}
                      </li>
                    ))}
                  </ul>
                )}
              </section>
            </div>

            {/* Próximos passos e medição */}
            <section className="bg-indigo-500/10 border border-indigo-500/25 rounded-xl p-5 flex items-start gap-3">
              <CalendarClock size={18} className="text-indigo-400 shrink-0 mt-0.5" />
              <div className="space-y-1">
                <h3 className="text-sm font-semibold text-white">Próximos passos e medição</h3>
                <p className="text-xs text-slate-200 leading-relaxed">{cv.next_steps}</p>
              </div>
            </section>

            {/* Como medimos (plain language) */}
            <footer className="border-t border-[#2a2f3e] pt-4 text-xs text-slate-400 flex items-start gap-2.5">
              <Info size={15} className="text-indigo-400 shrink-0 mt-0.5" />
              <div className="space-y-1">
                <p className="font-semibold text-slate-300">Como fizemos este levantamento</p>
                <p className="leading-relaxed">{cv.methodology_plain}</p>
              </div>
            </footer>
          </article>
        </div>
      ) : (
        /* ================================================================= */
        /* VIEW 2: ANEXO TÉCNICO (FULL TECHNICAL DIAGNOSTIC DETAIL)          */
        /* ================================================================= */
        <article className="bg-[#151b27] border border-[#2a2f3e] rounded-2xl p-7 space-y-6">
          <header className="border-b border-[#2a2f3e] pb-5 flex flex-col sm:flex-row sm:items-end sm:justify-between gap-4">
            <div>
              <p className="text-[11px] uppercase tracking-widest text-indigo-400 font-semibold flex items-center gap-1.5">
                <FileText size={13} />
                NoroLabs · Anexo Técnico AI Presence
              </p>
              <h1 className="text-2xl font-bold text-white mt-1">{clientName}</h1>
              <p className="text-xs text-slate-400 mt-1">
                Domínio: {report.client.domain || '—'} · Vertical:{' '}
                {isClinic ? 'Clínica (CFM)' : 'E-commerce'}
                {report.audit?.baseline_period_start
                  ? ` · Linha de base: ${report.audit.baseline_period_start} a ${report.audit.baseline_period_end}`
                  : ''}
              </p>
            </div>
            {report.audit && (
              <div className="text-right">
                <p className="text-[11px] uppercase text-slate-400">
                  Presença nas IAs · média do período
                </p>
                <p className="text-3xl font-bold text-white">
                  {report.ai_visibility.appearance_period ? fmtPct(report.ai_visibility.non_brand_appearance_rate) : '—'}
                </p>
                {report.ai_visibility.appearance_period && (
                  <p className="text-[11px] text-slate-400">
                    {report.ai_visibility.appearance_period.rounds.length} coleta(s) ·{' '}
                    {fmtPct(report.ai_visibility.appearance_period.minimum)} a {fmtPct(report.ai_visibility.appearance_period.maximum)}
                  </p>
                )}
                <p className="text-[11px] text-slate-400">
                  Diagnóstico técnico {fmtScore(report.audit.score_total)}/100 · Cobertura {fmtPct(report.audit.audit_coverage, 0)}
                </p>
              </div>
            )}
          </header>

          {report.provisional_notice && (
            <div className="bg-amber-500/10 border border-amber-500/35 rounded-lg p-3.5 text-xs text-amber-200 flex items-start gap-2.5">
              <AlertTriangle size={16} className="text-amber-400 shrink-0 mt-0.5" />
              <span>{report.provisional_notice}</span>
            </div>
          )}

          {report.cfm_notice && (
            <div className="bg-sky-500/10 border border-sky-500/30 rounded-lg p-3.5 text-xs text-sky-200 flex items-start gap-2.5">
              <ShieldAlert size={16} className="text-sky-400 shrink-0 mt-0.5" />
              <span>{report.cfm_notice}</span>
            </div>
          )}

          {/* Presence -> Revenue (AI only in funnel) */}
          {report.presence_to_revenue && (
            <section className="space-y-2.5">
              <h2 className="text-sm font-semibold text-white">
                1. Presença nas IAs → Tráfego e Receita ({report.presence_to_revenue.window_days} dias)
              </h2>
              <div className="grid grid-cols-1 sm:grid-cols-3 gap-3 text-xs">
                <div className="bg-[#0f1117] border border-[#23293a] rounded-lg p-3">
                  <p className="text-slate-500">IAs (sem marca)</p>
                  <p className="text-base font-bold text-white mt-1">
                    {report.ai_visibility.available
                      ? fmtPct(report.ai_visibility.non_brand_appearance_rate)
                      : 'Sem dado'}
                  </p>
                </div>
                <div className="bg-[#0f1117] border border-[#23293a] rounded-lg p-3">
                  <p className="text-slate-500">Sessões IA (GA4 · só IAs)</p>
                  <p className="text-base font-bold text-white mt-1">
                    {report.presence_to_revenue.ai_traffic_available
                      ? fmtInt(report.presence_to_revenue.ai_sessions)
                      : 'Sem dado'}
                  </p>
                  {report.presence_to_revenue.ai_traffic_available && (
                    <p className="text-[10px] text-slate-500 mt-0.5">
                      {fmtInt(report.presence_to_revenue.ai_conversions)} conv. · atribuição de sessão
                    </p>
                  )}
                </div>
                <div className="bg-[#0f1117] border border-[#23293a] rounded-lg p-3">
                  <p className="text-slate-500">Receita · Atrib. Sessão IA</p>
                  <p className="text-base font-bold text-emerald-400 mt-1">
                    {report.presence_to_revenue.ai_traffic_available
                      ? fmtBRL(report.presence_to_revenue.ai_revenue)
                      : 'Sem dado'}
                  </p>
                  {report.presence_to_revenue.ai_traffic_available && (
                    <p className="text-[10px] text-slate-500 mt-0.5">
                      GA4 ({report.presence_to_revenue.window_days}d) · não é causalidade
                    </p>
                  )}
                </div>
              </div>
            </section>
          )}

          {/* Quick wins */}
          <section className="space-y-2.5">
            <h2 className="text-sm font-semibold text-white">2. Findings Técnicos Priorizados</h2>
            {report.quick_wins.length === 0 ? (
              <p className="text-xs text-slate-400">Nenhum item prioritário aberto.</p>
            ) : (
              <ol className="space-y-2.5">
                {report.quick_wins.map((qw, idx) => (
                  <li
                    key={qw.id}
                    className="bg-[#0f1117] border border-[#23293a] rounded-lg p-3.5 text-xs space-y-1"
                  >
                    <div className="flex items-center gap-2">
                      <span className="font-bold text-indigo-400">#{idx + 1}</span>
                      <span className="px-1.5 py-0.5 rounded bg-orange-500/15 text-orange-300 font-semibold text-[10px]">
                        {qw.severity}
                      </span>
                      {qw.regulatory_review && (
                        <span className="px-1.5 py-0.5 rounded bg-sky-500/15 text-sky-300 font-semibold text-[10px]">
                          Revisão CFM
                        </span>
                      )}
                      <span className="text-slate-500">{qw.owner}</span>
                    </div>
                    <p className="text-sm font-medium text-white">{qw.summary}</p>
                    {qw.recommendation && <p className="text-slate-300 leading-relaxed">{qw.recommendation}</p>}
                  </li>
                ))}
              </ol>
            )}
          </section>

          {/* AI Visibility */}
          <section className="space-y-2.5">
            <h2 className="text-sm font-semibold text-white">
              3. Visibilidade nas IAs (por Intenção e Superfície)
            </h2>
            {!report.ai_visibility.available ? (
              <p className="text-xs text-slate-400">Sem coleta de visibilidade nas IAs.</p>
            ) : (
              <div className="space-y-3 text-xs">
                <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
                  <div className="bg-[#0f1117] border border-[#23293a] rounded-lg p-3">
                    <p className="text-slate-400">Categoria (entra na nota)</p>
                    <p className="text-lg font-bold text-white mt-0.5">
                      {fmtPct(report.ai_visibility.by_intent?.categoria?.appearance_rate)}
                    </p>
                    <p className="text-slate-500">
                      SoV {fmtPct(report.ai_visibility.by_intent?.categoria?.share_of_voice)}
                    </p>
                  </div>
                  {report.ai_visibility.allow_promotional_comparison ? (
                    <div className="bg-[#0f1117] border border-[#23293a] rounded-lg p-3">
                      <p className="text-slate-400">Comparação (entra na nota)</p>
                      <p className="text-lg font-bold text-white mt-0.5">
                        {fmtPct(report.ai_visibility.by_intent?.comparacao?.appearance_rate)}
                      </p>
                      <p className="text-slate-500">
                        SoV {fmtPct(report.ai_visibility.by_intent?.comparacao?.share_of_voice)}
                      </p>
                    </div>
                  ) : (
                    <div className="bg-[#0f1117] border border-sky-500/20 rounded-lg p-3">
                      <p className="text-sky-300">Comparação (CFM)</p>
                      <p className="text-slate-400 mt-1">Omitido para clínica (sem comparativo promocional).</p>
                    </div>
                  )}
                  <div className="bg-[#0f1117] border border-[#23293a] rounded-lg p-3">
                    <p className="text-slate-400">Marca (informativo · fora da nota)</p>
                    <p className="text-lg font-bold text-slate-200 mt-0.5">
                      {fmtPct(report.ai_visibility.brand_presence_info?.appearance_rate)}
                    </p>
                    <p className="text-slate-500">
                      {report.ai_visibility.brand_presence_info?.mentioned ?? 0}/
                      {report.ai_visibility.brand_presence_info?.total ?? 0} respostas
                    </p>
                  </div>
                </div>

                <div className="grid grid-cols-2 sm:grid-cols-4 gap-2">
                  {Object.entries(report.ai_visibility.by_platform ?? {}).map(([plat, m]) => (
                    <div key={plat} className="bg-[#0f1117] border border-[#23293a] rounded-lg p-2.5">
                      <p className="text-slate-400">{PLATFORM_LABELS[plat] || plat}</p>
                      <p className="text-sm font-bold text-white mt-0.5">
                        {fmtPct(m.non_brand_appearance_rate)}
                      </p>
                      <p className="text-[11px] text-slate-500">
                        {m.non_brand_mentioned ?? 0}/{m.non_brand_total ?? 0} · SoV{' '}
                        {fmtPct(m.non_brand_share_of_voice)}
                      </p>
                    </div>
                  ))}
                </div>
              </div>
            )}
          </section>

          {/* Source Map in Technical Annex */}
          {report.source_map && report.source_map.available && (
            <section className="space-y-3">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex flex-wrap items-center gap-2">
                  <h2 className="text-sm font-semibold text-white">
                    3b. Mapa de Fontes Citadas (Perguntas Sem Marca em que o Cliente Não Apareceu)
                  </h2>
                  <span className="px-2 py-0.5 rounded-full text-[11px] font-semibold bg-indigo-500/15 text-indigo-200 border border-indigo-500/35">
                    Amostra: {report.source_map.summary.missed_with_sources}/
                    {report.source_map.summary.missed_non_brand_total} respostas sem marca com URL
                  </span>
                </div>
                <span className="text-[11px] text-slate-400">
                  {report.source_map.summary.unique_domains} domínios · {report.source_map.summary.total_url_citations}{' '}
                  URLs citadas
                  {report.source_map.summary.missed_without_sources > 0
                    ? ` (${report.source_map.summary.missed_without_sources} sem URL)`
                    : ''}
                </span>
              </div>

              <div className="grid grid-cols-2 sm:grid-cols-5 gap-2 text-xs">
                {report.source_map.by_category.map((cat) => (
                  <div key={cat.key} className="bg-[#0f1117] border border-[#23293a] rounded-lg p-2.5">
                    <p className="text-slate-400 text-[11px]">{cat.label}</p>
                    <p className="text-sm font-bold text-white mt-0.5">{cat.unique_domains} domínios</p>
                    <p className="text-[11px] text-slate-500">{cat.responses_cited} citações</p>
                  </div>
                ))}
              </div>

              {report.source_map.domains.length > 0 && (
                <div className="overflow-x-auto">
                  <table className="w-full text-left border-collapse text-xs">
                    <thead>
                      <tr className="border-b border-[#2a2f3e] text-slate-400">
                        <th className="py-1.5 pr-3 font-medium">Domínio</th>
                        <th className="py-1.5 px-3 font-medium">Categoria</th>
                        <th className="py-1.5 px-3 font-medium text-right">
                          Respostas (amostra {report.source_map.summary.missed_with_sources}/
                          {report.source_map.summary.missed_non_brand_total}) · URLs
                        </th>
                        <th className="py-1.5 px-3 font-medium">IAs</th>
                        <th className="py-1.5 pl-3 font-medium">Tipo de pergunta</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-[#1e2433]">
                      {report.source_map.domains.slice(0, 20).map((d) => (
                        <tr key={d.domain} className="text-slate-300">
                          <td className="py-1.5 pr-3">
                            <span className="text-white font-medium">{d.display_name}</span>{' '}
                            <span className="text-[11px] text-slate-500 font-mono">({d.domain})</span>
                          </td>
                          <td className="py-1.5 px-3">{d.category_label}</td>
                          <td className="py-1.5 px-3 text-right font-mono">
                            {d.responses_cited}/{report.source_map!.summary.missed_with_sources} ({d.url_citations} URLs)
                          </td>
                          <td className="py-1.5 px-3">{d.platform_labels.join(', ')}</td>
                          <td className="py-1.5 pl-3">{d.question_type_labels.join(', ')}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </section>
          )}

          {/* Feed by channel */}
          {!isClinic && report.feed_by_channel && (
            <section className="space-y-2.5">
              <h2 className="text-sm font-semibold text-white">
                4. Saúde do Feed por Canal (Online vs. Local)
              </h2>
              {!report.feed_by_channel.available ? (
                <p className="text-xs text-slate-400">
                  {report.feed_by_channel.reason || 'Merchant Center não conectado.'}
                </p>
              ) : (
                <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 text-xs">
                  {report.feed_by_channel.online && (
                    <div className="bg-[#0f1117] border border-[#23293a] rounded-lg p-3.5 space-y-1">
                      <p className="font-semibold text-indigo-300">Canal Online · Status por destino</p>
                      {cv?.catalog_destinations ? (
                        <p className="text-slate-300">
                          Shopping: {fmtInt(cv.catalog_destinations.approved.shopping)} aprovados ·{' '}
                          Listagens gratuitas: {fmtInt(cv.catalog_destinations.approved.free_listings)} aprovados ·{' '}
                          {fmtInt(cv.catalog_destinations.retail_rejected)} com reprovação nesses destinos ·{' '}
                          {fmtInt(cv.catalog_destinations.ads_only_restricted)} com restrição apenas em outros anúncios.
                        </p>
                      ) : <p>Status por destino sem dados neste retrato.</p>}
                      <p className="text-slate-400">
                        Sem GTIN: {fmtPct(report.feed_by_channel.online.missing_gtin_pct)} (
                        {fmtInt(report.feed_by_channel.online.missing_gtin)} SKUs) · Custom labels:{' '}
                        {fmtPct(report.feed_by_channel.online.custom_labels_pct)}
                      </p>
                    </div>
                  )}
                  {report.feed_by_channel.local && (
                    <div className="bg-[#0f1117] border border-amber-500/25 rounded-lg p-3.5 space-y-1">
                      <p className="font-semibold text-amber-300">Canal Local (Inventário de Loja)</p>
                      <p className="text-slate-300">
                        {fmtInt(report.feed_by_channel.local.products_blocked_or_pending)} /{' '}
                        {fmtInt(report.feed_by_channel.local.total_products)} bloqueados/pendentes
                      </p>
                      <p className="text-slate-400">
                        Causa raiz: {report.feed_by_channel.local.root_cause} · Sem GTIN:{' '}
                        {fmtPct(report.feed_by_channel.local.missing_gtin_pct)}
                      </p>
                    </div>
                  )}
                </div>
              )}
            </section>
          )}

          {/* Access gaps */}
          {report.unknown_gaps.length > 0 && (
            <section className="space-y-2">
              <h2 className="text-sm font-semibold text-white">
                Lacunas de Acesso (Checks sem dado — UNKNOWN)
              </h2>
              <ul className="space-y-1 text-xs text-slate-400 list-disc pl-5">
                {report.unknown_gaps.map((g) => (
                  <li key={g.check_id}>
                    <code className="text-slate-300">{g.check_id}</code> ({g.area}): {g.reason}
                  </li>
                ))}
              </ul>
            </section>
          )}

          {/* Technical Methodology note */}
          <footer className="border-t border-[#2a2f3e] pt-4 text-xs text-slate-400 flex items-start gap-2.5">
            <Info size={15} className="text-indigo-400 shrink-0 mt-0.5" />
            <div>
              <p className="font-semibold text-slate-300">Nota Técnica de Metodologia</p>
              <p className="mt-0.5 leading-relaxed">{report.methodology_note}</p>
            </div>
          </footer>
        </article>
      )}
    </div>
  )
}
