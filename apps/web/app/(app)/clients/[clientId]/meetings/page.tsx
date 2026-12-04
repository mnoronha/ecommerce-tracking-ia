'use client'

import { useState, useEffect, useMemo, useCallback } from 'react'
import { useParams } from 'next/navigation'
import {
  Calendar, Loader2, AlertCircle, ChevronDown, ChevronUp,
  Users, RefreshCw, CheckSquare, Link2, Zap, FlaskConical,
  BookOpen, ShieldCheck,
} from 'lucide-react'
import {
  MeetingMinutesPanel,
  type MeetingSummaryData,
} from '@/components/meetings/meeting-minutes-actions'
import { ClientLearningsCard } from '@/components/learnings/client-learnings-card'

const TEST_RE = /^E2E[\s_]|TEST_ONLY|\[test\]|\[e2e\]|fixture|pilot/i

interface Participant {
  name?: string | null
  email?: string | null
  role?: string | null
}

interface TaskEntry {
  what?: string | null
  title?: string | null
  status?: 'created' | 'failed' | string
  task_id?: string | null
  reason?: string | null
}

interface MeetingSummary extends MeetingSummaryData {
  tasks_created: TaskEntry[]
  processor_manual_status?: string
  processor_claude_status?: string
  replayed?: boolean
}

interface Meeting {
  id: string
  title: string
  provider: string
  started_at?: string | null
  ended_at?: string | null
  participants: Participant[]
  transcript_status: string
  processing_status: string
  summary?: MeetingSummary | null
  created_at: string
}

function fmtDate(s?: string | null) {
  if (!s) return '—'
  return new Date(s).toLocaleDateString('pt-BR', { day: '2-digit', month: 'short', year: 'numeric' })
}

function fmtTime(s?: string | null) {
  if (!s) return ''
  return new Date(s).toLocaleTimeString('pt-BR', { hour: '2-digit', minute: '2-digit' })
}

