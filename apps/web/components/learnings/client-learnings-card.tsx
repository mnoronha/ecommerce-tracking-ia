'use client'

import { useState, useEffect, useCallback } from 'react'
import {
  BookOpen, PlusCircle, Loader2, RefreshCw, CheckCircle2,
  AlertCircle, Sparkles, X, Filter,
} from 'lucide-react'

// ── Types ─────────────────────────────────────────────────────────────────────

export interface ClientLearningItem {
  id: string
  client_id: string
  title: string
  insight: string
  category: string
  source_type: string
  source_id?: string | null
  evidence?: string | null
  actionable_rule?: string | null
  confidence: string
  status: string
  created_by: string
  created_at: string
}

const CATEGORIES = [
  { value: 'meta',      label: 'Meta Ads' },
  { value: 'google',    label: 'Google Ads' },
  { value: 'criativos', label: 'Criativos' },
  { value: 'publico',   label: 'Público' },
  { value: 'oferta',    label: 'Oferta' },
  { value: 'cro',       label: 'CRO' },
  { value: 'site',      label: 'Site' },
  { value: 'operacao',  label: 'Operação' },
  { value: 'geral',     label: 'Geral' },
] as const

const CATEGORY_LABEL: Record<string, string> = Object.fromEntries(
  CATEGORIES.map((c) => [c.value, c.label]),
)

const SOURCE_LABEL: Record<string, string> = {
  manual:             'Manual',
  meeting:            'Reunião',
  weekly_report:      'Relatório Semanal',
  monthly_report:     'Relatório Mensal',
  outcome:            'Outcome',
  learning_candidate: 'Candidato Aprovado',
}

const CONFIDENCE_CLS: Record<string, string> = {
  HIGH:   'bg-emerald-500/15 text-emerald-300 border border-emerald-500/30',
  MEDIUM: 'bg-indigo-500/15 text-indigo-300 border border-indigo-500/30',
  LOW:    'bg-slate-500/15 text-slate-400 border border-slate-500/30',
}

function fmtDate(iso?: string | null): string {
  if (!iso) return '—'
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return iso
  return d.toLocaleDateString('pt-BR', {
    day: '2-digit',
    month: '2-digit',
    year: '2-digit',
    timeZone: 'America/Sao_Paulo',
  })
}

// ── Component ─────────────────────────────────────────────────────────────────

