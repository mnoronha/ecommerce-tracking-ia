'use client'

import { useState, useEffect, useCallback } from 'react'
import Link from 'next/link'
import {
  PlusCircle, X, Loader2, CheckCircle2, AlertCircle,
  History, ExternalLink, RefreshCw, Sparkles,
} from 'lucide-react'
import { createSupabaseBrowserClient } from '@/lib/supabase-browser'

// ── Types ─────────────────────────────────────────────────────────────────────

export interface OptimizationClientOption {
  client_id: string
  name: string
}

export interface ManualOptimizationItem {
  id: string
  client_id: string
  occurred_at: string
  channel: string
  entity_type: string
  entity_name_at_time: string
  change_type: string
  source: string
  reported_by?: string | null
  description?: string | null
  reason?: string | null
}

// ── Constants ─────────────────────────────────────────────────────────────────

const CHANNEL_OPTIONS = [
  { value: 'meta',   label: 'Meta Ads' },
  { value: 'google', label: 'Google Ads' },
  { value: 'cro',    label: 'Site & CRO' },
  { value: 'geral',  label: 'Geral' },
] as const

const CHANNEL_BADGE: Record<string, { label: string; cls: string }> = {
  meta:   { label: 'Meta Ads',   cls: 'bg-blue-500/15 text-blue-300 border border-blue-500/30' },
  google: { label: 'Google Ads', cls: 'bg-emerald-500/15 text-emerald-300 border border-emerald-500/30' },
  cro:    { label: 'Site & CRO', cls: 'bg-purple-500/15 text-purple-300 border border-purple-500/30' },
  site:   { label: 'Site & CRO', cls: 'bg-purple-500/15 text-purple-300 border border-purple-500/30' },
  geral:  { label: 'Geral',      cls: 'bg-slate-500/15 text-slate-300 border border-slate-500/30' },
  outro:  { label: 'Geral',      cls: 'bg-slate-500/15 text-slate-300 border border-slate-500/30' },
}

const ACTION_TYPE_OPTIONS = [
  { value: 'BUDGET',                 label: 'Ajuste de Orçamento' },
  { value: 'CREATIVE_LAUNCH',        label: 'Novo Criativo / Anúncio' },
  { value: 'CREATIVE_PAUSE',         label: 'Pausa de Criativo / Anúncio' },
  { value: 'CAMPAIGN_LAUNCH',        label: 'Nova Campanha / Ativação' },
  { value: 'CAMPAIGN_PAUSE',         label: 'Pausa de Campanha' },
  { value: 'BID_STRATEGY',           label: 'Estratégia de Lance' },
  { value: 'TARGET_ROAS',            label: 'Meta de ROAS' },
  { value: 'TARGET_CPA',             label: 'Meta de CPA' },
  { value: 'AUDIENCE',               label: 'Público / Segmentação' },
  { value: 'NEGATIVE_KEYWORD_ADDED', label: 'Palavras-chave Negativas' },
  { value: 'LANDING_PAGE',           label: 'Página / Checkout / CRO' },
  { value: 'OFFER',                  label: 'Oferta / Cupom / Promoção' },
  { value: 'TRACKING',               label: 'Tracking / Pixel / Evento' },
  { value: 'OTHER',                  label: 'Outra Otimização' },
] as const

const ACTION_TYPE_LABELS: Record<string, string> = Object.fromEntries(
  ACTION_TYPE_OPTIONS.map((o) => [o.value, o.label]),
)

const OPTIMIZATION_CREATED_EVENT = 'noro:optimization-created'

// ── Helpers ───────────────────────────────────────────────────────────────────