export default function MeetingsPage() {
  const params   = useParams()
  const clientId = params.clientId as string

  const [activeTab,        setActiveTab]        = useState<'atas' | 'aprendizados'>('atas')
  const [meetings,         setMeetings]         = useState<Meeting[]>([])
  const [loading,          setLoading]          = useState(true)
  const [error,            setError]            = useState<string | null>(null)
  const [expanded,         setExpanded]         = useState<string | null>(null)
  const [analyzing,        setAnalyzing]        = useState<string | null>(null)
  const [analyzeErr,       setAnalyzeErr]       = useState<Record<string, string>>({})
  const [showTestMeetings, setShowTestMeetings] = useState(false)

  const hasTestMeetings = useMemo(() => meetings.some(m => TEST_RE.test(m.title)), [meetings])
  const visibleMeetings = useMemo(
    () => showTestMeetings ? meetings : meetings.filter(m => !TEST_RE.test(m.title)),
    [meetings, showTestMeetings],
  )

  const load = useCallback(async () => {
    setLoading(true)
    setError(null)
    try {
      const r = await fetch(`/api/v1/clients/${clientId}/meetings?limit=50`, { cache: 'no-store' })
      if (!r.ok) throw new Error(`HTTP ${r.status}`)
      const data = await r.json()
      setMeetings(Array.isArray(data) ? data : (data.meetings ?? []))
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Erro ao carregar reuniões')
    } finally {
      setLoading(false)
    }
  }, [clientId])

  const triggerAnalyze = (meetingId: string) => {
    setAnalyzing(meetingId)
    setAnalyzeErr(prev => { const n = { ...prev }; delete n[meetingId]; return n })
    fetch(`/api/v1/meetings/${meetingId}/analyze`, { method: 'POST' })
      .then(r => { if (!r.ok) return r.json().then(j => { throw new Error(j?.detail || `HTTP ${r.status}`) }); return r.json() })
      .then(() => load())
      .catch(e => setAnalyzeErr(prev => ({ ...prev, [meetingId]: e instanceof Error ? e.message : 'Erro ao analisar' })))
      .finally(() => setAnalyzing(null))
  }

  useEffect(() => {
    void load()
  }, [load])

  return (
    <div className="p-6 max-w-4xl mx-auto space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-3">
          <Calendar size={20} className="text-indigo-400" />
          <div>
            <h1 className="text-xl font-bold text-white">Reuniões & Aprendizados</h1>
            <p className="text-xs text-slate-500">
              Atas CLIENT_SAFE com aprovação humana separadas de notas internas da agência + repositório institucional
            </p>
          </div>
        </div>
        <div className="flex items-center gap-2">
          {activeTab === 'atas' && hasTestMeetings && (
            <button
              onClick={() => setShowTestMeetings(v => !v)}
              title={showTestMeetings ? 'Ocultar reuniões de teste' : 'Mostrar reuniões de teste'}
              className={`flex items-center gap-1.5 px-2.5 py-1 rounded-lg text-xs border transition-colors ${
                showTestMeetings
                  ? 'bg-amber-500/15 text-amber-400 border-amber-500/30'
                  : 'bg-[#1a1f2e] text-slate-500 border-[#2a2f3e] hover:text-slate-300'
              }`}
            >
              <FlaskConical size={11} />
              {showTestMeetings ? 'Ocultar testes' : 'Mostrar testes'}
            </button>
          )}
          {activeTab === 'atas' && (
            <button
              onClick={load}
              className="p-1.5 rounded-lg bg-[#1a1f2e] text-slate-500 hover:text-white transition-colors"
            >
              <RefreshCw size={13} />
            </button>
          )}
        </div>
      </div>

      {/* Tabs */}
      <div className="flex items-center gap-2 border-b border-[#2a2f3e] pb-2">
        <button
          type="button"
          onClick={() => setActiveTab('atas')}
          className={`inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-medium transition-colors ${
            activeTab === 'atas'
              ? 'bg-indigo-600/20 text-indigo-300 border border-indigo-500/40'
              : 'text-slate-400 hover:text-white hover:bg-[#1a1f2e]'
          }`}
        >
          <ShieldCheck size={13} />
          Atas de Reunião ({visibleMeetings.length})
        </button>
        <button
          type="button"
          onClick={() => setActiveTab('aprendizados')}
          className={`inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-medium transition-colors ${
            activeTab === 'aprendizados'
              ? 'bg-amber-500/20 text-amber-300 border border-amber-500/40'
              : 'text-slate-400 hover:text-white hover:bg-[#1a1f2e]'
          }`}
        >
          <BookOpen size={13} />
          Aprendizados do Cliente
        </button>
      </div>

      {activeTab === 'aprendizados' ? (
        <ClientLearningsCard clientId={clientId} />
      ) : (
        <>
          {loading && (
            <div className="flex items-center gap-2 py-12 justify-center text-slate-600">
              <Loader2 size={16} className="animate-spin" />
              <span className="text-sm">Carregando...</span>
            </div>
          )}

          {!loading && error && (
            <div className="flex items-center gap-2 p-4 rounded-xl border border-red-500/20 bg-red-500/5 text-red-400 text-sm">
              <AlertCircle size={16} className="shrink-0" />
              {error}
            </div>
          )}

          {!loading && !error && visibleMeetings.length === 0 && (
            <div className="py-16 text-center text-slate-600">
              <Calendar size={32} className="mx-auto mb-3 opacity-30" />
              <p className="text-sm">Nenhuma reunião registrada</p>
            </div>
          )}

          {!loading && !error && visibleMeetings.length > 0 && (
            <div className="space-y-3">
              {visibleMeetings.map(meeting => {
                const open = expanded === meeting.id
                const hasSummary = !!(meeting.summary?.client_summary || meeting.summary?.summary)
                const tasks = meeting.summary?.tasks_created ?? []
                const createdTasks = tasks.filter(t => t.status === 'created')
                const minutesStatus = (meeting.summary?.minutes_status || 'DRAFT').toUpperCase()
                return (
                  <div key={meeting.id} className="rounded-xl border border-[#2a2f3e] bg-[#141920] overflow-hidden">
                    <button
                      className="w-full p-4 text-left hover:bg-[#1a1f2e] transition-colors"
                      onClick={() => setExpanded(open ? null : meeting.id)}
                    >
                      <div className="flex items-start justify-between gap-3">
                        <div className="flex-1 min-w-0">
                          <div className="flex flex-wrap items-center gap-1.5 mb-1.5">
                            <span className="text-sm font-semibold text-white leading-snug">{meeting.title}</span>
                            {hasSummary && minutesStatus === 'SENT' && (
                              <span className="px-2 py-0.5 rounded-full text-[10px] bg-emerald-500/20 text-emerald-300 border border-emerald-500/30">
                                Ata enviada
                              </span>
                            )}
                            {hasSummary && minutesStatus !== 'SENT' && (
                              <span className="px-2 py-0.5 rounded-full text-[10px] bg-amber-500/15 text-amber-300 border border-amber-500/30">
                                Aguardando aprovação
                              </span>
                            )}
                            {createdTasks.length > 0 && (
                              <span className="px-2 py-0.5 rounded-full text-[10px] bg-indigo-500/20 text-indigo-400 flex items-center gap-1">
                                <CheckSquare size={9} />
                                {createdTasks.length} tarefa{createdTasks.length !== 1 ? 's' : ''}
                              </span>
                            )}
                            <span className="px-2 py-0.5 rounded-full text-[10px] bg-slate-500/10 text-slate-500 capitalize">
                              {meeting.provider.toLowerCase()}
                            </span>
                            {meeting.transcript_status === 'complete' || meeting.transcript_status === 'ready'
                              ? <span className="px-2 py-0.5 rounded-full text-[10px] bg-green-500/15 text-green-400">transcrição</span>
                              : meeting.transcript_status === 'processing'
                              ? <span className="px-2 py-0.5 rounded-full text-[10px] bg-yellow-500/15 text-yellow-400">transcrevendo</span>
                              : null
                            }
                            {meeting.processing_status === 'done'
                              ? <span className="px-2 py-0.5 rounded-full text-[10px] bg-indigo-500/15 text-indigo-400">analisada</span>
                              : meeting.processing_status === 'processing'
                              ? <span className="px-2 py-0.5 rounded-full text-[10px] bg-yellow-500/15 text-yellow-400">analisando</span>
                              : null
                            }
                          </div>
                          <div className="flex flex-wrap items-center gap-3 text-xs text-slate-500">
                            <span>{fmtDate(meeting.started_at)}</span>
                            {meeting.started_at && <span>{fmtTime(meeting.started_at)}</span>}
                            {meeting.participants.length > 0 && (
                              <span className="flex items-center gap-1">
                                <Users size={10} />
                                {meeting.participants.length} participante{meeting.participants.length !== 1 ? 's' : ''}
                              </span>
                            )}
                          </div>
                        </div>
                        {open
                          ? <ChevronUp   size={15} className="text-slate-500 shrink-0 mt-1" />
                          : <ChevronDown size={15} className="text-slate-500 shrink-0 mt-1" />
                        }
                      </div>
                    </button>

                    {open && (
                      <div className="border-t border-[#2a2f3e] p-4 space-y-4">
                        {meeting.participants.length > 0 && (
                          <div>
                            <p className="text-[10px] font-semibold text-slate-600 uppercase tracking-wider mb-2">Participantes</p>
                            <div className="flex flex-wrap gap-2">
                              {meeting.participants.map((p, i) => (
                                <span key={i} className="px-2.5 py-1 rounded-lg bg-[#1a1f2e] text-xs text-slate-300">
                                  {p.name || p.email || 'Desconhecido'}
                                  {p.role && <span className="text-slate-600 ml-1.5">· {p.role}</span>}
                                </span>
                              ))}
                            </div>
                          </div>
                        )}

                        {meeting.summary ? (
                          <MeetingMinutesPanel
                            meetingId={meeting.id}
                            summary={meeting.summary}
                            onSent={load}
                          />
                        ) : (
                          <div className="space-y-2">
                            <p className="text-xs text-slate-600 italic">Reunião ainda não processada.</p>
                            {(meeting.transcript_status === 'complete' || meeting.transcript_status === 'ready') && (
                              <button
                                onClick={() => triggerAnalyze(meeting.id)}
                                disabled={analyzing === meeting.id}
                                className="flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-indigo-600/20 text-indigo-400 text-xs hover:bg-indigo-600/30 disabled:opacity-50 transition-colors"
                              >
                                {analyzing === meeting.id
                                  ? <Loader2 size={11} className="animate-spin" />
                                  : <Zap size={11} />
                                }
                                Analisar com Claude
                              </button>
                            )}
                            {analyzeErr[meeting.id] && (
                              <p className="text-xs text-red-400">{analyzeErr[meeting.id]}</p>
                            )}
                          </div>
                        )}

                        {tasks.length > 0 && (
                          <div>
                            <p className="text-[10px] font-semibold text-slate-600 uppercase tracking-wider mb-2">Tarefas geradas</p>
                            <ul className="space-y-1.5">
                              {tasks.map((t, i) => (
                                <li key={i} className="flex items-start gap-2 text-sm">
                                  <Link2 size={12} className={`shrink-0 mt-0.5 ${t.status === 'created' ? 'text-indigo-400' : 'text-red-400'}`} />
                                  <span className={t.status === 'created' ? 'text-slate-300' : 'text-slate-500 line-through'}>
                                    {t.title || t.what || '—'}
                                  </span>
                                  {t.status === 'failed' && t.reason && (
                                    <span className="text-[10px] text-red-500 ml-1">({t.reason})</span>
                                  )}
                                </li>
                              ))}
                            </ul>
                          </div>
                        )}
                      </div>
                    )}
                  </div>
                )
              })}
            </div>
          )}
        </>
      )}
    </div>
  )
}