export function ClientLearningsCard({
  clientId,
  clientName,
  limit = 20,
}: {
  clientId: string
  clientName?: string
  limit?: number
}) {
  const [items, setItems] = useState<ClientLearningItem[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const [categoryFilter, setCategoryFilter] = useState<string>('all')

  const [showForm, setShowForm] = useState(false)
  const [title, setTitle] = useState('')
  const [category, setCategory] = useState('meta')
  const [insight, setInsight] = useState('')
  const [evidence, setEvidence] = useState('')
  const [actionableRule, setActionableRule] = useState('')
  const [confidence, setConfidence] = useState<'HIGH' | 'MEDIUM' | 'LOW'>('MEDIUM')
  const [saving, setSaving] = useState(false)
  const [formMsg, setFormMsg] = useState<{ ok: boolean; text: string } | null>(null)

  const load = useCallback(async () => {
    if (!clientId) return
    setLoading(true)
    setError(null)
    try {
      const res = await fetch(
        `/api/v1/clients/${encodeURIComponent(clientId)}/learnings?limit=${limit}`,
        { cache: 'no-store' },
      )
      if (!res.ok) {
        const body = await res.json().catch(() => ({}))
        throw new Error(body.detail || body.error || `HTTP ${res.status}`)
      }
      const data = (await res.json()) as ClientLearningItem[]
      setItems(Array.isArray(data) ? data : [])
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Erro ao carregar aprendizados')
    } finally {
      setLoading(false)
    }
  }, [clientId, limit])

  useEffect(() => {
    load()
  }, [load])

  async function handleCreate(e: React.FormEvent) {
    e.preventDefault()
    if (title.trim().length < 3 || insight.trim().length < 3) {
      setFormMsg({ ok: false, text: 'Preencha título e insight (mínimo 3 caracteres).' })
      return
    }
    setSaving(true)
    setFormMsg(null)
    try {
      const payload: Record<string, unknown> = {
        title: title.trim(),
        insight: insight.trim(),
        category,
        confidence,
        source_type: 'manual',
      }
      if (evidence.trim()) payload.evidence = evidence.trim()
      if (actionableRule.trim()) payload.actionable_rule = actionableRule.trim()

      const res = await fetch(
        `/api/v1/clients/${encodeURIComponent(clientId)}/learnings`,
        {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(payload),
        },
      )
      const body = await res.json().catch(() => ({}))
      if (!res.ok) {
        throw new Error(body.detail || body.error || `HTTP ${res.status}`)
      }
      setFormMsg({
        ok: true,
        text: body.deduplicated
          ? 'Aprendizado equivalente já estava registrado.'
          : 'Aprendizado salvo no repositório canônico (exportável para Obsidian).',
      })
      setTitle('')
      setInsight('')
      setEvidence('')
      setActionableRule('')
      await load()
    } catch (err) {
      setFormMsg({
        ok: false,
        text: err instanceof Error ? err.message : 'Falha ao salvar aprendizado.',
      })
    } finally {
      setSaving(false)
    }
  }

  const visibleItems =
    categoryFilter === 'all'
      ? items
      : items.filter((item) => item.category === categoryFilter)

  const inputCls =
    'w-full bg-[#0f1117] border border-[#2a2f3e] text-slate-100 text-xs rounded-lg px-3 py-2 focus:outline-none focus:border-indigo-500 placeholder:text-slate-600'

  return (
    <section className="rounded-xl bg-[#141824] border border-[#2a2f3e] p-4 space-y-4">
      {/* Header */}
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <BookOpen size={15} className="text-amber-400" />
          <h3 className="text-sm font-semibold text-white">
            Aprendizados do Cliente
            {clientName ? (
              <span className="text-slate-400 font-normal"> · {clientName}</span>
            ) : null}
          </h3>
          <span className="text-[11px] px-2 py-0.5 rounded-full bg-[#1a1f2e] text-slate-400 border border-[#2a2f3e]">
            {items.length}
          </span>
        </div>

        <div className="flex items-center gap-2">
          {items.length > 0 && (
            <div className="flex items-center gap-1 bg-[#0f1117] border border-[#2a2f3e] rounded-lg px-2 py-1">
              <Filter size={11} className="text-slate-500" />
              <select
                value={categoryFilter}
                onChange={(e) => setCategoryFilter(e.target.value)}
                className="bg-transparent text-[11px] text-slate-300 focus:outline-none"
              >
                <option value="all" className="bg-[#141824]">Todas categorias</option>
                {CATEGORIES.map((c) => (
                  <option key={c.value} value={c.value} className="bg-[#141824]">
                    {c.label}
                  </option>
                ))}
              </select>
            </div>
          )}
          <button
            type="button"
            onClick={load}
            disabled={loading}
            className="p-1.5 rounded-lg text-slate-400 hover:text-white hover:bg-[#1a1f2e] transition-colors disabled:opacity-50"
            title="Atualizar aprendizados"
          >
            <RefreshCw size={12} className={loading ? 'animate-spin' : ''} />
          </button>
          <button
            type="button"
            onClick={() => {
              setShowForm((v) => !v)
              setFormMsg(null)
            }}
            className="inline-flex items-center gap-1.5 px-2.5 py-1.5 rounded-lg bg-amber-500/15 hover:bg-amber-500/25 border border-amber-500/35 text-amber-300 text-xs font-medium transition-colors"
          >
            {showForm ? <X size={12} /> : <PlusCircle size={12} />}
            {showForm ? 'Cancelar' : 'Novo Aprendizado'}
          </button>
        </div>
      </div>

      {/* Inline Creation Form */}
      {showForm && (
        <form
          onSubmit={handleCreate}
          className="rounded-xl bg-[#0f1117] border border-[#2a2f3e] p-4 space-y-3"
        >
          <div className="flex items-center gap-1.5 text-xs font-medium text-amber-300">
            <Sparkles size={13} />
            Registrar aprendizado institucional (sincronizado com Obsidian)
          </div>

          {formMsg && (
            <div
              className={`flex items-center gap-2 rounded-lg px-3 py-2 text-xs ${
                formMsg.ok
                  ? 'bg-emerald-500/10 border border-emerald-500/30 text-emerald-300'
                  : 'bg-red-500/10 border border-red-500/30 text-red-300'
              }`}
            >
              {formMsg.ok ? <CheckCircle2 size={13} /> : <AlertCircle size={13} />}
              <span>{formMsg.text}</span>
            </div>
          )}

          <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
            <div className="sm:col-span-2">
              <label className="block text-[11px] text-slate-400 mb-1">Título *</label>
              <input
                type="text"
                required
                value={title}
                onChange={(e) => setTitle(e.target.value)}
                placeholder="Ex.: Vídeos UGC em primeiro plano convertem 2x mais que catálogo estático"
                className={inputCls}
              />
            </div>
            <div>
              <label className="block text-[11px] text-slate-400 mb-1">Categoria *</label>
              <select
                value={category}
                onChange={(e) => setCategory(e.target.value)}
                className={inputCls}
              >
                {CATEGORIES.map((c) => (
                  <option key={c.value} value={c.value}>{c.label}</option>
                ))}
              </select>
            </div>
          </div>

          <div>
            <label className="block text-[11px] text-slate-400 mb-1">O que aprendemos *</label>
            <textarea
              rows={2}
              required
              value={insight}
              onChange={(e) => setInsight(e.target.value)}
              placeholder="Descreva o padrão observado, contexto e resultado..."
              className={`${inputCls} resize-none`}
            />
          </div>

          <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
            <div>
              <label className="block text-[11px] text-slate-400 mb-1">Evidência (opcional)</label>
              <input
                type="text"
                value={evidence}
                onChange={(e) => setEvidence(e.target.value)}
                placeholder="Ex.: Reunião semanal 04/12 · ROAS 5,4x vs 2,8x"
                className={inputCls}
              />
            </div>
            <div>
              <label className="block text-[11px] text-slate-400 mb-1">Como aplicar (opcional)</label>
              <input
                type="text"
                value={actionableRule}
                onChange={(e) => setActionableRule(e.target.value)}
                placeholder="Ex.: Priorizar 2 novos UGC/mês em prospecção Meta"
                className={inputCls}
              />
            </div>
          </div>

          <div className="flex items-center justify-between pt-1">
            <div className="flex items-center gap-2 text-xs">
              <span className="text-slate-500">Confiança:</span>
              {(['HIGH', 'MEDIUM', 'LOW'] as const).map((lvl) => (
                <button
                  key={lvl}
                  type="button"
                  onClick={() => setConfidence(lvl)}
                  className={`px-2 py-0.5 rounded text-[11px] border transition-colors ${
                    confidence === lvl
                      ? 'bg-indigo-600/25 border-indigo-500 text-indigo-200'
                      : 'bg-[#141824] border-[#2a2f3e] text-slate-400 hover:text-white'
                  }`}
                >
                  {lvl}
                </button>
              ))}
            </div>
            <button
              type="submit"
              disabled={saving}
              className="inline-flex items-center gap-1.5 px-3.5 py-1.5 rounded-lg bg-indigo-600 hover:bg-indigo-500 disabled:opacity-50 text-white text-xs font-semibold transition-colors"
            >
              {saving ? <Loader2 size={12} className="animate-spin" /> : <PlusCircle size={12} />}
              {saving ? 'Salvando…' : 'Salvar Aprendizado'}
            </button>
          </div>
        </form>
      )}

      {/* List */}
      {loading ? (
        <div className="flex items-center gap-2 py-4 text-xs text-slate-500">
          <Loader2 size={13} className="animate-spin" />
          Carregando aprendizados…
        </div>
      ) : error ? (
        <div className="flex items-center gap-2 rounded-lg bg-red-500/10 border border-red-500/30 px-3 py-2 text-xs text-red-300">
          <AlertCircle size={13} />
          {error}
        </div>
      ) : visibleItems.length === 0 ? (
        <div className="rounded-lg bg-[#0f1117] border border-dashed border-[#2a2f3e] px-4 py-5 text-center">
          <p className="text-xs text-slate-400">
            Nenhum aprendizado registrado ainda para este cliente.
          </p>
          <p className="text-[11px] text-slate-500 mt-1">
            Aprendizados são capturados manualmente acima ou extraídos automaticamente pós-reunião e pós-relatório.
          </p>
        </div>
      ) : (
        <div className="grid grid-cols-1 md:grid-cols-2 gap-2.5">
          {visibleItems.map((item) => (
            <article
              key={item.id}
              className="rounded-lg bg-[#0f1117] border border-[#242938] p-3 space-y-1.5"
            >
              <div className="flex items-center justify-between gap-2">
                <div className="flex items-center gap-1.5 flex-wrap">
                  <span className="px-1.5 py-0.5 rounded text-[10px] font-medium bg-amber-500/15 text-amber-300 border border-amber-500/30">
                    {CATEGORY_LABEL[item.category] || item.category}
                  </span>
                  <span className={`px-1.5 py-0.5 rounded text-[10px] font-medium ${CONFIDENCE_CLS[item.confidence] || CONFIDENCE_CLS.MEDIUM}`}>
                    {item.confidence}
                  </span>
                  <span className="text-[10px] text-slate-500">
                    {SOURCE_LABEL[item.source_type] || item.source_type}
                  </span>
                </div>
                <span className="text-[10px] text-slate-500 shrink-0">
                  {fmtDate(item.created_at)}
                </span>
              </div>
              <h4 className="text-xs font-semibold text-white leading-snug">{item.title}</h4>
              <p className="text-xs text-slate-300 leading-relaxed">{item.insight}</p>
              {item.evidence && (
                <p className="text-[11px] text-slate-400">
                  <span className="text-slate-500">Evidência:</span> {item.evidence}
                </p>
              )}
              {item.actionable_rule && (
                <p className="text-[11px] text-emerald-300/90">
                  <span className="text-emerald-400 font-medium">Aplicar:</span> {item.actionable_rule}
                </p>
              )}
            </article>
          ))}
        </div>
      )}
    </section>
  )
}