function inferEntityType(channel: string, changeType: string): string {
  if (changeType === 'CREATIVE_LAUNCH' || changeType === 'CREATIVE_PAUSE') return 'CREATIVE'
  if (changeType === 'AUDIENCE') return 'AUDIENCE'
  if (changeType === 'LANDING_PAGE' || channel === 'cro' || channel === 'site') return 'LANDING_PAGE'
  if (changeType === 'OFFER') return 'OFFER'
  if (changeType === 'TRACKING') return 'TRACKING'
  if (
    changeType === 'BUDGET' ||
    changeType === 'CAMPAIGN_LAUNCH' ||
    changeType === 'CAMPAIGN_PAUSE' ||
    changeType === 'BID_STRATEGY' ||
    changeType === 'TARGET_ROAS' ||
    changeType === 'TARGET_CPA'
  ) {
    return 'CAMPAIGN'
  }
  return 'OTHER'
}

function deriveEntityName(whatWasDone: string, channel: string, changeType: string): string {
  const firstLine = whatWasDone.trim().split(/[\n.;]/)[0]?.trim() || ''
  if (firstLine.length >= 3) {
    return firstLine.length <= 90 ? firstLine : `${firstLine.slice(0, 87).trimEnd()}…`
  }
  const ch = CHANNEL_BADGE[channel]?.label || 'Geral'
  const act = ACTION_TYPE_LABELS[changeType] || changeType
  return `${ch} — ${act}`
}

function fmtOptDate(iso?: string | null): string {
  if (!iso) return '—'
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return iso
  return d.toLocaleString('pt-BR', {
    day: '2-digit',
    month: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    timeZone: 'America/Sao_Paulo',
  })
}

// ── Modal ─────────────────────────────────────────────────────────────────────

export interface QuickOptimizationModalProps {
  open: boolean
  onClose: () => void
  defaultClientId?: string
  defaultClientName?: string
  clients?: OptimizationClientOption[]
  onCreated?: (item: ManualOptimizationItem) => void
}

