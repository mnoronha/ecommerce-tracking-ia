'use client'

import { useState, useEffect, useCallback } from 'react'
import Link from 'next/link'
import {
  ShieldCheck, Lock, Send, Eye, EyeOff, Loader2,
  CheckCircle2, AlertTriangle, AlertCircle, Mail,
  Calendar, ChevronDown, ChevronUp, ExternalLink,
} from 'lucide-react'

// ── Types ─────────────────────────────────────────────────────────────────────

export interface MeetingDecisionItem {
  decision: string
  rationale?: string | null
  owner?: string | null
}

export interface MeetingCommitmentItem {
  who?: string | null
  what: string
  due_date?: string | null
}

export interface MeetingFollowUpItem {
  action: string
  owner?: string | null
  due_date?: string | null
}

export interface MeetingRiskItem {
  risk: string
  severity?: string | null
  mitigation_suggested?: string | null
}

export interface MeetingSummaryData {
  id: string
  summary?: string | null
  client_summary?: string | null
  decisions: MeetingDecisionItem[]
  follow_ups: MeetingFollowUpItem[]
  commitments: MeetingCommitmentItem[]
  open_questions: string[]
  risks: MeetingRiskItem[]
  internal_risks?: MeetingRiskItem[]
  internal_agency_notes?: string[]
  minutes_status?: string
  approved_by?: string | null
  approved_at?: string | null
  sent_at?: string | null
  sent_to?: Array<{ name?: string; masked_email?: string; status?: string }>
  processor: string
  created_at: string
}

interface PreviewResponse {
  subject: string
  html: string
  minutes_status: string
  active_recipients: Array<{ name: string; masked_email: string }>
}

function fmtShortDate(s?: string | null): string | null {
  if (!s) return null
  const d = new Date(s)
  if (Number.isNaN(d.getTime())) return s
  return d.toLocaleDateString('pt-BR')
}

function fmtDateTime(s?: string | null): string {
  if (!s) return '—'
  const d = new Date(s)
  if (Number.isNaN(d.getTime())) return s
  return d.toLocaleString('pt-BR', {
    day: '2-digit',
    month: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    timeZone: 'America/Sao_Paulo',
  })
}

// ── Component ─────────────────────────────────────────────────────────────────

