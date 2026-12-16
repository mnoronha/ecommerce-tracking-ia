'use client'

import { PresencePlanTabs, type PresenceClientPlan } from '@/components/ai-presence-client-plan'

import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import Link from 'next/link'
import { useParams } from 'next/navigation'
import {
  AlertTriangle,
  ArrowRight,
  Bot,
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  Download,
  ExternalLink,
  FileSpreadsheet,
  FileText,
  Filter,
  Globe,
  HelpCircle,
  Info,
  Loader2,
  Play,
  RefreshCw,
  ShieldAlert,
  Sparkles,
  Store,
  TrendingUp,
  XCircle,
} from 'lucide-react'

interface AreaCard {
  key: string
  label: string
  score: number | null
  state: 'good' | 'attention' | 'critical' | 'insufficient_data' | 'not_applicable'
  status_label: string
  applicable_checks: number
  pass_count: number
  warn_count: number
  fail_count: number
  unknown_count: number
}

interface CompetitorItem {
  domain: string
  display_name?: string
  mentions: number
  category?: string
  category_label?: string
}

interface IntentMetrics {
  total?: number
  mentioned?: number
  appearance_rate?: number | null
  share_of_voice?: number | null
  competitor_mentions?: number
  top_competitors?: CompetitorItem[]
}

interface PlatformMetrics {
  total?: number
  mentioned?: number
  appearance_rate?: number | null
  share_of_voice?: number | null
  non_brand_total?: number
  non_brand_mentioned?: number
  non_brand_appearance_rate?: number | null
  non_brand_share_of_voice?: number | null
  top_competitors?: CompetitorItem[]
}

interface AiVisibilityBlock {
  available: boolean
  status: string
  reason?: string
  scoring_scope?: string
  thresholds?: { pass_min: number; warn_min: number }
  non_brand_valid_responses?: number | null
  appearance_period?: { minimum: number; maximum: number; rounds: unknown[] } | null
  non_brand_mentioned_count?: number | null
  non_brand_appearance_rate?: number | null
  non_brand_share_of_voice?: number | null
  non_brand_top_competitors?: CompetitorItem[]
  brand_presence_info?: IntentMetrics | null
  by_intent?: Record<string, IntentMetrics>
  by_platform?: Record<string, PlatformMetrics>
  cfm_regulated: boolean
  allow_promotional_comparison: boolean
  methodology_note: string
}

interface FeedChannelOnline {
  total_products: number | null
  approved_only: number | null
  disapproved_products: number | null
  products_with_errors: number | null
  error_rate: number | null
  missing_gtin: number | null
  missing_gtin_pct: number | null
  share_of_total_missing_gtin: number | null
  custom_labels_pct: number | null
  products_with_custom_labels: number | null
  top_error_codes: Record<string, number>
}

interface FeedChannelLocal {
  total_products: number | null
  approved_only: number | null
  pending_only: number | null
  products_with_errors: number | null
  products_blocked_or_pending: number | null
  error_rate: number | null
  root_cause: string
  top_error_codes: Record<string, number>
  missing_gtin: number | null
  missing_gtin_pct: number | null
  share_of_total_missing_gtin: number | null
  custom_labels_pct: number | null
  products_with_custom_labels: number | null
}

interface FeedByChannelBlock {
  available: boolean
  reason?: string
  snapshot_date?: string | null
  scoring_channel?: string
  overall_gtin?: {
    missing_gtin?: number
    total_products?: number
    missing_gtin_pct?: number
  } | null
  online: FeedChannelOnline | null
  local: FeedChannelLocal | null
}

interface PresenceToRevenueBlock {
  ai_traffic_available: boolean
  ai_traffic_reason: string | null
  window_days: number
  ai_sessions: number | null
  ai_conversions: number | null
  ai_revenue: number | null
  gsc_available: boolean
  gsc_reason: string | null
  gsc_latest_date: string | null
  gsc_impressions: number | null
  gsc_clicks: number | null
}

interface PresenceCheck {
  id: string
  check_id: string
  area: string
  status: string
  weight: number
  confidence: string | null
  sample_coverage: number | null
  reason: string | null
  evidence_snapshot: Record<string, unknown>
  fetched_at: string | null
}

interface PresenceFinding {
  id: string
  fingerprint: string
  lifecycle: string
  severity: 'CRITICAL' | 'HIGH' | 'MEDIUM' | 'LOW' | string
  confidence: string | null
  owner: string | null
  summary: string
  recommendation: string | null
  evidence: Record<string, unknown> | null
  regulatory_review: boolean
  regulatory_reviewed_at: string | null
  first_seen_at: string | null
  last_seen_at: string | null
  resolved_at: string | null
}

interface HistoryRow {
  month: string
  audit_id: string
  score_total: number | null
  score_ai: number | null
  score_google: number | null
  score_seo: number | null
  score_local: number | null
  score_measurement: number | null
  audit_coverage: number | null
  confidence: string | null
  score_is_provisional: boolean
  finished_at: string | null
}

interface SourceMapCategorySummary {
  key: string
  label: string
  unique_domains: number
  responses_cited: number
  url_citations: number
}

interface SourceMapDomainEntry {
  domain: string
  display_name: string
  category: string
  category_label: string
  responses_cited: number
  url_citations: number
  platforms: string[]
  platform_labels: string[]
  question_types: string[]
  question_type_labels: string[]
  sample_urls: string[]
  prompts: string[]
}

interface SourceMapQuestionEntry {
  prompt: string
  question_type: string
  question_type_label: string
  platform: string
  platform_label: string
  has_sources: boolean
  cited_domains_count: number
  cited_domains: Array<{
    domain: string
    display_name: string
    category: string
    category_label: string
    urls: string[]
  }>
}

interface SourceMapBlock {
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
  by_category: SourceMapCategorySummary[]
  domains: SourceMapDomainEntry[]
  by_question: SourceMapQuestionEntry[]
}

interface PresenceLatestPayload {
  client_plan?: PresenceClientPlan | null
  client: {
    id: string
    pixel_id: string | null
    client_id: string | null
    name: string | null
    vertical: string
    domain: string | null
    ecommerce_platform: string | null
  }
  audit: {
    id: string
    vertical: string
    audit_type: string | null
    status: string
    score_total: number | null
    audit_coverage: number | null
    confidence: string | null
    score_is_provisional: boolean
    audit_version: string | null
    scoring_version: string | null
    checks_version: string | null
    baseline_period_start: string | null
    baseline_period_end: string | null
    started_at: string | null
    finished_at: string | null
  } | null
  areas: AreaCard[]
  checks: PresenceCheck[]
  findings: PresenceFinding[]
  findings_summary: {
    total: number
    by_severity: Record<string, number>
    cfm_count: number
  }
  ai_visibility: AiVisibilityBlock
  source_map?: SourceMapBlock | null
  feed_by_channel: FeedByChannelBlock | null
  presence_to_revenue: PresenceToRevenueBlock | null
  history: HistoryRow[]
  methodology_note: string
}

const PLATFORM_LABELS: Record<string, string> = {
  chatgpt: 'ChatGPT',
  gemini: 'Gemini',
  ai_mode: 'Google AI Mode',
  perplexity: 'Perplexity',
}

const CHECK_LABELS: Record<string, string> = {
  'geo.appearance': 'Presença nas IAs (consultas sem marca)',
  'geo.bing_indexing': 'Presença no índice do Bing',
  'geo.citable_content': 'Conteúdo citável',
  'feed.disapprovals': 'Aprovação e erros do feed (Merchant Center)',
  'feed.attributes': 'Atributos críticos do feed (GTIN / Marca)',
  'feed.custom_labels': 'Rótulos personalizados (custom_label_0..2)',
  'schema.product': 'Schema Product + Offer',
  'schema.local': 'Schema LocalBusiness / MedicalBusiness',
  'access.robots': 'Acesso de crawlers Google e IAs (robots.txt)',
  'perf.cwv': 'Core Web Vitals Mobile (PageSpeed)',
  'local.gbp_complete': 'Google Business Profile completo',
  'rep.reviews': 'Avaliações e reputação',
  'track.ai_sources': 'Tráfego e receita de IAs (GA4)',
  'search_console.health': 'Saúde do Search Console',
}