export function QuickOptimizationModal({
  open,
  onClose,
  defaultClientId,
  defaultClientName,
  clients: clientsProp,
  onCreated,
}: QuickOptimizationModalProps) {
  const [clientList, setClientList] = useState<OptimizationClientOption[]>(clientsProp ?? [])
  const [selectedClientId, setSelectedClientId] = useState<string>(defaultClientId || '')
  const [channel, setChannel] = useState<string>('meta')
  const [changeType, setChangeType] = useState<string>('BUDGET')
  const [whatWasDone, setWhatWasDone] = useState<string>('')
  const [reason, setReason] = useState<string>('')
  const [reportedBy, setReportedBy] = useState<string>('')

  const [saving, setSaving] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [successItem, setSuccessItem] = useState<ManualOptimizationItem | null>(null)

  const [recent, setRecent] = useState<ManualOptimizationItem[]>([])
  const [loadingRecent, setLoadingRecent] = useState(false)

  // Keep prop client list in sync
  useEffect(() => {
    if (clientsProp && clientsProp.length > 0) {
      setClientList(clientsProp)
    }
  }, [clientsProp])

  // Sync defaultClientId when modal opens
  useEffect(() => {
    if (!open) return
    setError(null)
    setSuccessItem(null)
    if (defaultClientId) {
      setSelectedClientId(defaultClientId)
    } else if (clientsProp && clientsProp.length > 0) {
      setSelectedClientId((prev) => prev || clientsProp[0].client_id)
    }
  }, [open, defaultClientId, clientsProp])

  // Load current user email/name for reported_by
  useEffect(() => {
    if (!open || reportedBy) return
    let cancelled = false
    const loadUser = async () => {
      try {
        const supabase = createSupabaseBrowserClient()
        const { data } = await supabase.auth.getUser()
        const user = data?.user
        if (!cancelled && user) {
          const fullName =
            typeof user.user_metadata?.full_name === 'string' && user.user_metadata.full_name.trim()
              ? user.user_metadata.full_name.trim()
              : null
          setReportedBy(fullName || user.email || 'Equipe Noro')
        }
      } catch {
        if (!cancelled) setReportedBy('Equipe Noro')
      }
    }
    loadUser()
    return () => {
      cancelled = true
    }
  }, [open, reportedBy])

  // Load authorized clients list if not provided via props
  useEffect(() => {
    if (!open || (clientsProp && clientsProp.length > 0) || defaultClientId) return
    let cancelled = false
    const fetchClients = async () => {
      try {
        const res = await fetch('/api/v1/clients', { cache: 'no-store' })
        if (!res.ok) return
        const rows = (await res.json()) as Array<{ client_id: string; name?: string }>
        if (!cancelled && Array.isArray(rows)) {
          const mapped = rows.map((r) => ({
            client_id: r.client_id,
            name: r.name || r.client_id,
          }))
          setClientList(mapped)
          setSelectedClientId((prev) => prev || mapped[0]?.client_id || '')
        }
      } catch {
        // non-blocking
      }
    }
    fetchClients()
    return () => {
      cancelled = true
    }
  }, [open, clientsProp, defaultClientId])

  // Load recent manual optimizations for the selected client
  const loadRecent = useCallback(async (cid: string) => {
    if (!cid) {
      setRecent([])
      return
    }
    setLoadingRecent(true)
    try {
      const res = await fetch(
        `/api/v1/clients/${encodeURIComponent(cid)}/changes?source=MANUAL&limit=5`,
        { cache: 'no-store' },
      )
      if (!res.ok) {
        setRecent([])
        return
      }
      const data = (await res.json()) as ManualOptimizationItem[]
      setRecent(Array.isArray(data) ? data : [])
    } catch {
      setRecent([])
    } finally {
      setLoadingRecent(false)
    }
  }, [])

  useEffect(() => {
    if (open && selectedClientId) {
      loadRecent(selectedClientId)
    }
  }, [open, selectedClientId, loadRecent])

  // Close on Escape
  useEffect(() => {
    if (!open) return
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose()
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [open, onClose])

  if (!open) return null

  const activeClientLabel =
    defaultClientName ||
    clientList.find((c) => c.client_id === selectedClientId)?.name ||
    selectedClientId

  const canSelectClient = clientList.length > 1 || (!defaultClientId && clientList.length > 0)

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault()
    if (!selectedClientId) {
      setError('Selecione um cliente.')
      return
    }
    const cleanDone = whatWasDone.trim()
    if (cleanDone.length < 3) {
      setError('Descreva o que foi feito (mínimo 3 caracteres).')
      return
    }

    setSaving(true)
    setError(null)
    setSuccessItem(null)

    try {
      const payload: Record<string, unknown> = {
        occurred_at: new Date().toISOString(),
        channel,
        change_type: changeType,
        entity_name: deriveEntityName(cleanDone, channel, changeType),
        entity_type: inferEntityType(channel, changeType),
        description: cleanDone,
        reported_by: reportedBy.trim() || 'Equipe Noro',
      }
      if (reason.trim()) {
        payload.reason = reason.trim()
      }

      const res = await fetch(
        `/api/v1/clients/${encodeURIComponent(selectedClientId)}/changes/manual`,
        {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(payload),
        },
      )

      const body = await res.json().catch(() => ({}))
      if (!res.ok) {
        if (res.status === 409) {
          throw new Error('Esta otimização já foi registrada neste minuto (duplicata evitada).')
        }
        const detail =
          (typeof body?.detail === 'string' && body.detail) ||
          (typeof body?.error === 'string' && body.error) ||
          `Erro HTTP ${res.status}`
        throw new Error(detail)
      }

      const created = body as ManualOptimizationItem
      setSuccessItem(created)
      setWhatWasDone('')
      setReason('')
      onCreated?.(created)
      window.dispatchEvent(
        new CustomEvent(OPTIMIZATION_CREATED_EVENT, {
          detail: { clientId: selectedClientId, item: created },
        }),
      )
      await loadRecent(selectedClientId)
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Falha ao registrar otimização.')
    } finally {
      setSaving(false)
    }
  }

  const inputCls =
    'w-full bg-[#0f1117] border border-[#2a2f3e] text-slate-100 text-xs rounded-lg px-3 py-2 focus:outline-none focus:border-indigo-500 placeholder:text-slate-600'
  const labelCls = 'block text-[11px] font-medium text-slate-400 mb-1.5'

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/70 backdrop-blur-xs p-4"
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose()
      }}
      role="dialog"
      aria-modal="true"
      aria-labelledby="quick-opt-title"
    >
      <div className="w-full max-w-xl max-h-[90vh] overflow-y-auto rounded-2xl bg-[#141824] border border-[#2a2f3e] shadow-2xl">
        {/* Header */}
        <div className="flex items-center justify-between px-5 py-4 border-b border-[#2a2f3e]">
          <div className="flex items-center gap-2">
            <div className="w-7 h-7 rounded-lg bg-indigo-500/15 border border-indigo-500/30 flex items-center justify-center">
              <Sparkles size={14} className="text-indigo-400" />
            </div>
            <div>
              <h2 id="quick-opt-title" className="text-sm font-semibold text-white">
                Registrar Otimização
              </h2>
              <p className="text-[11px] text-slate-400">
                Salva no histórico canônico (core_change_log) para relatórios e análise
              </p>
            </div>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="p-1.5 rounded-lg text-slate-400 hover:text-white hover:bg-[#1a1f2e] transition-colors"
            aria-label="Fechar"
          >
            <X size={16} />
          </button>
        </div>

        {/* Form */}
        <form onSubmit={handleSubmit} className="p-5 space-y-4">
          {successItem && (
            <div className="flex items-start gap-2.5 rounded-xl border border-emerald-500/30 bg-emerald-500/10 px-3.5 py-2.5 text-xs text-emerald-300">
              <CheckCircle2 size={14} className="shrink-0 mt-0.5 text-emerald-400" />
              <div>
                <p className="font-medium">Otimização registrada com sucesso!</p>
                <p className="text-[11px] text-emerald-300/80 mt-0.5">
                  {activeClientLabel} ({CHANNEL_BADGE[successItem.channel]?.label || successItem.channel}) ·{' '}
                  {successItem.description || successItem.entity_name_at_time}
                </p>
              </div>
            </div>
          )}

          {error && (
            <div className="flex items-center gap-2 rounded-xl border border-red-500/30 bg-red-500/10 px-3.5 py-2.5 text-xs text-red-300">
              <AlertCircle size={14} className="shrink-0 text-red-400" />
              <span>{error}</span>
            </div>
          )}

          {/* Cliente */}
          <div>
            <label className={labelCls}>Cliente *</label>
            {canSelectClient ? (
              <select
                value={selectedClientId}
                onChange={(e) => setSelectedClientId(e.target.value)}
                className={inputCls}
                required
              >
                <option value="" disabled>
                  Selecione o cliente…
                </option>
                {clientList.map((c) => (
                  <option key={c.client_id} value={c.client_id}>
                    {c.name}
                  </option>
                ))}
              </select>
            ) : (
              <div className="px-3 py-2 rounded-lg bg-[#0f1117] border border-[#2a2f3e] text-xs font-medium text-white">
                {activeClientLabel || 'Carregando cliente…'}
              </div>
            )}
          </div>

          {/* Canal */}
          <div>
            <label className={labelCls}>Canal *</label>
            <div className="grid grid-cols-2 sm:grid-cols-4 gap-2">
              {CHANNEL_OPTIONS.map((opt) => {
                const active = channel === opt.value
                return (
                  <button
                    key={opt.value}
                    type="button"
                    onClick={() => setChannel(opt.value)}
                    className={`px-3 py-2 rounded-lg text-xs font-medium border transition-colors ${
                      active
                        ? 'bg-indigo-600/20 border-indigo-500 text-indigo-300'
                        : 'bg-[#0f1117] border-[#2a2f3e] text-slate-400 hover:text-slate-200 hover:border-slate-600'
                    }`}
                  >
                    {opt.label}
                  </button>
                )
              })}
            </div>
          </div>

          {/* Tipo de Ação */}
          <div>
            <label className={labelCls}>Tipo de Ação *</label>
            <select
              value={changeType}
              onChange={(e) => setChangeType(e.target.value)}
              className={inputCls}
            >
              {ACTION_TYPE_OPTIONS.map((opt) => (
                <option key={opt.value} value={opt.value}>
                  {opt.label}
                </option>
              ))}
            </select>
          </div>

          {/* O que foi feito */}
          <div>
            <label className={labelCls}>O que foi feito *</label>
            <textarea
              rows={3}
              required
              value={whatWasDone}
              onChange={(e) => setWhatWasDone(e.target.value)}
              placeholder="Ex.: Subimos orçamento da campanha Catálogo +20% e pausamos criativo 04"
              className={`${inputCls} resize-none`}
            />
          </div>

          {/* Motivo / Hipótese */}
          <div>
            <label className={labelCls}>Motivo / Hipótese</label>
            <textarea
              rows={2}
              value={reason}
              onChange={(e) => setReason(e.target.value)}
              placeholder="Ex.: Criativo 04 em fadiga (CTR caiu 35%) e Catálogo com ROAS acima da meta"
              className={`${inputCls} resize-none`}
            />
          </div>

          {/* Actions */}
          <div className="flex items-center justify-between pt-1">
            <span className="text-[11px] text-slate-500 truncate max-w-[240px]">
              Responsável: <span className="text-slate-300">{reportedBy || 'Equipe Noro'}</span>
            </span>
            <div className="flex items-center gap-2">
              <button
                type="button"
                onClick={onClose}
                className="px-3.5 py-2 rounded-lg text-xs text-slate-400 hover:text-white hover:bg-[#1a1f2e] transition-colors"
              >
                Fechar
              </button>
              <button
                type="submit"
                disabled={saving || !selectedClientId}
                className="inline-flex items-center gap-1.5 px-4 py-2 rounded-lg bg-indigo-600 hover:bg-indigo-500 disabled:opacity-50 text-white text-xs font-semibold transition-colors"
              >
                {saving ? <Loader2 size={13} className="animate-spin" /> : <PlusCircle size={13} />}
                {saving ? 'Registrando…' : 'Salvar Otimização'}
              </button>
            </div>
          </div>
        </form>

        {/* Recent History for Selected Client */}
        {selectedClientId && (
          <div className="px-5 pb-5 pt-3 border-t border-[#2a2f3e] bg-[#10131d] rounded-b-2xl">
            <div className="flex items-center justify-between mb-2.5">
              <div className="flex items-center gap-1.5 text-xs font-medium text-slate-300">
                <History size={13} className="text-indigo-400" />
                Histórico recente · {activeClientLabel}
              </div>
              <Link
                href={`/clients/${encodeURIComponent(selectedClientId)}/changes`}
                onClick={onClose}
                className="inline-flex items-center gap-1 text-[11px] text-indigo-400 hover:text-indigo-300"
              >
                Ver tudo <ExternalLink size={11} />
              </Link>
            </div>

            {loadingRecent ? (
              <div className="flex items-center gap-2 py-3 text-xs text-slate-500">
                <Loader2 size={12} className="animate-spin" />
                Carregando histórico…
              </div>
            ) : recent.length === 0 ? (
              <p className="text-xs text-slate-500 py-2">
                Nenhuma otimização manual registrada recentemente para este cliente.
              </p>
            ) : (
              <div className="space-y-2 max-h-48 overflow-y-auto pr-1">
                {recent.map((item) => {
                  const ch = CHANNEL_BADGE[item.channel] ?? {
                    label: item.channel.toUpperCase(),
                    cls: 'bg-slate-500/15 text-slate-300 border border-slate-500/30',
                  }
                  return (
                    <div
                      key={item.id}
                      className="rounded-lg bg-[#141824] border border-[#242938] px-3 py-2 text-xs"
                    >
                      <div className="flex items-center justify-between gap-2 mb-1">
                        <div className="flex items-center gap-1.5 flex-wrap">
                          <span className={`px-1.5 py-0.5 rounded text-[10px] font-medium ${ch.cls}`}>
                            {ch.label}
                          </span>
                          <span className="text-[10px] text-slate-400 font-medium">
                            {ACTION_TYPE_LABELS[item.change_type] || item.change_type}
                          </span>
                        </div>
                        <span className="text-[10px] text-slate-500 shrink-0">
                          {fmtOptDate(item.occurred_at)}
                        </span>
                      </div>
                      <p className="text-slate-200 leading-snug">
                        {item.description || item.entity_name_at_time}
                      </p>
                      {item.reason && (
                        <p className="text-[11px] text-slate-400 mt-0.5">
                          Motivo: {item.reason}
                        </p>
                      )}
                    </div>
                  )
                })}
              </div>
            )}
          </div>
        )}
      </div>
    </div>
  )
}