export function MeetingMinutesPanel({
  meetingId,
  summary,
  onSent,
}: {
  meetingId: string
  summary: MeetingSummaryData
  onSent?: () => void
}) {
  const [preview, setPreview] = useState<PreviewResponse | null>(null)
  const [showHtml, setShowHtml] = useState(false)
  const [loadingPreview, setLoadingPreview] = useState(false)
  const [confirmSend, setConfirmSend] = useState(false)
  const [sendingMode, setSendingMode] = useState<'test' | 'client' | null>(null)
  const [feedback, setFeedback] = useState<{ ok: boolean; msg: string } | null>(null)

  const clientSummary = summary.client_summary || summary.summary || null
  const internalRisks =
    summary.internal_risks && summary.internal_risks.length > 0
      ? summary.internal_risks
      : summary.risks || []
  const internalNotes = summary.internal_agency_notes || []
  const minutesStatus = (summary.minutes_status || 'DRAFT').toUpperCase()
  const isSent = minutesStatus === 'SENT'

  const nextSteps = [
    ...(summary.commitments || []).map((c) => ({
      what: c.what,
      who: c.who,
      due_date: c.due_date,
    })),
    ...(summary.follow_ups || []).map((f) => ({
      what: f.action,
      who: f.owner,
      due_date: f.due_date,
    })),
  ]

  async function loadPreview(): Promise<PreviewResponse | null> {
    setLoadingPreview(true)
    setFeedback(null)
    try {
      const res = await fetch(`/api/v1/meetings/${encodeURIComponent(meetingId)}/minutes-preview`, {
        cache: 'no-store',
      })
      const body = await res.json().catch(() => ({}))
      if (!res.ok) {
        throw new Error(body.detail || body.error || `HTTP ${res.status}`)
      }
      const data = body as PreviewResponse
      setPreview(data)
      return data
    } catch (e) {
      setFeedback({
        ok: false,
        msg: e instanceof Error ? e.message : 'Erro ao carregar prévia HTML da ata',
      })
      return null
    } finally {
      setLoadingPreview(false)
    }
  }

  async function handleTogglePreview() {
    if (showHtml) {
      setShowHtml(false)
      return
    }
    const loaded = preview ?? (await loadPreview())
    if (loaded) setShowHtml(true)
  }

  async function handleStartConfirm() {
    setFeedback(null)
    if (!preview) {
      await loadPreview()
    }
    setConfirmSend(true)
  }

  async function handleApproveAndSend(testMode: boolean) {
    setSendingMode(testMode ? 'test' : 'client')
    setFeedback(null)
    try {
      const res = await fetch(
        `/api/v1/meetings/${encodeURIComponent(meetingId)}/approve-and-send`,
        {
          method: 'POST',
          headers: {
            'Content-Type': 'application/json',
            'Idempotency-Key': testMode
              ? `minutes-test-${meetingId}-${Date.now()}`
              : `minutes-live-${meetingId}-${summary.id}`,
          },
          body: JSON.stringify({ test_mode: testMode }),
        },
      )
      const body = await res.json().catch(() => ({}))
      if (!res.ok) {
        throw new Error(body.detail || body.error || `HTTP ${res.status}`)
      }
      setConfirmSend(false)
      if (testMode) {
        setFeedback({
          ok: true,
          msg: `Teste interno enviado para contato@norolabs.com.br (${body.sent_count || 1} envio).`,
        })
      } else if (body.replayed) {
        setFeedback({
          ok: true,
          msg: 'Ata já havia sido aprovada e enviada anteriormente (idempotência preservada).',
        })
      } else {
        setFeedback({
          ok: true,
          msg: `Ata CLIENT_SAFE aprovada e enviada para ${body.sent_count} destinatário(s) ativo(s).`,
        })
        onSent?.()
      }
    } catch (e) {
      setFeedback({
        ok: false,
        msg: e instanceof Error ? e.message : 'Erro ao enviar ata',
      })
    } finally {
      setSendingMode(null)
    }
  }

  return (
    <div className="space-y-4">
      {/* ── CLIENT_SAFE Container ─────────────────────────────────────────── */}
      <div className="rounded-xl border border-emerald-500/30 bg-emerald-500/[0.04] p-4 space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-2 pb-3 border-b border-emerald-500/20">
          <div className="flex items-center gap-2 flex-wrap">
            <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[10px] font-semibold bg-emerald-500/20 text-emerald-300 border border-emerald-500/40">
              <ShieldCheck size={11} />
              CLIENT_SAFE
            </span>
            <span className="text-xs font-semibold text-white">
              Ata Pronta para o Cliente
            </span>
            {isSent ? (
              <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[10px] bg-indigo-500/20 text-indigo-300 border border-indigo-500/30">
                <CheckCircle2 size={10} />
                Enviada em {fmtDateTime(summary.sent_at)}
                {summary.approved_by ? ` · por ${summary.approved_by}` : ''}
              </span>
            ) : (
              <span className="px-2 py-0.5 rounded-full text-[10px] bg-slate-500/15 text-slate-300 border border-slate-500/30">
                {minutesStatus === 'SEND_FAILED' ? 'Falha no envio' : 'Aguardando aprovação'}
              </span>
            )}
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <button
              type="button"
              onClick={handleTogglePreview}
              disabled={loadingPreview}
              className="inline-flex items-center gap-1.5 px-2.5 py-1.5 rounded-lg bg-[#1a1f2e] hover:bg-[#23293a] border border-[#2a2f3e] text-xs text-slate-200 transition-colors disabled:opacity-50"
            >
              {loadingPreview ? (
                <Loader2 size={12} className="animate-spin" />
              ) : showHtml ? (
                <EyeOff size={12} />
              ) : (
                <Eye size={12} />
              )}
              {showHtml ? 'Ocultar HTML' : 'Preview E-mail'}
            </button>

            <button
              type="button"
              onClick={() => handleApproveAndSend(true)}
              disabled={sendingMode !== null}
              className="inline-flex items-center gap-1.5 px-2.5 py-1.5 rounded-lg bg-sky-500/15 hover:bg-sky-500/25 border border-sky-500/30 text-xs text-sky-300 transition-colors disabled:opacity-50"
            >
              {sendingMode === 'test' ? (
                <Loader2 size={12} className="animate-spin" />
              ) : (
                <Mail size={12} />
              )}
              Teste Interno
            </button>

            <button
              type="button"
              onClick={handleStartConfirm}
              disabled={sendingMode !== null || isSent}
              className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-emerald-600 hover:bg-emerald-500 disabled:opacity-50 text-white text-xs font-semibold transition-colors"
            >
              <Send size={12} />
              {isSent ? 'Ata Enviada' : 'Aprovar e Enviar Ata ao Cliente'}
            </button>
          </div>
        </div>

        {/* Feedback */}
        {feedback && (
          <div
            className={`flex items-center gap-2 rounded-lg px-3 py-2 text-xs ${
              feedback.ok
                ? 'bg-emerald-500/15 border border-emerald-500/30 text-emerald-300'
                : 'bg-red-500/15 border border-red-500/30 text-red-300'
            }`}
          >
            {feedback.ok ? <CheckCircle2 size={13} /> : <AlertCircle size={13} />}
            <span>{feedback.msg}</span>
          </div>
        )}

        {/* Confirmation Gate */}
        {confirmSend && !isSent && (
          <div className="rounded-lg bg-[#0f1117] border border-emerald-500/40 p-3 space-y-2.5">
            <p className="text-xs font-medium text-white">
              Confirmar aprovação humana e envio da ata CLIENT_SAFE ao cliente?
            </p>
            <p className="text-[11px] text-slate-400">
              Apenas Resumo Executivo, Decisões, Próximos Passos e Pontos em Aberto serão enviados.
              Riscos e notas internas da agência são bloqueados automaticamente.
            </p>
            {preview && preview.active_recipients.length > 0 ? (
              <div className="text-[11px] text-slate-300">
                <span className="text-slate-500">Destinatários ativos: </span>
                {preview.active_recipients
                  .map((r) => `${r.name} (${r.masked_email})`)
                  .join(', ')}
              </div>
            ) : (
              <p className="text-[11px] text-amber-300">
                Verifique se o cliente possui destinatários ativos configurados em Relatórios → Configurações de Entrega.
              </p>
            )}
            <div className="flex items-center gap-2 pt-1">
              <button
                type="button"
                onClick={() => handleApproveAndSend(false)}
                disabled={sendingMode !== null}
                className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-emerald-600 hover:bg-emerald-500 text-white text-xs font-semibold disabled:opacity-50"
              >
                {sendingMode === 'client' ? (
                  <Loader2 size={12} className="animate-spin" />
                ) : (
                  <Send size={12} />
                )}
                Confirmar Envio Agora
              </button>
              <button
                type="button"
                onClick={() => setConfirmSend(false)}
                className="px-3 py-1.5 rounded-lg text-xs text-slate-400 hover:text-white"
              >
                Cancelar
              </button>
            </div>
          </div>
        )}

        {/* Sandboxed HTML Email Preview */}
        {showHtml && preview && (
          <div className="rounded-xl overflow-hidden border border-[#2a2f3e] bg-white">
            <div className="px-3 py-2 bg-[#1a1f2e] border-b border-[#2a2f3e] flex items-center justify-between text-[11px] text-slate-300">
              <span className="truncate">
                <strong>Assunto:</strong> {preview.subject}
              </span>
              <span className="text-emerald-400 font-medium shrink-0 ml-2">HTML CLIENT_SAFE</span>
            </div>
            <iframe
              title="Prévia HTML da Ata CLIENT_SAFE"
              srcDoc={preview.html}
              sandbox=""
              className="w-full h-[420px] bg-white"
            />
          </div>
        )}

        {/* Structured CLIENT_SAFE Sections */}
        {clientSummary && (
          <div>
            <p className="text-[10px] font-semibold text-emerald-400/80 uppercase tracking-wider mb-1.5">
              Resumo Executivo Consultivo
            </p>
            <p className="text-sm text-slate-200 leading-relaxed">{clientSummary}</p>
          </div>
        )}

        {(summary.decisions?.length ?? 0) > 0 && (
          <div>
            <p className="text-[10px] font-semibold text-emerald-400/80 uppercase tracking-wider mb-1.5">
              Decisões Alinhadas
            </p>
            <ul className="space-y-1.5">
              {summary.decisions.map((d, i) => (
                <li key={i} className="flex items-start gap-2 text-sm text-slate-200">
                  <span className="text-emerald-400 shrink-0">•</span>
                  <span>
                    {d.decision}
                    {d.owner && <span className="text-slate-400 ml-1.5">({d.owner})</span>}
                    {d.rationale && (
                      <span className="block text-xs text-slate-400 mt-0.5">{d.rationale}</span>
                    )}
                  </span>
                </li>
              ))}
            </ul>
          </div>
        )}

        {nextSteps.length > 0 && (
          <div>
            <p className="text-[10px] font-semibold text-emerald-400/80 uppercase tracking-wider mb-1.5">
              Próximos Passos / Compromissos
            </p>
            <ul className="space-y-1.5">
              {nextSteps.map((s, i) => (
                <li key={i} className="flex items-start gap-2 text-sm text-slate-200">
                  <span className="text-indigo-400 shrink-0">→</span>
                  <span>
                    {s.what}
                    {s.who && <span className="text-slate-400 ml-1.5">({s.who})</span>}
                    {s.due_date && (
                      <span className="text-slate-500 ml-1.5">· até {fmtShortDate(s.due_date)}</span>
                    )}
                  </span>
                </li>
              ))}
            </ul>
          </div>
        )}

        {(summary.open_questions?.length ?? 0) > 0 && (
          <div>
            <p className="text-[10px] font-semibold text-emerald-400/80 uppercase tracking-wider mb-1.5">
              Pontos em Aberto
            </p>
            <ul className="space-y-1">
              {summary.open_questions.map((q, i) => (
                <li key={i} className="flex items-start gap-2 text-sm text-slate-300">
                  <span className="text-slate-500 shrink-0">?</span>
                  <span>{q}</span>
                </li>
              ))}
            </ul>
          </div>
        )}
      </div>

      {/* ── INTERNAL_ONLY Container ───────────────────────────────────────── */}
      {(internalRisks.length > 0 || internalNotes.length > 0) && (
        <div className="rounded-xl border border-dashed border-amber-500/40 bg-amber-500/[0.04] p-4 space-y-3">
          <div className="flex items-center gap-2 flex-wrap">
            <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[10px] font-semibold bg-amber-500/20 text-amber-300 border border-amber-500/40">
              <Lock size={10} />
              INTERNAL_ONLY
            </span>
            <span className="text-xs font-semibold text-amber-200">
              Notas Internas & Riscos da Agência
            </span>
            <span className="text-[10px] text-amber-400/80">
              · Bloqueado de e-mails externos e do portal do cliente
            </span>
          </div>

          {internalRisks.length > 0 && (
            <div>
              <p className="text-[10px] font-semibold text-amber-400/80 uppercase tracking-wider mb-1.5">
                Riscos Internos
              </p>
              <ul className="space-y-1.5">
                {internalRisks.map((r, i) => (
                  <li key={i} className="flex items-start gap-2 text-xs">
                    <AlertTriangle
                      size={12}
                      className={`shrink-0 mt-0.5 ${
                        r.severity === 'HIGH'
                          ? 'text-red-400'
                          : r.severity === 'MEDIUM'
                            ? 'text-amber-400'
                            : 'text-slate-400'
                      }`}
                    />
                    <span className="text-slate-200">
                      <span className="font-mono text-[10px] text-amber-300 mr-1.5">
                        [{r.severity || 'MEDIUM'}]
                      </span>
                      {r.risk}
                      {r.mitigation_suggested && (
                        <span className="text-slate-400 ml-1.5">→ {r.mitigation_suggested}</span>
                      )}
                    </span>
                  </li>
                ))}
              </ul>
            </div>
          )}

          {internalNotes.length > 0 && (
            <div>
              <p className="text-[10px] font-semibold text-amber-400/80 uppercase tracking-wider mb-1.5">
                Observações Privadas da Agência
              </p>
              <ul className="space-y-1">
                {internalNotes.map((note, i) => (
                  <li key={i} className="flex items-start gap-2 text-xs text-amber-100/90">
                    <span className="text-amber-400 shrink-0">▪</span>
                    <span>{note}</span>
                  </li>
                ))}
              </ul>
            </div>
          )}
        </div>
      )}
    </div>
  )
}

