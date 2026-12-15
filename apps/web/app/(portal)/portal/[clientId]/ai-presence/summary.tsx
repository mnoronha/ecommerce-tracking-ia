'use client'

import { useEffect, useState } from 'react'
import type { projectAiPresencePortalSummary } from '@/lib/ai-presence-portal'

type Summary = ReturnType<typeof projectAiPresencePortalSummary>

export default function PresenceSummary({ clientId }: { clientId: string }) {
  const [summary, setSummary] = useState<Summary | null>(null)
  const [error, setError] = useState(false)
  useEffect(() => {
    const controller = new AbortController()
    setSummary(null)
    setError(false)
    fetch(`/api/client-proxy/presence/${encodeURIComponent(clientId)}/portal-summary`, {
      signal: controller.signal,
    }).then(async (response) => {
      if (!response.ok) throw new Error('presence_unavailable')
      setSummary(await response.json())
    }).catch(() => {
      if (!controller.signal.aborted) setError(true)
    })
    return () => controller.abort()
  }, [clientId])

  return (
    <main className="mx-auto max-w-4xl space-y-6 px-6 py-8">
      <h1 className="text-2xl font-semibold">Presença em IA e Google</h1>
      {error ? <p role="alert">Diagnóstico indisponível.</p>
        : !summary ? <p role="status">Carregando diagnóstico…</p>
        : !summary.available ? <p>Aguardando o primeiro diagnóstico.</p>
        : (
          <section className="space-y-3 rounded-xl border p-5">
            <p>Nota geral <strong>{summary.score ?? 'Indisponível'}</strong>{summary.provisional && ' (provisória)'}</p>
            <p>Cobertura <strong>{summary.coverage === null ? 'Indisponível' : `${Math.round(summary.coverage * 100)}%`}</strong></p>
            {summary.finishedAt && <p>Diagnóstico de {new Date(summary.finishedAt).toLocaleDateString('pt-BR', { timeZone: 'America/Sao_Paulo' })}</p>}
            {summary.profilePending && <p>Perfil da Empresa no Google: acesso pendente.</p>}
          </section>
        )}
    </main>
  )
}