// ── Quick Button Trigger ──────────────────────────────────────────────────────

export interface QuickOptimizationButtonProps {
  clientId?: string
  clientName?: string
  clients?: OptimizationClientOption[]
  variant?: 'primary' | 'sidebar' | 'compact'
  onCreated?: (item: ManualOptimizationItem) => void
}

export function QuickOptimizationButton({
  clientId,
  clientName,
  clients,
  variant = 'primary',
  onCreated,
}: QuickOptimizationButtonProps) {
  const [open, setOpen] = useState(false)

  const btnCls =
    variant === 'sidebar'
      ? 'w-full flex items-center justify-center gap-1.5 px-3 py-2 rounded-lg bg-indigo-600 hover:bg-indigo-500 text-white text-xs font-semibold transition-colors shadow-xs'
      : variant === 'compact'
        ? 'inline-flex items-center gap-1.5 px-2.5 py-1.5 rounded-lg bg-indigo-600/20 hover:bg-indigo-600/30 border border-indigo-500/40 text-indigo-300 text-xs font-medium transition-colors'
        : 'inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-indigo-600 hover:bg-indigo-500 text-white text-xs font-semibold transition-colors'

  return (
    <>
      <button type="button" onClick={() => setOpen(true)} className={btnCls}>
        <PlusCircle size={13} />
        <span>Registrar Otimização</span>
      </button>

      <QuickOptimizationModal
        open={open}
        onClose={() => setOpen(false)}
        defaultClientId={clientId}
        defaultClientName={clientName}
        clients={clients}
        onCreated={onCreated}
      />
    </>
  )
}