// ── Action Center Compact Card: Recent Meeting Minutes (CLIENT_SAFE Approval) ─

interface CompactMeetingItem {
  id: string
  title: string
  started_at?: string | null
  summary?: MeetingSummaryData | null
}

export function ClientMeetingsMinutesCard({
  clientId,
  clientName,
}: {
  clientId: string
  clientName?: string
}) {
  const [meetings, setMeetings] = useState<CompactMeetingItem[]>([])
  const [loading, setLoading] = useState(true)
  const [expandedId, setExpandedId] = useState<string | null>(null)

  const load = useCallback(async () => {
    if (!clientId) return
    setLoading(true)
    try {
      const res = await fetch(
        `/api/v1/clients/${encodeURIComponent(clientId)}/meetings?limit=5`,
        { cache: 'no-store' },
      )
      if (!res.ok) {
        setMeetings([])
        return
      }
      const data = (await res.json()) as CompactMeetingItem[]
      const withSummary = (Array.isArray(data) ? data : []).filter((m) => !!m.summary)
      setMeetings(withSummary)
      if (withSummary.length > 0) {
        const firstDraft = withSummary.find(
          (m) => (m.summary?.minutes_status || 'DRAFT').toUpperCase() !== 'SENT',
        )
        setExpandedId((prev) => prev || firstDraft?.id || withSummary[0].id)
      }
    } catch {
      setMeetings([])
    } finally {
      setLoading(false)
    }
  }, [clientId])

  useEffect(() => {
    load()
  }, [load])

  return (
    <section className="rounded-xl bg-[#141824] border border-[#2a2f3e] p-4 space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <Calendar size={15} className="text-emerald-400" />
          <h3 className="text-sm font-semibold text-white">
            Atas de Reunião (CLIENT_SAFE)
            {clientName ? (
              <span className="text-slate-400 font-normal"> · {clientName}</span>
            ) : null}
          </h3>
          <span className="text-[11px] px-2 py-0.5 rounded-full bg-[#1a1f2e] text-slate-400 border border-[#2a2f3e]">
            {meetings.length}
          </span>
        </div>
        <Link
          href={`/clients/${encodeURIComponent(clientId)}/meetings`}
          className="inline-flex items-center gap-1 text-[11px] text-indigo-400 hover:text-indigo-300"
        >
          Abrir Reuniões <ExternalLink size={11} />
        </Link>
      </div>

      {loading ? (
        <div className="flex items-center gap-2 py-4 text-xs text-slate-500">
          <Loader2 size={13} className="animate-spin" />
          Carregando atas de reunião…
        </div>
      ) : meetings.length === 0 ? (
        <div className="rounded-lg bg-[#0f1117] border border-dashed border-[#2a2f3e] px-4 py-5 text-center">
          <p className="text-xs text-slate-400">
            Nenhuma ata estruturada disponível para este cliente ainda.
          </p>
        </div>
      ) : (
        <div className="space-y-2.5">
          {meetings.slice(0, 3).map((m) => {
            const isOpen = expandedId === m.id
            const status = (m.summary?.minutes_status || 'DRAFT').toUpperCase()
            return (
              <div
                key={m.id}
                className="rounded-lg bg-[#0f1117] border border-[#242938] overflow-hidden"
              >
                <button
                  type="button"
                  onClick={() => setExpandedId(isOpen ? null : m.id)}
                  className="w-full px-3.5 py-2.5 flex items-center justify-between gap-2 text-left hover:bg-[#161b29] transition-colors"
                >
                  <div className="flex items-center gap-2 flex-wrap min-w-0">
                    <span className="text-xs font-semibold text-white truncate">{m.title}</span>
                    {m.started_at && (
                      <span className="text-[11px] text-slate-500">
                        {fmtShortDate(m.started_at)}
                      </span>
                    )}
                    {status === 'SENT' ? (
                      <span className="px-2 py-0.5 rounded-full text-[10px] bg-emerald-500/15 text-emerald-300 border border-emerald-500/30">
                        Ata enviada
                      </span>
                    ) : (
                      <span className="px-2 py-0.5 rounded-full text-[10px] bg-amber-500/15 text-amber-300 border border-amber-500/30">
                        Aguardando aprovação
                      </span>
                    )}
                  </div>
                  {isOpen ? (
                    <ChevronUp size={14} className="text-slate-400 shrink-0" />
                  ) : (
                    <ChevronDown size={14} className="text-slate-400 shrink-0" />
                  )}
                </button>
                {isOpen && m.summary && (
                  <div className="p-3.5 border-t border-[#242938]">
                    <MeetingMinutesPanel
                      meetingId={m.id}
                      summary={m.summary}
                      onSent={load}
                    />
                  </div>
                )}
              </div>
            )
          })}
        </div>
      )}
    </section>
  )
}