const OWNER_LABELS: Record<string, string> = {
  NOROLABS_MEDIA: 'NoroLabs Mídia',
  NOROLABS_SEO: 'NoroLabs SEO/GEO',
  ECOMMERCE_PLATFORM: 'Plataforma E-commerce',
  DEVELOPER: 'Desenvolvimento',
  CLIENT_CONTENT: 'Conteúdo / Cliente',
  CLIENT_OPS: 'Operação do Cliente',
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

function fmtBRL(v: number | null | undefined): string {
  if (v === null || v === undefined || Number.isNaN(Number(v))) return 'Sem dado'
  return Number(v).toLocaleString('pt-BR', { style: 'currency', currency: 'BRL' })
}

function fmtDate(iso: string | null | undefined): string {
  if (!iso) return '—'
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return iso
  return d.toLocaleDateString('pt-BR', {
    day: '2-digit',
    month: '2-digit',
    year: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
  })
}

function fmtShortDate(iso: string | null | undefined): string {
  if (!iso) return '—'
  const parts = iso.slice(0, 10).split('-')
  if (parts.length !== 3) return iso
  return `${parts[2]}/${parts[1]}/${parts[0]}`
}

function scoreColorClass(score: number | null): string {
  if (score === null) return 'text-slate-400'
  if (score >= 70) return 'text-emerald-400'
  if (score >= 40) return 'text-amber-400'
  return 'text-rose-400'
}

function severityBadgeClass(sev: string): string {
  switch (sev) {
    case 'CRITICAL':
      return 'bg-rose-500/20 text-rose-300 border border-rose-500/40'
    case 'HIGH':
      return 'bg-orange-500/20 text-orange-300 border border-orange-500/40'
    case 'MEDIUM':
      return 'bg-amber-500/15 text-amber-300 border border-amber-500/35'
    default:
      return 'bg-sky-500/15 text-sky-300 border border-sky-500/35'
  }
}

function checkStatusBadge(status: string) {
  switch (status) {
    case 'PASS':
      return {
        label: 'PASS',
        cls: 'bg-emerald-500/15 text-emerald-300 border border-emerald-500/30',
        icon: CheckCircle2,
      }
    case 'WARN':
      return {
        label: 'WARN',
        cls: 'bg-amber-500/15 text-amber-300 border border-amber-500/30',
        icon: AlertTriangle,
      }
    case 'FAIL':
      return {
        label: 'FAIL',
        cls: 'bg-rose-500/15 text-rose-300 border border-rose-500/30',
        icon: XCircle,
      }
    case 'UNKNOWN':
      return {
        label: 'Sem dado (UNKNOWN)',
        cls: 'bg-slate-700/60 text-slate-300 border border-slate-600/60',
        icon: HelpCircle,
      }
    case 'NOT_APPLICABLE':
      return {
        label: 'Não se aplica',
        cls: 'bg-slate-800/80 text-slate-500 border border-slate-700/50',
        icon: Info,
      }
    default:
      return {
        label: status,
        cls: 'bg-slate-700/60 text-slate-300 border border-slate-600/60',
        icon: HelpCircle,
      }
  }
}

export default function AiPresencePage() {
  const params = useParams()
  const clientId = params.clientId as string
  return <AiPresenceWorkspace key={clientId} clientId={clientId} />
}

function AiPresenceWorkspace({ clientId }: { clientId: string }) {
  const [data, setData] = useState<PresenceLatestPayload | null>(null)
  const request = useRef<AbortController | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const [runningAudit, setRunningAudit] = useState(false)
  const [runError, setRunError] = useState<string | null>(null)
  const [exportingKey, setExportingKey] = useState<string | null>(null)
  const [exportError, setExportError] = useState<string | null>(null)

  const [includeResolved, setIncludeResolved] = useState(false)
  const [severityFilter, setSeverityFilter] = useState<string>('ALL')
  const [ownerFilter, setOwnerFilter] = useState<string>('ALL')
  const [expandedFinding, setExpandedFinding] = useState<string | null>(null)
  const [sourceCatFilter, setSourceCatFilter] = useState<string>('ALL')
  const [showSourceQuestions, setShowSourceQuestions] = useState(false)

  const load = useCallback(async () => {
    request.current?.abort()
    const controller = new AbortController()
    request.current = controller
    setLoading(true)
    setError(null)
    try {
      const qs = includeResolved ? '?include_resolved=true' : ''
      const res = await fetch(`/api/client-proxy/presence/${encodeURIComponent(clientId)}/latest${qs}`, {
        cache: 'no-store',
        signal: controller.signal,
      })
      if (!res.ok) {
        const body = await res.json().catch(() => ({}))
        throw new Error(body?.detail || `Erro HTTP ${res.status}`)
      }
      const json: PresenceLatestPayload = await res.json()
      if (!controller.signal.aborted) setData(json)
    } catch (e) {
      if (!controller.signal.aborted) setError(e instanceof Error ? e.message : 'Falha ao carregar diagnóstico AI Presence.')
    } finally {
      if (!controller.signal.aborted) setLoading(false)
    }
  }, [clientId, includeResolved])

  useEffect(() => {
    void load()
    return () => request.current?.abort()
  }, [load])

  const handleDownloadExport = async (
    format: 'xlsx' | 'csv',
    dataset: 'all' | 'missing_gtin' | 'merchant_errors' | 'schema_invalid',
  ) => {
    const key = `${format}:${dataset}`
    setExportingKey(key)
    setExportError(null)
    try {
      const qs = new URLSearchParams({ format, dataset }).toString()
      const res = await fetch(`/api/client-proxy/presence/${clientId}/export?${qs}`, {
        cache: 'no-store',
      })
      if (!res.ok) {
        const body = await res.json().catch(() => ({}))
        throw new Error(body?.detail || body?.error || `Falha ao exportar (HTTP ${res.status})`)
      }
      const blob = await res.blob()
      const disp = res.headers.get('content-disposition') || ''
      const match = /filename="([^"]+)"/i.exec(disp)
      const filename = match?.[1] || `ai-presence-${clientId}-${dataset}.${format}`
      const url = window.URL.createObjectURL(blob)
      const a = document.createElement('a')
      a.href = url
      a.download = filename
      document.body.appendChild(a)
      a.click()
      a.remove()
      window.URL.revokeObjectURL(url)
    } catch (e) {
      setExportError(e instanceof Error ? e.message : 'Erro ao gerar arquivo de exportação.')
    } finally {
      setExportingKey(null)
    }
  }

  const handleRunAudit = async () => {
    setRunningAudit(true)
    setRunError(null)
    try {
      const res = await fetch(`/api/client-proxy/presence/${clientId}/audits/run`, {
        method: 'POST',
      })
      if (!res.ok) {
        const body = await res.json().catch(() => ({}))
        throw new Error(body?.detail || `Falha ao rodar auditoria (HTTP ${res.status})`)
      }
      await load()
    } catch (e) {
      setRunError(e instanceof Error ? e.message : 'Erro ao executar diagnóstico.')
    } finally {
      setRunningAudit(false)
    }
  }

  const owners = useMemo(() => {
    const set = new Set<string>()
    for (const f of data?.findings ?? []) {
      if (f.owner) set.add(f.owner)
    }
    return Array.from(set).sort()
  }, [data])

  const filteredFindings = useMemo(() => {
    return (data?.findings ?? []).filter((f) => {
      if (severityFilter !== 'ALL' && f.severity !== severityFilter) return false
      if (ownerFilter !== 'ALL' && f.owner !== ownerFilter) return false
      return true
    })
  }, [data, severityFilter, ownerFilter])

  const unknownChecks = useMemo(
    () => (data?.checks ?? []).filter((c) => c.status === 'UNKNOWN'),
    [data]
  )

  if (loading) {
    return (
      <div className="flex flex-col items-center justify-center py-28 gap-3 text-slate-400">
        <Loader2 size={28} className="animate-spin text-indigo-400" />
        <p className="text-sm">Carregando diagnóstico AI Presence...</p>
      </div>
    )
  }

  if (error || !data) {
    return (
      <div className="max-w-3xl mx-auto p-8">
        <div className="bg-rose-500/10 border border-rose-500/30 rounded-xl p-6 space-y-3">
          <div className="flex items-center gap-2 text-rose-300 font-semibold">
            <XCircle size={18} />
            <span>Erro ao carregar AI Presence</span>
          </div>
          <p className="text-sm text-slate-300">{error || 'Resposta vazia do servidor.'}</p>
          <button
            type="button"
            onClick={load}
            className="inline-flex items-center gap-2 px-4 py-2 rounded-lg bg-indigo-600 hover:bg-indigo-500 text-white text-sm font-medium"
          >
            <RefreshCw size={14} />
            Tentar novamente
          </button>
        </div>
      </div>
    )
  }

  const { client, audit, areas, ai_visibility: aiVis, source_map: sourceMap, feed_by_channel: feed, presence_to_revenue: p2r } = data
  const isClinic = client.vertical === 'clinica'
  const filteredSourceDomains = (sourceMap?.domains ?? []).filter(
    (d) => sourceCatFilter === 'ALL' || d.category === sourceCatFilter,
  )

  const schemaCheck = data.checks.find((c) => c.check_id === 'schema.product')
  const schemaEv = (schemaCheck?.evidence_snapshot ?? {}) as {
    sampled_count?: number
    valid_count?: number
    invalid_urls?: string[]
  }
  const schemaInvalidCount = Array.isArray(schemaEv.invalid_urls) ? schemaEv.invalid_urls.length : 0
  const schemaSampledCount =
    typeof schemaEv.sampled_count === 'number' ? schemaEv.sampled_count : schemaInvalidCount
  const schemaValidCount =
    typeof schemaEv.valid_count === 'number'
      ? schemaEv.valid_count
      : Math.max(0, schemaSampledCount - schemaInvalidCount)

  return (
    <div className="max-w-7xl mx-auto px-6 py-6 space-y-6">
      {/* Header */}
      <div className="flex flex-col lg:flex-row lg:items-start lg:justify-between gap-4">
        <div className="space-y-1.5">
          <div className="flex flex-wrap items-center gap-2">
            <Sparkles size={18} className="text-indigo-400" />
            <h1 className="text-xl font-bold text-white">AI Presence</h1>
            <span className="px-2 py-0.5 rounded-full text-[11px] font-medium bg-indigo-500/15 text-indigo-300 border border-indigo-500/30">
              {isClinic ? 'Vertical Clínica' : 'Vertical E-commerce'}
            </span>
            {isClinic && (
              <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[11px] font-medium bg-amber-500/15 text-amber-300 border border-amber-500/35">
                <ShieldAlert size={12} />
                Regulação CFM · Sem comparativo promocional
              </span>
            )}
            {audit?.score_is_provisional && (
              <span className="inline-flex items-center gap-1 px-2.5 py-0.5 rounded-full text-[11px] font-semibold bg-amber-500/20 text-amber-300 border border-amber-500/45">
                <AlertTriangle size={12} />
                Score Provisório (cobertura &lt; 60%)
              </span>
            )}
          </div>
          <p className="text-sm text-slate-400">
            {client.name || clientId}
            {client.domain ? ` · ${client.domain}` : ''}
            {audit?.finished_at ? ` · Último diagnóstico em ${fmtDate(audit.finished_at)}` : ''}
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <Link
            href={`/clients/${clientId}/ai-presence/report`}
            className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-lg bg-[#1a1f2e] hover:bg-[#242b3f] border border-[#2a2f3e] text-slate-200 text-xs font-medium transition-colors"
          >
            <FileText size={14} className="text-indigo-400" />
            Rascunho do Relatório
          </Link>
          <Link
            href={`/clients/${clientId}/ai-presence/pipeline`}
            className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-lg bg-[#1a1f2e] hover:bg-[#242b3f] border border-[#2a2f3e] text-slate-300 text-xs font-medium transition-colors"
          >
            Pipeline Técnico
          </Link>
          <button
            type="button"
            onClick={handleRunAudit}
            disabled={runningAudit}
            className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-lg bg-indigo-600 hover:bg-indigo-500 disabled:opacity-60 text-white text-xs font-medium transition-colors"
          >
            {runningAudit ? (
              <>
                <Loader2 size={14} className="animate-spin" />
                Rodando diagnóstico...
              </>
            ) : (
              <>
                <Play size={14} />
                Rodar diagnóstico
              </>
            )}
          </button>
        </div>
      </div>

      {data.client_plan && <PresencePlanTabs plan={data.client_plan} />}

      {runError && (
        <div className="bg-rose-500/10 border border-rose-500/30 rounded-xl px-4 py-3 text-xs text-rose-300 flex items-center gap-2">
          <XCircle size={15} />
          <span>{runError}</span>
        </div>
      )}

      {/* Agency-only Actionable Exports (CSV / XLSX, zero PII) */}
      {audit && !isClinic && (
        <div className="bg-[#151b27] border border-[#2a2f3e] rounded-xl p-4 space-y-3">
          <div className="flex flex-col md:flex-row md:items-center md:justify-between gap-2">
            <div>
              <div className="flex items-center gap-2">
                <FileSpreadsheet size={15} className="text-emerald-400" />
                <h2 className="text-xs font-semibold uppercase tracking-wider text-slate-200">
                  Exportações Acionáveis (Somente Agência · Sem PII)
                </h2>
              </div>
              <p className="text-xs text-slate-400 mt-0.5">
                Listas prontas para a equipe do cliente: produtos online sem GTIN, erros/reprovações no Merchant Center e páginas sem Schema Product/Offer válido.
              </p>
            </div>
            <button
              type="button"
              disabled={exportingKey !== null}
              onClick={() => handleDownloadExport('xlsx', 'all')}
              className="inline-flex items-center justify-center gap-1.5 px-3.5 py-2 rounded-lg bg-emerald-600 hover:bg-emerald-500 disabled:opacity-60 text-white text-xs font-medium transition-colors shrink-0"
            >
              {exportingKey === 'xlsx:all' ? (
                <Loader2 size={14} className="animate-spin" />
              ) : (
                <Download size={14} />
              )}
              Pacote Completo (.xlsx · 3 abas)
            </button>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <button
              type="button"
              disabled={exportingKey !== null}
              onClick={() => handleDownloadExport('csv', 'missing_gtin')}
              className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-[#1a2232] hover:bg-[#232c40] border border-[#2a3347] disabled:opacity-60 text-slate-200 text-xs font-medium transition-colors"
            >
              {exportingKey === 'csv:missing_gtin' ? (
                <Loader2 size={13} className="animate-spin" />
              ) : (
                <Download size={13} className="text-amber-400" />
              )}
              Sem GTIN Online
              {feed?.online?.missing_gtin != null ? ` (${fmtInt(feed.online.missing_gtin)})` : ''} (.csv)
            </button>
            <button
              type="button"
              disabled={exportingKey !== null}
              onClick={() => handleDownloadExport('csv', 'merchant_errors')}
              className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-[#1a2232] hover:bg-[#232c40] border border-[#2a3347] disabled:opacity-60 text-slate-200 text-xs font-medium transition-colors"
            >
              {exportingKey === 'csv:merchant_errors' ? (
                <Loader2 size={13} className="animate-spin" />
              ) : (
                <Download size={13} className="text-rose-400" />
              )}
              Erros Merchant Online
              {feed?.online?.products_with_errors != null ? ` (${fmtInt(feed.online.products_with_errors)})` : ''} (.csv)
            </button>
            <button
              type="button"
              disabled={exportingKey !== null}
              onClick={() => handleDownloadExport('csv', 'schema_invalid')}
              className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-[#1a2232] hover:bg-[#232c40] border border-[#2a3347] disabled:opacity-60 text-slate-200 text-xs font-medium transition-colors"
            >
              {exportingKey === 'csv:schema_invalid' ? (
                <Loader2 size={13} className="animate-spin" />
              ) : (
                <Download size={13} className="text-sky-400" />
              )}
              Schema Product Inválido
              {schemaSampledCount > 0 ? ` (${schemaInvalidCount} de ${schemaSampledCount} testadas)` : ''} (.csv)
            </button>
          </div>

          {schemaSampledCount > 0 && (
            <p className="text-[11px] text-slate-400">
              Amostra de schema: {schemaInvalidCount}{' '}
              {schemaInvalidCount === 1 ? 'inválida' : 'inválidas'} de {schemaSampledCount} páginas de produto testadas
              {schemaValidCount > 0
                ? ` (${schemaValidCount} ${schemaValidCount === 1 ? 'válida não entra' : 'válidas não entram'} na lista de correção).`
                : '.'}
            </p>
          )}

          {exportError && (
            <div className="text-xs text-rose-300 flex items-center gap-1.5">
              <XCircle size={13} />
              <span>{exportError}</span>
            </div>
          )}
        </div>
      )}

      {/* Empty state if no audit yet */}
      {!audit ? (
        <div className="bg-[#151b27] border border-[#2a2f3e] rounded-xl p-10 text-center space-y-3">
          <Sparkles size={28} className="mx-auto text-indigo-400" />
          <h2 className="text-base font-semibold text-white">Nenhum diagnóstico concluído ainda</h2>
          <p className="text-sm text-slate-400 max-w-md mx-auto">
            Clique em &ldquo;Rodar diagnóstico&rdquo; para executar os checks do motor AI Presence e registrar a linha de base deste cliente.
          </p>
        </div>
      ) : (
        <>
          {/* Provisional Warning Banner */}
          {audit.score_is_provisional && (
            <div className="bg-amber-500/10 border border-amber-500/35 rounded-xl p-4 flex items-start gap-3">
              <AlertTriangle size={18} className="text-amber-400 shrink-0 mt-0.5" />
              <div className="space-y-1 text-xs text-amber-100/90">
                <p className="font-semibold text-amber-300">
                  Score Provisório — Cobertura ponderada em {fmtPct(audit.audit_coverage, 0)} (abaixo de 60%)
                </p>
                <p className="text-amber-200/80">
                  Esta nota reflete apenas as fontes já conectadas e não deve ser comparada diretamente com outros clientes ou tratada como linha de base definitiva até a conexão das integrações pendentes ({unknownChecks.map((c) => c.check_id).join(', ') || 'fontes UNKNOWN'}).
                </p>
              </div>
            </div>
          )}

          {/* CFM Banner */}
          {isClinic && (
            <div className="bg-sky-500/10 border border-sky-500/30 rounded-xl p-4 flex items-start gap-3">
              <ShieldAlert size={18} className="text-sky-400 shrink-0 mt-0.5" />
              <div className="space-y-1 text-xs text-sky-100/90">
                <p className="font-semibold text-sky-300">
                  Conformidade CFM (Publicidade Médica)
                </p>
                <p className="text-sky-200/80">
                  Todos os findings e recomendações desta vertical exigem revisão regulatória humana (`regulatory_review = true`) e possuem caráter estritamente informativo. Consultas e quadros de comparação promocional estão desativados para esta clínica.
                </p>
              </div>
            </div>
          )}

          {/* Score Hero Card + Baseline */}
          <div className="grid grid-cols-1 lg:grid-cols-4 gap-4">
            <div className="bg-[#151b27] border border-[#2a2f3e] rounded-xl p-5 flex flex-col justify-between">
              <div className="flex items-center justify-between">
                <span className="text-xs font-medium uppercase tracking-wider text-slate-400">
                  Diagnóstico técnico
                </span>
                {audit.score_is_provisional && (
                  <span className="px-2 py-0.5 rounded text-[10px] font-semibold bg-amber-500/20 text-amber-300 border border-amber-500/40">
                    PROVISÓRIO
                  </span>
                )}
              </div>
              <div className="mt-3 flex items-baseline gap-2">
                <span className={`text-4xl font-bold ${scoreColorClass(audit.score_total)}`}>
                  {fmtScore(audit.score_total)}
                </span>
                <span className="text-sm text-slate-500">/ 100</span>
              </div>
              <p className="text-[11px] text-slate-500 mt-2">
                Linha de base: {fmtShortDate(audit.baseline_period_start)} a {fmtShortDate(audit.baseline_period_end)}
              </p>
            </div>

            <div className="bg-[#151b27] border border-[#2a2f3e] rounded-xl p-5 flex flex-col justify-between">
              <span className="text-xs font-medium uppercase tracking-wider text-slate-400">
                Cobertura do Diagnóstico
              </span>
              <div className="mt-3 flex items-baseline gap-2">
                <span className="text-3xl font-bold text-white">
                  {fmtPct(audit.audit_coverage, 0)}
                </span>
                <span className="text-xs text-slate-400">
                  Confiança: <strong className="text-slate-200">{audit.confidence || '—'}</strong>
                </span>
              </div>
              <div className="w-full h-1.5 bg-[#23293a] rounded-full overflow-hidden mt-3">
                <div
                  className={`h-full rounded-full ${
                    audit.score_is_provisional ? 'bg-amber-400' : 'bg-indigo-400'
                  }`}
                  style={{ width: `${Math.min(100, Math.round((audit.audit_coverage ?? 0) * 100))}%` }}
                />
              </div>
            </div>

            <div className="bg-[#151b27] border border-[#2a2f3e] rounded-xl p-5 flex flex-col justify-between">
              <span className="text-xs font-medium uppercase tracking-wider text-slate-400">
                Findings Abertos
              </span>
              <div className="mt-3 flex items-baseline gap-2">
                <span className="text-3xl font-bold text-white">{data.findings_summary.total}</span>
                <span className="text-xs text-slate-400">itens revisáveis</span>
              </div>
              <div className="flex flex-wrap gap-1.5 mt-2">
                {(['CRITICAL', 'HIGH', 'MEDIUM', 'LOW'] as const).map((sev) => {
                  const cnt = data.findings_summary.by_severity?.[sev] ?? 0
                  if (!cnt) return null
                  return (
                    <span
                      key={sev}
                      className={`px-2 py-0.5 rounded text-[10px] font-semibold ${severityBadgeClass(sev)}`}
                    >
                      {cnt} {sev}
                    </span>
                  )
                })}
                {data.findings_summary.total === 0 && (
                  <span className="text-xs text-emerald-400">Nenhum finding aberto</span>
                )}
              </div>
            </div>

            <div className="bg-[#151b27] border border-[#2a2f3e] rounded-xl p-5 flex flex-col justify-between">
              <span className="text-xs font-medium uppercase tracking-wider text-slate-400">
                Presença nas IAs · média sem marca
              </span>
              <div className="mt-3 flex items-baseline gap-2">
                <span className="text-3xl font-bold text-white">
                  {aiVis.available ? fmtPct(aiVis.non_brand_appearance_rate) : 'Sem dado'}
                </span>
                {aiVis.available && (
                  <span className="text-xs text-slate-400">
                    SoV {fmtPct(aiVis.non_brand_share_of_voice)}
                  </span>
                )}
              </div>
              <p className="text-[11px] text-slate-500 mt-2">
                {aiVis.appearance_period
                  ? `${aiVis.appearance_period.rounds.length} coleta(s) · ${fmtPct(aiVis.appearance_period.minimum)} a ${fmtPct(aiVis.appearance_period.maximum)}`
                  : aiVis.available
                  ? `${aiVis.non_brand_mentioned_count ?? 0}/${aiVis.non_brand_valid_responses ?? 0} respostas no diagnóstico anterior`
                  : aiVis.reason || 'Sem coleta ativa'}
              </p>
            </div>
          </div>

          {/* Block 1: Presença -> Receita (PRD top priority block) */}
          <section className="bg-[#151b27] border border-[#2a2f3e] rounded-xl p-5 space-y-4">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-2">
                <TrendingUp size={16} className="text-emerald-400" />
                <h2 className="text-sm font-semibold text-white">
                  Presença → Receita (últimos {p2r?.window_days ?? 28} dias)
                </h2>
              </div>
              <span className="text-[11px] text-slate-500">
                Associação observada · Sem atribuição causal automática
              </span>
            </div>

            <div className="grid grid-cols-1 md:grid-cols-4 gap-3 items-stretch">
              <div className="bg-[#0f1117] border border-[#23293a] rounded-lg p-4">
                <p className="text-[11px] uppercase tracking-wider text-slate-500">
                  1. Presença nas IAs (sem marca)
                </p>
                <p className="text-xl font-bold text-white mt-1.5">
                  {aiVis.available ? fmtPct(aiVis.non_brand_appearance_rate) : 'Sem dado'}
                </p>
                <p className="text-xs text-slate-400 mt-1">
                  {aiVis.available
                    ? `${aiVis.non_brand_mentioned_count ?? 0} de ${aiVis.non_brand_valid_responses ?? 0} consultas`
                    : aiVis.reason || 'Coleta pendente'}
                </p>
              </div>

              <div className="bg-[#0f1117] border border-[#23293a] rounded-lg p-4">
                <p className="text-[11px] uppercase tracking-wider text-slate-500">
                  2. Search Console (Orgânico)
                </p>
                {p2r?.gsc_available ? (
                  <>
                    <p className="text-xl font-bold text-white mt-1.5">
                      {fmtInt(p2r.gsc_impressions)} <span className="text-xs font-normal text-slate-400">impr.</span>
                    </p>
                    <p className="text-xs text-slate-400 mt-1">
                      {fmtInt(p2r.gsc_clicks)} cliques · base {fmtShortDate(p2r.gsc_latest_date)}
                    </p>
                  </>
                ) : (
                  <>
                    <p className="text-base font-semibold text-slate-400 mt-1.5">Sem dado</p>
                    <p className="text-xs text-slate-500 mt-1">
                      {p2r?.gsc_reason || 'Search Console não conectado.'}
                    </p>
                  </>
                )}
              </div>

              <div className="bg-[#0f1117] border border-[#23293a] rounded-lg p-4">
                <p className="text-[11px] uppercase tracking-wider text-slate-500">
                  3. Sessões vindas de IA (GA4)
                </p>
                {p2r?.ai_traffic_available ? (
                  <>
                    <p className="text-xl font-bold text-white mt-1.5">
                      {fmtInt(p2r.ai_sessions)}
                    </p>
                    <p className="text-xs text-slate-400 mt-1">
                      Exclusivo origens de IA · {fmtInt(p2r.ai_conversions)} conversões (atribuição de sessão GA4)
                    </p>
                  </>
                ) : (
                  <>
                    <p className="text-base font-semibold text-slate-400 mt-1.5">Sem dado</p>
                    <p className="text-xs text-slate-500 mt-1">
                      {p2r?.ai_traffic_reason || 'GA4 não habilitado.'}
                    </p>
                  </>
                )}
              </div>

              <div className="bg-[#0f1117] border border-[#23293a] rounded-lg p-4">
                <p className="text-[11px] uppercase tracking-wider text-slate-500">
                  4. Receita · Atribuição de Sessão IA (GA4)
                </p>
                {p2r?.ai_traffic_available ? (
                  <>
                    <p className="text-xl font-bold text-emerald-400 mt-1.5">
                      {fmtBRL(p2r.ai_revenue)}
                    </p>
                    <p className="text-xs text-slate-400 mt-1">
                      {p2r.window_days}d · atribuição de sessão no GA4 (não é receita causada pelas IAs)
                    </p>
                  </>
                ) : (
                  <>
                    <p className="text-base font-semibold text-slate-400 mt-1.5">Sem dado</p>
                    <p className="text-xs text-slate-500 mt-1">
                      {p2r?.ai_traffic_reason || 'Integração GA4 pendente.'}
                    </p>
                  </>
                )}
              </div>
            </div>
          </section>

          {/* Block 2: 5 Area Cards */}
          <section className="space-y-3">
            <h2 className="text-sm font-semibold text-white">Notas por Área</h2>
            <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-5 gap-3">
              {areas.map((area) => {
                const isNa = area.state === 'not_applicable'
                const isInsuf = area.state === 'insufficient_data'
                const borderCls =
                  area.state === 'good'
                    ? 'border-emerald-500/30'
                    : area.state === 'attention'
                    ? 'border-amber-500/30'
                    : area.state === 'critical'
                    ? 'border-rose-500/35'
                    : 'border-[#2a2f3e]'
                return (
                  <div
                    key={area.key}
                    className={`bg-[#151b27] border ${borderCls} rounded-xl p-4 flex flex-col justify-between gap-2`}
                  >
                    <div className="flex items-start justify-between gap-2">
                      <span className="text-xs font-medium text-slate-300">{area.label}</span>
                      <span
                        className={`text-[10px] px-1.5 py-0.5 rounded font-medium shrink-0 ${
                          area.state === 'good'
                            ? 'bg-emerald-500/15 text-emerald-300'
                            : area.state === 'attention'
                            ? 'bg-amber-500/15 text-amber-300'
                            : area.state === 'critical'
                            ? 'bg-rose-500/15 text-rose-300'
                            : 'bg-slate-800 text-slate-400'
                        }`}
                      >
                        {area.status_label}
                      </span>
                    </div>
                    <div>
                      {isNa ? (
                        <p className="text-sm font-medium text-slate-500">Não se aplica</p>
                      ) : isInsuf ? (
                        <p className="text-sm font-medium text-slate-400">Dados insuficientes</p>
                      ) : (
                        <p className={`text-2xl font-bold ${scoreColorClass(area.score)}`}>
                          {fmtScore(area.score)}
                          <span className="text-xs font-normal text-slate-500"> /100</span>
                        </p>
                      )}
                    </div>
                    <p className="text-[11px] text-slate-500">
                      {isNa
                        ? 'Fora da vertical'
                        : `${area.pass_count} PASS · ${area.warn_count} WARN · ${area.fail_count} FAIL${
                            area.unknown_count ? ` · ${area.unknown_count} sem dado` : ''
                          }`}
                    </p>
                  </div>
                )
              })}
            </div>
          </section>

          {/* Block 3: AI Visibility by Intent & Surface */}
          <section className="bg-[#151b27] border border-[#2a2f3e] rounded-xl p-5 space-y-5">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-2">
                <Bot size={16} className="text-indigo-400" />
                <h2 className="text-sm font-semibold text-white">
                  Visibilidade nas IAs — por Intenção e Superfície
                </h2>
              </div>
              <span className="text-[11px] text-slate-400">
                Nota usa apenas consultas sem marca (PASS ≥ 70% · WARN 30–70% · FAIL &lt; 30%)
              </span>
            </div>

            {!aiVis.available ? (
              <div className="bg-[#0f1117] border border-[#23293a] rounded-lg p-5 text-sm text-slate-400">
                {aiVis.reason || 'Sem dados de visibilidade nas IAs para este cliente.'}
              </div>
            ) : (
              <>
                {/* Intent Cards */}
                <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
                  {/* Categoria (scored) */}
                  <div className="bg-[#0f1117] border border-indigo-500/25 rounded-lg p-4 space-y-1.5">
                    <div className="flex items-center justify-between">
                      <span className="text-xs font-semibold text-indigo-300">
                        Categoria (entra na nota)
                      </span>
                      <span className="text-[10px] px-1.5 py-0.5 rounded bg-indigo-500/15 text-indigo-300">
                        Sem marca
                      </span>
                    </div>
                    <p className="text-2xl font-bold text-white">
                      {fmtPct(aiVis.by_intent?.categoria?.appearance_rate)}
                    </p>
                    <p className="text-xs text-slate-400">
                      {aiVis.by_intent?.categoria?.mentioned ?? 0} de {aiVis.by_intent?.categoria?.total ?? 0} respostas · SoV{' '}
                      {fmtPct(aiVis.by_intent?.categoria?.share_of_voice)}
                    </p>
                  </div>

                  {/* Comparacao (ecommerce only; CFM omits promotional comparisons) */}
                  {aiVis.allow_promotional_comparison ? (
                    <div className="bg-[#0f1117] border border-indigo-500/25 rounded-lg p-4 space-y-1.5">
                      <div className="flex items-center justify-between">
                        <span className="text-xs font-semibold text-indigo-300">
                          Comparação (entra na nota)
                        </span>
                        <span className="text-[10px] px-1.5 py-0.5 rounded bg-indigo-500/15 text-indigo-300">
                          Sem marca
                        </span>
                      </div>
                      <p className="text-2xl font-bold text-white">
                        {fmtPct(aiVis.by_intent?.comparacao?.appearance_rate)}
                      </p>
                      <p className="text-xs text-slate-400">
                        {aiVis.by_intent?.comparacao?.mentioned ?? 0} de {aiVis.by_intent?.comparacao?.total ?? 0} respostas · SoV{' '}
                        {fmtPct(aiVis.by_intent?.comparacao?.share_of_voice)}
                      </p>
                    </div>
                  ) : (
                    <div className="bg-[#0f1117] border border-sky-500/25 rounded-lg p-4 space-y-1.5">
                      <div className="flex items-center justify-between">
                        <span className="text-xs font-semibold text-sky-300">
                          Comparação promocional
                        </span>
                        <span className="text-[10px] px-1.5 py-0.5 rounded bg-sky-500/15 text-sky-300">
                          CFM
                        </span>
                      </div>
                      <p className="text-sm font-medium text-slate-300 pt-1">
                        Não se aplica a clínicas
                      </p>
                      <p className="text-xs text-slate-500">
                        Consultas comparativas promocionais são omitidas conforme diretrizes de publicidade médica (CFM).
                      </p>
                    </div>
                  )}

                  {/* Marca (informational only, excluded from score) */}
                  <div className="bg-[#0f1117] border border-[#2a2f3e] rounded-lg p-4 space-y-1.5">
                    <div className="flex items-center justify-between">
                      <span className="text-xs font-semibold text-slate-300">
                        Marca (informativo)
                      </span>
                      <span className="text-[10px] px-1.5 py-0.5 rounded bg-slate-700/70 text-slate-300">
                        Fora da nota
                      </span>
                    </div>
                    <p className="text-2xl font-bold text-slate-200">
                      {fmtPct(aiVis.brand_presence_info?.appearance_rate)}
                    </p>
                    <p className="text-xs text-slate-400">
                      {aiVis.brand_presence_info?.mentioned ?? 0} de {aiVis.brand_presence_info?.total ?? 0} respostas diretas sobre a marca
                    </p>
                  </div>
                </div>

                {/* Per-surface table + Competitors */}
                <div className="grid grid-cols-1 lg:grid-cols-3 gap-4">
                  <div className="lg:col-span-2 overflow-x-auto">
                    <table className="w-full text-left border-collapse text-xs">
                      <thead>
                        <tr className="border-b border-[#2a2f3e] text-slate-400">
                          <th className="py-2 pr-3 font-medium">Superfície ativa</th>
                          <th className="py-2 px-3 font-medium">Sem marca (nota)</th>
                          <th className="py-2 px-3 font-medium">Respostas</th>
                          <th className="py-2 px-3 font-medium">Share of Voice</th>
                          <th className="py-2 pl-3 font-medium">Total (c/ marca)</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-[#1e2433]">
                        {Object.entries(aiVis.by_platform ?? {}).map(([plat, metrics]) => (
                          <tr key={plat} className="text-slate-200">
                            <td className="py-2.5 pr-3 font-medium">
                              {PLATFORM_LABELS[plat] || plat}
                            </td>
                            <td className="py-2.5 px-3 font-semibold">
                              {fmtPct(metrics.non_brand_appearance_rate)}
                            </td>
                            <td className="py-2.5 px-3 text-slate-400">
                              {metrics.non_brand_mentioned ?? 0}/{metrics.non_brand_total ?? 0}
                            </td>
                            <td className="py-2.5 px-3 text-slate-300">
                              {fmtPct(metrics.non_brand_share_of_voice)}
                            </td>
                            <td className="py-2.5 pl-3 text-slate-400">
                              {fmtPct(metrics.appearance_rate)} ({metrics.mentioned ?? 0}/{metrics.total ?? 0})
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>

                  <div className="bg-[#0f1117] border border-[#23293a] rounded-lg p-4 space-y-2.5">
                    <h3 className="text-xs font-semibold text-slate-300">
                      {isClinic
                        ? 'Fontes e domínios mais citados nas respostas'
                        : 'Domínios mais citados (sem marca)'}
                    </h3>
                    {(aiVis.non_brand_top_competitors ?? []).length === 0 ? (
                      <p className="text-xs text-slate-500">Nenhum domínio terceiro registrado.</p>
                    ) : (
                      <ul className="space-y-1.5">
                        {(aiVis.non_brand_top_competitors ?? []).slice(0, 8).map((c) => (
                          <li
                            key={c.domain}
                            className="flex items-center justify-between gap-2 text-xs text-slate-300"
                          >
                            <span className="truncate flex items-center gap-1.5">
                              <Globe size={12} className="text-slate-500 shrink-0" />
                              <span className="truncate">{c.domain}</span>
                              {c.category_label && (
                                <span className="text-[10px] px-1.5 py-0.5 rounded bg-slate-800 text-slate-400 shrink-0">
                                  {c.category_label}
                                </span>
                              )}
                            </span>
                            <span className="text-slate-400 font-mono shrink-0">
                              {c.mentions}x
                            </span>
                          </li>
                        ))}
                      </ul>
                    )}
                  </div>
                </div>
              </>
            )}
          </section>

          {/* Block 3b: Source Map (Cited Domains Where Brand Was Missed) */}
          {sourceMap && sourceMap.available && (
            <section className="bg-[#151b27] border border-[#2a2f3e] rounded-xl p-5 space-y-4">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex flex-wrap items-center gap-2">
                  <Globe size={16} className="text-indigo-400" />
                  <h2 className="text-sm font-semibold text-white">
                    Mapa de Fontes Citadas (Onde a Marca Não Apareceu)
                  </h2>
                  <span className="px-2 py-0.5 rounded-full text-[11px] font-semibold bg-indigo-500/15 text-indigo-200 border border-indigo-500/35">
                    Amostra: {sourceMap.summary.missed_with_sources}/{sourceMap.summary.missed_non_brand_total} respostas sem marca com URL
                  </span>
                </div>
                <span className="text-[11px] text-slate-400">
                  {sourceMap.summary.unique_domains} domínios · {sourceMap.summary.total_url_citations} URLs citadas
                  {sourceMap.collection_date ? ` · Coleta ${fmtShortDate(sourceMap.collection_date)}` : ''}
                </span>
              </div>

              {sourceMap.summary.missed_without_sources > 0 && (
                <p className="text-xs text-slate-400">
                  Nota: {sourceMap.summary.missed_without_sources} resposta(s) sem marca (ex.: Gemini) não retornaram URLs citadas na coleta.
                  {sourceMap.summary.refused_count > 0
                    ? ` ${sourceMap.summary.refused_count} recusa(s) de segurança foram excluídas.`
                    : ''}
                </p>
              )}

              {/* 5-Category Summary & Filter Pills */}
              <div className="flex flex-wrap items-center gap-2">
                <button
                  type="button"
                  onClick={() => setSourceCatFilter('ALL')}
                  className={`px-3 py-1.5 rounded-lg text-xs font-medium border transition-colors ${
                    sourceCatFilter === 'ALL'
                      ? 'bg-indigo-600/25 border-indigo-500/60 text-indigo-200'
                      : 'bg-[#0f1117] border-[#23293a] text-slate-400 hover:text-slate-200'
                  }`}
                >
                  Todos ({sourceMap.summary.unique_domains})
                </button>
                {sourceMap.by_category.map((cat) => (
                  <button
                    key={cat.key}
                    type="button"
                    onClick={() => setSourceCatFilter(cat.key)}
                    className={`px-3 py-1.5 rounded-lg text-xs font-medium border transition-colors ${
                      sourceCatFilter === cat.key
                        ? 'bg-indigo-600/25 border-indigo-500/60 text-indigo-200'
                        : 'bg-[#0f1117] border-[#23293a] text-slate-400 hover:text-slate-200'
                    }`}
                  >
                    {cat.label} ({cat.unique_domains})
                  </button>
                ))}
              </div>

              {/* Domain Ranking Table */}
              {filteredSourceDomains.length === 0 ? (
                <p className="text-xs text-slate-500 py-2">
                  Nenhum domínio citado nesta categoria nas respostas sem marca.
                </p>
              ) : (
                <div className="overflow-x-auto">
                  <table className="w-full text-left border-collapse text-xs">
                    <thead>
                      <tr className="border-b border-[#2a2f3e] text-slate-400">
                        <th className="py-2 pr-3 font-medium">Domínio</th>
                        <th className="py-2 px-3 font-medium">Categoria</th>
                        <th className="py-2 px-3 font-medium text-right">
                          Respostas (amostra {sourceMap.summary.missed_with_sources}/{sourceMap.summary.missed_non_brand_total}) · URLs
                        </th>
                        <th className="py-2 px-3 font-medium">IAs</th>
                        <th className="py-2 px-3 font-medium">Tipos de pergunta</th>
                        <th className="py-2 pl-3 font-medium">Exemplos de URL</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-[#1e2433]">
                      {filteredSourceDomains.slice(0, 25).map((d) => (
                        <tr key={d.domain} className="text-slate-200 align-top">
                          <td className="py-2.5 pr-3">
                            <p className="font-medium text-white">{d.display_name}</p>
                            <p className="text-[11px] text-slate-500 font-mono">{d.domain}</p>
                          </td>
                          <td className="py-2.5 px-3">
                            <span className="inline-block px-2 py-0.5 rounded bg-slate-800 border border-slate-700 text-[11px] text-slate-300">
                              {d.category_label}
                            </span>
                          </td>
                          <td className="py-2.5 px-3 text-right font-mono text-slate-200">
                            {d.responses_cited}/{sourceMap.summary.missed_with_sources}{' '}
                            <span className="text-slate-500">({d.url_citations} URLs)</span>
                          </td>
                          <td className="py-2.5 px-3 text-slate-300">
                            {d.platform_labels.join(', ')}
                          </td>
                          <td className="py-2.5 px-3 text-slate-300">
                            {d.question_type_labels.join(', ')}
                          </td>
                          <td className="py-2.5 pl-3 space-y-1 max-w-xs">
                            {d.sample_urls.slice(0, 2).map((u) => (
                              <a
                                key={u}
                                href={u}
                                target="_blank"
                                rel="noreferrer"
                                className="flex items-center gap-1 text-[11px] text-indigo-300 hover:text-indigo-200 truncate"
                                title={u}
                              >
                                <ExternalLink size={11} className="shrink-0" />
                                <span className="truncate">{u.replace(/^https?:\/\/(www\.)?/, '')}</span>
                              </a>
                            ))}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}

              {/* Collapsible Per-Question Breakdown */}
              <div className="pt-1 border-t border-[#23293a]">
                <button
                  type="button"
                  onClick={() => setShowSourceQuestions((v) => !v)}
                  className="inline-flex items-center gap-1.5 text-xs font-medium text-indigo-300 hover:text-indigo-200"
                >
                  {showSourceQuestions ? <ChevronUp size={14} /> : <ChevronDown size={14} />}
                  {showSourceQuestions
                    ? 'Ocultar detalhamento por pergunta'
                    : `Ver detalhamento por pergunta (${sourceMap.by_question.length} respostas sem marca)`}
                </button>
                {showSourceQuestions && (
                  <div className="mt-3 space-y-2">
                    {sourceMap.by_question.map((q, idx) => (
                      <div
                        key={`${q.platform}-${idx}`}
                        className="bg-[#0f1117] border border-[#23293a] rounded-lg p-3 space-y-1.5 text-xs"
                      >
                        <div className="flex flex-wrap items-center justify-between gap-2">
                          <span className="font-medium text-slate-200">&ldquo;{q.prompt}&rdquo;</span>
                          <div className="flex items-center gap-1.5 text-[11px]">
                            <span className="px-2 py-0.5 rounded bg-indigo-500/15 text-indigo-300">
                              {q.platform_label}
                            </span>
                            <span className="px-2 py-0.5 rounded bg-slate-800 text-slate-300">
                              {q.question_type_label}
                            </span>
                          </div>
                        </div>
                        {!q.has_sources ? (
                          <p className="text-[11px] text-slate-500">
                            Sem URLs citadas pela IA nesta resposta.
                          </p>
                        ) : (
                          <div className="flex flex-wrap gap-1.5">
                            {q.cited_domains.map((cd) => (
                              <span
                                key={cd.domain}
                                className="inline-flex items-center gap-1 px-2 py-0.5 rounded bg-[#181f2e] border border-[#2a3347] text-[11px] text-slate-300"
                              >
                                <span className="font-medium text-white">{cd.display_name}</span>
                                <span className="text-slate-500">· {cd.category_label}</span>
                              </span>
                            ))}
                          </div>
                        )}
                      </div>
                    ))}
                  </div>
                )}
              </div>
            </section>
          )}

          {/* Block 4: Feed by Channel (E-commerce only) */}
          {!isClinic && feed && (
            <section className="bg-[#151b27] border border-[#2a2f3e] rounded-xl p-5 space-y-4">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex items-center gap-2">
                  <Store size={16} className="text-indigo-400" />
                  <h2 className="text-sm font-semibold text-white">
                    Feed Merchant Center — Separado por Canal (Online vs. Local)
                  </h2>
                </div>
                {feed.snapshot_date && (
                  <span className="text-[11px] text-slate-400">
                    Snapshot {fmtShortDate(feed.snapshot_date)} · Severidade da nota calculada pelo canal Online
                  </span>
                )}
              </div>

              {!feed.available ? (
                <div className="bg-[#0f1117] border border-[#23293a] rounded-lg p-4 text-xs text-slate-400 flex items-center gap-2">
                  <HelpCircle size={15} className="text-slate-500 shrink-0" />
                  <span>{feed.reason || 'Merchant Center não conectado para este cliente.'}</span>
                </div>
              ) : (
                <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
                  {/* Online channel */}
                  {feed.online && (
                    <div className="bg-[#0f1117] border border-indigo-500/30 rounded-lg p-4 space-y-3">
                      <div className="flex items-center justify-between">
                        <h3 className="text-xs font-semibold text-indigo-300 uppercase tracking-wider">
                          Canal Online (entra na nota)
                        </h3>
                        <span className="text-xs text-slate-400">
                          {fmtInt(feed.online.total_products)} SKUs
                        </span>
                      </div>

                      <div className="grid grid-cols-3 gap-2">
                        <div className="bg-[#151b27] rounded-md p-2.5">
                          <p className="text-[10px] text-slate-500">Aprovados</p>
                          <p className="text-sm font-bold text-emerald-400 mt-0.5">
                            {fmtInt(feed.online.approved_only)}
                          </p>
                          <p className="text-[10px] text-slate-500">
                            {fmtInt(feed.online.disapproved_products)} reprov. · {fmtInt(feed.online.products_with_errors)} c/ erro
                          </p>
                        </div>
                        <div className="bg-[#151b27] rounded-md p-2.5">
                          <p className="text-[10px] text-slate-500">Sem GTIN</p>
                          <p className="text-sm font-bold text-orange-400 mt-0.5">
                            {fmtPct(feed.online.missing_gtin_pct)}
                          </p>
                          <p className="text-[10px] text-slate-500">
                            {fmtInt(feed.online.missing_gtin)} SKUs
                            {feed.online.share_of_total_missing_gtin != null
                              ? ` (${fmtPct(feed.online.share_of_total_missing_gtin)} do total)`
                              : ''}
                          </p>
                        </div>
                        <div className="bg-[#151b27] rounded-md p-2.5">
                          <p className="text-[10px] text-slate-500">Custom Labels</p>
                          <p className="text-sm font-bold text-orange-400 mt-0.5">
                            {fmtPct(feed.online.custom_labels_pct)}
                          </p>
                          <p className="text-[10px] text-slate-500">
                            {fmtInt(feed.online.products_with_custom_labels)} SKUs c/ rótulo
                          </p>
                        </div>
                      </div>
                    </div>
                  )}

                  {/* Local channel */}
                  {feed.local ? (
                    <div className="bg-[#0f1117] border border-amber-500/30 rounded-lg p-4 space-y-3">
                      <div className="flex items-center justify-between">
                        <h3 className="text-xs font-semibold text-amber-300 uppercase tracking-wider">
                          Canal Local (Inventário de Loja Física)
                        </h3>
                        <span className="text-xs text-slate-400">
                          {fmtInt(feed.local.total_products)} SKUs
                        </span>
                      </div>

                      <div className="grid grid-cols-3 gap-2">
                        <div className="bg-[#151b27] rounded-md p-2.5">
                          <p className="text-[10px] text-slate-500">Bloq./Pendentes</p>
                          <p className="text-sm font-bold text-rose-400 mt-0.5">
                            {fmtPct(feed.local.error_rate)}
                          </p>
                          <p className="text-[10px] text-slate-500">
                            {fmtInt(feed.local.products_blocked_or_pending)} SKUs
                          </p>
                        </div>
                        <div className="bg-[#151b27] rounded-md p-2.5">
                          <p className="text-[10px] text-slate-500">Sem GTIN</p>
                          <p className="text-sm font-bold text-amber-400 mt-0.5">
                            {fmtPct(feed.local.missing_gtin_pct)}
                          </p>
                          <p className="text-[10px] text-slate-500">
                            {fmtInt(feed.local.missing_gtin)} SKUs
                            {feed.local.share_of_total_missing_gtin != null
                              ? ` (${fmtPct(feed.local.share_of_total_missing_gtin)} do total)`
                              : ''}
                          </p>
                        </div>
                        <div className="bg-[#151b27] rounded-md p-2.5">
                          <p className="text-[10px] text-slate-500">Custom Labels</p>
                          <p className="text-sm font-bold text-slate-300 mt-0.5">
                            {fmtPct(feed.local.custom_labels_pct)}
                          </p>
                          <p className="text-[10px] text-slate-500">
                            {fmtInt(feed.local.products_with_custom_labels)} SKUs c/ rótulo
                          </p>
                        </div>
                      </div>

                      <p className="text-[11px] text-amber-200/80 bg-amber-500/10 border border-amber-500/20 rounded-md px-3 py-2">
                        <strong>Causa raiz:</strong> {feed.local.root_cause}
                      </p>
                    </div>
                  ) : (
                    <div className="bg-[#0f1117] border border-[#23293a] rounded-lg p-4 flex items-center text-xs text-slate-500">
                      Nenhum inventário de canal local detectado neste snapshot do Merchant Center.
                    </div>
                  )}
                </div>
              )}
            </section>
          )}

          {/* Block 5: Prioritized Findings */}
          <section className="bg-[#151b27] border border-[#2a2f3e] rounded-xl p-5 space-y-4">
            <div className="flex flex-col md:flex-row md:items-center md:justify-between gap-3">
              <div>
                <h2 className="text-sm font-semibold text-white">
                  Plano Priorizado (Findings Revisáveis)
                </h2>
                <p className="text-xs text-slate-400 mt-0.5">
                  Ordenados por severidade · Deduplicados por fingerprint (`OPEN` / `REGRESSED` / `RESOLVED`)
                </p>
              </div>

              <div className="flex flex-wrap items-center gap-2 text-xs">
                <span className="inline-flex items-center gap-1 text-slate-400">
                  <Filter size={12} />
                </span>
                <select
                  value={severityFilter}
                  onChange={(e) => setSeverityFilter(e.target.value)}
                  className="bg-[#0f1117] border border-[#2a2f3e] rounded-lg px-2.5 py-1.5 text-slate-200"
                >
                  <option value="ALL">Todas severidades</option>
                  <option value="CRITICAL">CRITICAL</option>
                  <option value="HIGH">HIGH</option>
                  <option value="MEDIUM">MEDIUM</option>
                  <option value="LOW">LOW</option>
                </select>
                <select
                  value={ownerFilter}
                  onChange={(e) => setOwnerFilter(e.target.value)}
                  className="bg-[#0f1117] border border-[#2a2f3e] rounded-lg px-2.5 py-1.5 text-slate-200"
                >
                  <option value="ALL">Todos responsáveis</option>
                  {owners.map((o) => (
                    <option key={o} value={o}>
                      {OWNER_LABELS[o] || o}
                    </option>
                  ))}
                </select>
                <label className="inline-flex items-center gap-1.5 px-2.5 py-1.5 rounded-lg bg-[#0f1117] border border-[#2a2f3e] text-slate-300 cursor-pointer">
                  <input
                    type="checkbox"
                    checked={includeResolved}
                    onChange={(e) => setIncludeResolved(e.target.checked)}
                    className="accent-indigo-500"
                  />
                  Mostrar resolvidos
                </label>
              </div>
            </div>

            {filteredFindings.length === 0 ? (
              <p className="text-xs text-slate-400 py-4 text-center">
                Nenhum finding corresponde aos filtros selecionados.
              </p>
            ) : (
              <div className="space-y-2.5">
                {filteredFindings.map((f) => {
                  const isOpen = expandedFinding === f.id
                  return (
                    <div
                      key={f.id}
                      className="bg-[#0f1117] border border-[#23293a] rounded-lg p-4 space-y-2"
                    >
                      <div className="flex flex-wrap items-start justify-between gap-2">
                        <div className="flex flex-wrap items-center gap-2">
                          <span
                            className={`px-2 py-0.5 rounded text-[10px] font-semibold ${severityBadgeClass(
                              f.severity
                            )}`}
                          >
                            {f.severity}
                          </span>
                          <span className="px-2 py-0.5 rounded text-[10px] font-medium bg-slate-800 text-slate-300 border border-slate-700">
                            {f.lifecycle}
                          </span>
                          {f.regulatory_review && (
                            <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded text-[10px] font-semibold bg-sky-500/15 text-sky-300 border border-sky-500/35">
                              <ShieldAlert size={11} />
                              Revisão CFM obrigatória
                            </span>
                          )}
                          {f.owner && (
                            <span className="text-[11px] text-slate-400">
                              Resp.: <strong className="text-slate-300">{OWNER_LABELS[f.owner] || f.owner}</strong>
                            </span>
                          )}
                          {f.confidence && (
                            <span className="text-[11px] text-slate-500">
                              Confiança: {f.confidence}
                            </span>
                          )}
                        </div>

                        <button
                          type="button"
                          onClick={() => setExpandedFinding(isOpen ? null : f.id)}
                          className="inline-flex items-center gap-1 text-[11px] text-indigo-400 hover:text-indigo-300"
                        >
                          {isOpen ? 'Ocultar evidência' : 'Ver evidência'}
                          {isOpen ? <ChevronUp size={13} /> : <ChevronDown size={13} />}
                        </button>
                      </div>

                      <p className="text-sm font-medium text-white">{f.summary}</p>
                      {f.recommendation && (
                        <p className="text-xs text-slate-300 leading-relaxed flex items-start gap-1.5">
                          <ArrowRight size={13} className="text-indigo-400 shrink-0 mt-0.5" />
                          <span>{f.recommendation}</span>
                        </p>
                      )}

                      {isOpen && (
                        <div className="pt-2 mt-2 border-t border-[#1e2433] space-y-2 text-[11px] text-slate-400">
                          <div className="flex flex-wrap gap-4">
                            <span>
                              Fingerprint: <code className="text-slate-300">{f.fingerprint}</code>
                            </span>
                            <span>1ª detecção: {fmtDate(f.first_seen_at)}</span>
                            <span>Última detecção: {fmtDate(f.last_seen_at)}</span>
                          </div>
                          {f.evidence && Object.keys(f.evidence).length > 0 && (
                            <pre className="bg-[#151b27] border border-[#23293a] rounded p-3 overflow-x-auto text-[11px] text-slate-300">
                              {JSON.stringify(f.evidence, null, 2)}
                            </pre>
                          )}
                        </div>
                      )}
                    </div>
                  )
                })}
              </div>
            )}
          </section>

          {/* Block 6: All Checks & Coverage */}
          <section className="bg-[#151b27] border border-[#2a2f3e] rounded-xl p-5 space-y-4">
            <h2 className="text-sm font-semibold text-white">
              Detalhamento dos Checks e Lacunas de Acesso
            </h2>
            <div className="overflow-x-auto">
              <table className="w-full text-left border-collapse text-xs">
                <thead>
                  <tr className="border-b border-[#2a2f3e] text-slate-400">
                    <th className="py-2 pr-3 font-medium">Check</th>
                    <th className="py-2 px-3 font-medium">Área</th>
                    <th className="py-2 px-3 font-medium">Status</th>
                    <th className="py-2 px-3 font-medium">Peso</th>
                    <th className="py-2 pl-3 font-medium">Observação / Motivo</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-[#1e2433]">
                  {data.checks.map((c) => {
                    const b = checkStatusBadge(c.status)
                    const Icon = b.icon
                    return (
                      <tr key={c.id} className="text-slate-200">
                        <td className="py-2.5 pr-3">
                          <p className="font-medium text-white">
                            {CHECK_LABELS[c.check_id] || c.check_id}
                          </p>
                          <p className="text-[10px] font-mono text-slate-500">{c.check_id}</p>
                        </td>
                        <td className="py-2.5 px-3 text-slate-400 uppercase text-[11px]">
                          {c.area}
                        </td>
                        <td className="py-2.5 px-3">
                          <span
                            className={`inline-flex items-center gap-1 px-2 py-0.5 rounded text-[11px] font-medium ${b.cls}`}
                          >
                            <Icon size={12} />
                            {b.label}
                          </span>
                        </td>
                        <td className="py-2.5 px-3 text-slate-400">{c.weight}</td>
                        <td className="py-2.5 pl-3 text-slate-400">
                          {c.reason || (c.status === 'PASS' ? 'Dentro do critério' : 'Ver findings priorizados')}
                        </td>
                      </tr>
                    )
                  })}
                </tbody>
              </table>
            </div>
          </section>

          {/* Block 7: Monthly History */}
          {data.history.length > 0 && (
            <section className="bg-[#151b27] border border-[#2a2f3e] rounded-xl p-5 space-y-3">
              <h2 className="text-sm font-semibold text-white">Evolução Mensal (v_presence_score)</h2>
              <div className="overflow-x-auto">
                <table className="w-full text-left border-collapse text-xs">
                  <thead>
                    <tr className="border-b border-[#2a2f3e] text-slate-400">
                      <th className="py-2 pr-3 font-medium">Mês</th>
                      <th className="py-2 px-3 font-medium">Score</th>
                      <th className="py-2 px-3 font-medium">Cobertura</th>
                      <th className="py-2 px-3 font-medium">AI</th>
                      <th className="py-2 px-3 font-medium">Google</th>
                      <th className="py-2 px-3 font-medium">SEO</th>
                      <th className="py-2 pl-3 font-medium">Mensuração</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-[#1e2433]">
                    {data.history.map((h) => (
                      <tr key={h.audit_id} className="text-slate-200">
                        <td className="py-2 pr-3 font-medium">{fmtShortDate(h.month)}</td>
                        <td className="py-2 px-3 font-semibold">
                          {fmtScore(h.score_total)}
                          {h.score_is_provisional && (
                            <span className="ml-1.5 text-[10px] text-amber-300">(Provisório)</span>
                          )}
                        </td>
                        <td className="py-2 px-3 text-slate-400">{fmtPct(h.audit_coverage, 0)}</td>
                        <td className="py-2 px-3">{fmtScore(h.score_ai)}</td>
                        <td className="py-2 px-3">{fmtScore(h.score_google)}</td>
                        <td className="py-2 px-3">{fmtScore(h.score_seo)}</td>
                        <td className="py-2 pl-3">{fmtScore(h.score_measurement)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </section>
          )}

          {/* Block 8: Methodology Note */}
          <section className="bg-[#111622] border border-[#23293a] rounded-xl p-4 flex items-start gap-3">
            <Info size={16} className="text-indigo-400 shrink-0 mt-0.5" />
            <div className="space-y-1 text-xs text-slate-400">
              <p className="font-semibold text-slate-300">Nota de Metodologia</p>
              <p className="leading-relaxed">{data.methodology_note}</p>
            </div>
          </section>
        </>
      )}
    </div>
  )
}