// ── Recent Manual Optimizations Card ──────────────────────────────────────────

export interface RecentOptimizationsCardProps {
  clientId: string
  clientName?: string
  clients?: OptimizationClientOption[]
  limit?: number
}

export function RecentOptimizationsCard({
  clientId,
  clientName,
  clients,
  limit = 6,
}: RecentOptimizationsCardProps) {
  const [items, setItems] = useState<ManualOptimizationItem[]>([])
  const [loading, setLoading] = useState(true)

  const load = useCallback(async () => {
    if (!clientId) return
    setLoading(true)
    try {
      const res = await fetch(
        `/api/v1/clients/${encodeURIComponent(clientId)}/changes?source=MANUAL&limit=${limit}`,
        { cache: 'no-store' },
      )
      if (!res.ok) {
        setItems([])
        return
      }
      const data = (await res.json()) as ManualOptimizationItem[]
      setItems(Array.isArray(data) ? data : [])
    } catch {
      setItems([])
    } finally {
      setLoading(false)
    }
  }, [clientId, limit])

  useEffect(() => {
    load()
  }, [load])

  useEffect(() => {
    const handler = (ev: Event) => {
      const custom = ev as CustomEvent<{ clientId?: string }>
      if (!custom.detail?.clientId || custom.detail.clientId === clientId) {
        load()
      }
    }
    window.addEventListener(OPTIMIZATION_CREATED_EVENT, handler)
    return () => window.removeEventListener(OPTIMIZATION_CREATED_EVENT, handler)
  }, [clientId, load])

  return (
    <section className="rounded-xl bg-[#141824] border border-[#2a2f3e] p-4 space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <History size={15} className="text-indigo-400" />
          <h3 className="text-sm font-semibold text-white">
            Otimizações Manuais Recentes
            {clientName ? (
              <span className="text-slate-400 font-normal"> · {clientName}</span>
            ) : null}
          </h3>
          <span className="text-[11px] px-2 py-0.5 rounded-full bg-[#1a1f2e] text-slate-400 border border-[#2a2f3e]">
            {items.length}
          </span>
        </div>

        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={load}
            disabled={loading}
            className="p-1.5 rounded-lg text-slate-400 hover:text-white hover:bg-[#1a1f2e] transition-colors disabled:opacity-50"
            title="Atualizar histórico"
          >
            <RefreshCw size={12} className={loading ? 'animate-spin' : ''} />
          </button>
          <QuickOptimizationButton
            clientId={clientId}
            clientName={clientName}
            clients={clients}
            variant="compact"
            onCreated={() => load()}
          />
          <Link
            href={`/clients/${encodeURIComponent(clientId)}/changes`}
            className="inline-flex items-center gap-1 text-[11px] text-indigo-400 hover:text-indigo-300"
          >
            Histórico completo <ExternalLink size={11} />
          </Link>
        </div>
      </div>

      {loading ? (
        <div className="flex items-center gap-2 py-4 text-xs text-slate-500">
          <Loader2 size={13} className="animate-spin" />
          Carregando otimizações registradas…
        </div>
      ) : items.length === 0 ? (
        <div className="rounded-lg bg-[#0f1117] border border-dashed border-[#2a2f3e] px-4 py-5 text-center">
          <p className="text-xs text-slate-400">
            Nenhuma otimização manual registrada recentemente para este cliente.
          </p>
          <p className="text-[11px] text-slate-500 mt-1">
            Registre pelo botão acima ou envie no grupo de otimizações do Telegram.
          </p>
        </div>
      ) : (
        <div className="grid grid-cols-1 md:grid-cols-2 gap-2.5">
          {items.map((item) => {
            const ch = CHANNEL_BADGE[item.channel] ?? {
              label: item.channel.toUpperCase(),
              cls: 'bg-slate-500/15 text-slate-300 border border-slate-500/30',
            }
            return (
              <article
                key={item.id}
                className="rounded-lg bg-[#0f1117] border border-[#242938] p-3 space-y-1.5"
              >
                <div className="flex items-center justify-between gap-2">
                  <div className="flex items-center gap-1.5 flex-wrap">
                    <span className={`px-1.5 py-0.5 rounded text-[10px] font-medium ${ch.cls}`}>
                      {ch.label}
                    </span>
                    <span className="text-[11px] font-medium text-slate-300">
                      {ACTION_TYPE_LABELS[item.change_type] || item.change_type}
                    </span>
                  </div>
                  <span className="text-[10px] text-slate-500 shrink-0">
                    {fmtOptDate(item.occurred_at)}
                  </span>
                </div>
                <p className="text-xs text-slate-100 leading-relaxed">
                  {item.description || item.entity_name_at_time}
                </p>
                {item.reason && (
                  <p className="text-[11px] text-slate-400">
                    <span className="text-slate-500">Motivo:</span> {item.reason}
                  </p>
                )}
                {item.reported_by && (
                  <p className="text-[10px] text-slate-500">
                    Registrado por {item.reported_by}
                  </p>
                )}
              </article>
            )
          })}
        </div>
      )}
    </section>
  )
}
