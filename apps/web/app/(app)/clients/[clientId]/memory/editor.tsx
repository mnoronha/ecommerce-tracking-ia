'use client'

import { FormEvent, useEffect, useState } from 'react'

const types = { decision: 'Decisão', restriction: 'Restrição', seasonality: 'Sazonalidade', learning: 'Aprendizado' }
const scopes = { account: 'Conta', campaign: 'Campanha', category: 'Categoria', product: 'Produto', rule: 'Regra' }

type Draft = {
  type: keyof typeof types
  scope: keyof typeof scopes
  scope_key: string | null
  text: string
  reason: string
  valid_from: string
  valid_until: string | null
  obsidian_link: string | null
}
type Item = Draft & { id: string; source: string; expired_at: string | null }

const field = 'block w-full rounded-md border border-slate-700 bg-[#0f1117] px-3 py-2 text-white'
const action = 'rounded-md border border-slate-600 px-3 py-2 text-sm text-slate-100 disabled:opacity-50'

function newDraft(): Draft {
  return {
    type: 'decision', scope: 'account', scope_key: null, text: '', reason: '',
    valid_from: new Intl.DateTimeFormat('sv-SE', { timeZone: 'America/Sao_Paulo' }).format(new Date()),
    valid_until: null, obsidian_link: null,
  }
}

export function ClientMemoryEditor({ clientId }: { clientId: string }) {
  const endpoint = `/api/client-memory/${encodeURIComponent(clientId)}`
  const [items, setItems] = useState<Item[] | null>(null)
  const [draft, setDraft] = useState<Draft>(newDraft)
  const [editing, setEditing] = useState<Item | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')

  useEffect(() => {
    const controller = new AbortController()
    fetch(endpoint, { signal: controller.signal, cache: 'no-store' })
      .then(async response => {
        if (!response.ok) throw new Error()
        setItems(await response.json())
      })
      .catch(() => {
        if (!controller.signal.aborted) setError('Não foi possível carregar a memória deste cliente.')
      })
    return () => controller.abort()
  }, [endpoint])

  function change<K extends keyof Draft>(key: K, value: Draft[K]) {
    setDraft(current => ({ ...current, [key]: value }))
  }

  function reset() {
    setEditing(null)
    setDraft(newDraft())
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    await persist(editing ? `/${editing.id}` : '', editing ? 'PUT' : 'POST', {
      type: draft.type, scope: draft.scope, scope_key: draft.scope === 'account' ? null : draft.scope_key,
      text: draft.text, reason: draft.reason, valid_from: draft.valid_from, valid_until: draft.valid_until,
      obsidian_link: draft.obsidian_link, source: editing?.source ?? 'team',
    })
  }

  async function persist(path: string, method: 'POST' | 'PUT', body: object) {
    setBusy(true)
    setError('')
    setNotice('')
    try {
      const response = await fetch(endpoint + path, {
        method, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body),
      })
      if (response.status === 422) {
        setError('Confira a validade, a referência de escopo e o link. O texto não pode conter dados pessoais.')
        return
      }
      if (!response.ok) throw new Error()
      const saved: Item = await response.json()
      setItems(previous => [saved, ...(previous ?? []).filter(item => item.id !== saved.id)])
      if (!path.endsWith('/expire') || editing?.id === saved.id) reset()
      setNotice(path.endsWith('/expire') ? 'Item expirado.' : 'Item salvo.')
    } catch {
      setError('Não foi possível salvar a alteração. Tente novamente.')
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="mx-auto max-w-5xl space-y-6 p-6 text-slate-200">
      <h1 className="text-2xl font-bold text-white">Memória do cliente</h1>
      {error && <p role="alert" className="text-sm text-rose-300">{error}</p>}
      {notice && <p role="status" className="text-sm text-emerald-300">{notice}</p>}
      <div className="grid gap-6 lg:grid-cols-2">
        <form onSubmit={submit} className="space-y-3 rounded-xl border border-slate-800 bg-[#151b27] p-5">
          <h2 className="font-semibold text-white">{editing ? 'Editar item' : 'Novo item'}</h2>
          <fieldset disabled={busy || !items} className="space-y-3">
            <label className="block text-sm">Tipo
              <select className={field} value={draft.type} onChange={event => change('type', event.target.value as Draft['type'])}>
                {Object.entries(types).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
              </select>
            </label>
            <label className="block text-sm">Escopo
              <select className={field} value={draft.scope} onChange={event => change('scope', event.target.value as Draft['scope'])}>
                {Object.entries(scopes).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
              </select>
            </label>
            {draft.scope !== 'account' && <label className="block text-sm">Identificador no escopo
              <input className={field} required maxLength={180} value={draft.scope_key ?? ''} onChange={event => change('scope_key', event.target.value)} />
            </label>}
            <label className="block text-sm">Registro
              <textarea className={field} required maxLength={800} value={draft.text} onChange={event => change('text', event.target.value)} />
            </label>
            <label className="block text-sm">Motivo
              <textarea className={field} required maxLength={800} value={draft.reason} onChange={event => change('reason', event.target.value)} />
            </label>
            <div className="grid grid-cols-2 gap-3">
              <label className="text-sm">Válido a partir de
                <input className={field} required type="date" value={draft.valid_from} onChange={event => change('valid_from', event.target.value)} />
              </label>
              <label className="text-sm">Válido até
                <input className={field} type="date" min={draft.valid_from} value={draft.valid_until ?? ''} onChange={event => change('valid_until', event.target.value || null)} />
              </label>
            </div>
            <label className="block text-sm">Link do Obsidian (opcional)
              <input className={field} type="url" maxLength={400} value={draft.obsidian_link ?? ''} onChange={event => change('obsidian_link', event.target.value || null)} />
            </label>
            <div className="flex gap-2">
              <button type="submit" className={action}>{busy ? 'Salvando…' : 'Salvar'}</button>
              {editing && <button type="button" className={action} onClick={reset}>Cancelar</button>}
            </div>
          </fieldset>
        </form>
        <section className="space-y-3" aria-label="Registros de memória">
          <h2 className="font-semibold text-white">Registros</h2>
          {!items && !error && <p role="status">Carregando…</p>}
          {items?.length === 0 && <p className="text-sm text-slate-400">Nenhum registro cadastrado.</p>}
          {items?.map(item => (
            <article key={item.id} className="space-y-2 rounded-xl border border-slate-800 bg-[#151b27] p-4">
              <p className="text-xs text-slate-400">{types[item.type]} · {scopes[item.scope]}{item.scope_key ? ` · ${item.scope_key}` : ''}</p>
              <h3 className="whitespace-pre-wrap font-medium text-white">{item.text}</h3>
              <p className="whitespace-pre-wrap text-sm">{item.reason}</p>
              <p className="text-xs text-slate-400">
                {item.expired_at ? 'Expirado' : `Desde ${item.valid_from}${item.valid_until ? ` até ${item.valid_until}` : ''}`}
              </p>
              {!item.expired_at && (
                <div className="flex gap-2">
                  <button className={action} disabled={busy} onClick={() => { setEditing(item); setDraft(item); setNotice('') }}>Editar</button>
                  <button className={action} disabled={busy} onClick={() => {
                    if (window.confirm('Expirar este item de memória?')) void persist(`/${item.id}/expire`, 'POST', {})
                  }}>Expirar</button>
                </div>
              )}
            </article>
          ))}
        </section>
      </div>
    </div>
  )
}
