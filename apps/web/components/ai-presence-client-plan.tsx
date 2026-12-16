'use client'

import { useState } from 'react'

type Reference = { label: string; url: string }
type Round = { date: string; mentioned: number; own_source: number; total: number }
type Source = { domain: string; name: string; type: string }
type Question = {
  prompt_id: string
  question: string
  theme: string
  priority?: number
  gap: string
  pages: Reference[]
  mean: number | null
  minimum: number | null
  maximum: number | null
  rounds: Round[]
  missed: Array<{ date: string; surface: string; mentions: string[]; sources: Source[]; own_source: boolean }>
}
type Action = {
  id: string
  title: string
  status: 'draft' | 'approved' | 'published'
  prompt_ids: string[]
  briefing: string
  intro?: string
  faq: Array<{ question: string; answer: string }>
  structured_data: Record<string, unknown>
  titles: string[]
  external_notes: string
  external_sources: Reference[]
  approval_note?: string
  review_questions?: string[]
}
export type PresenceClientPlan = { month: string; questions: Question[]; actions: Action[] }

const statuses = { draft: 'Rascunho', approved: 'Aprovado', published: 'Publicado' }
const percent = new Intl.NumberFormat('pt-BR', { style: 'percent', maximumFractionDigits: 1 })
const brDate = (date: string) => date.split('-').reverse().join('/')

function References({ references }: { references: Reference[] }) {
  return references.length > 0 && (
    <ul className="list-disc space-y-1 pl-5">
      {references.map((reference) => (
        <li key={reference.url}>
          <a className="underline underline-offset-2" href={reference.url} target="_blank" rel="noreferrer">
            {reference.label}
          </a>
        </li>
      ))}
    </ul>
  )
}

function Evolution({ question }: { question: Question }) {
  if (!question.rounds.length) return <p>Sem respostas válidas registradas.</p>
  return (
    <div className="space-y-1">
      {question.mean != null && question.minimum != null && question.maximum != null && (
        <p><strong>Média de aparição {percent.format(question.mean)}</strong> · {percent.format(question.minimum)} a {percent.format(question.maximum)}</p>
      )}
      <div className="overflow-x-auto">
        <table className="w-full text-left">
          <thead><tr><th>Rodada</th><th>Menções</th><th>Links do site</th></tr></thead>
          <tbody>
            {question.rounds.map((round) => (
              <tr key={round.date}>
                <td>{brDate(round.date)}</td><td>{round.mentioned}/{round.total}</td><td>{round.own_source}/{round.total}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  )
}

function QuestionCard({ question, compact = false }: { question: Question; compact?: boolean }) {
  const lastDate = question.missed.at(-1)?.date
  const misses = compact ? question.missed.filter((miss) => miss.date === lastDate) : question.missed
  return (
    <article className="space-y-2 rounded-lg border border-slate-700 p-4">
      <h4 className="font-semibold">{question.question}</h4>
      <p>{question.gap}</p>
      <References references={question.pages} />
      {misses.length > 0 && (
        <div className="space-y-2">
          {misses.map((miss, index) => (
            <div key={`${miss.date}-${miss.surface}-${index}`} className="border-t border-slate-700/60 pt-2">
              <p className="font-medium">{brDate(miss.date)} · {miss.surface}</p>
              <p>{miss.mentions.length ? `Menções identificadas: ${miss.mentions.join(', ')}.` : 'Sem nome identificado na triagem.'}</p>
              <p>{miss.sources.length
                ? `Fontes externas: ${miss.sources.slice(0, compact ? 3 : undefined).map((source) => `${source.name} (${source.type})`).join(', ')}.`
                : 'Sem fontes externas registradas.'}</p>
              {miss.own_source && <p>O site do cliente apareceu como link.</p>}
            </div>
          ))}
        </div>
      )}
      {!compact && <Evolution question={question} />}
    </article>
  )
}

function MonthActions({ plan, compact = false }: { plan: PresenceClientPlan; compact?: boolean }) {
  return (
    <div className="space-y-4">
      {!plan.actions.length && <p>Nenhum material disponível para revisão.</p>}
      {plan.actions.map((action) => {
        const targets = plan.questions.filter((question) => action.prompt_ids.includes(question.prompt_id))
        return (
          <article key={action.id} className="space-y-3 rounded-lg border border-slate-700 p-4">
            <h4 className="font-semibold">{action.title} <span className="ml-2 text-xs">{statuses[action.status]}</span></h4>
            <p>{action.briefing}</p>
            {action.approval_note && <p className="font-medium">{action.approval_note}</p>}
            {!compact && (
              <div className="space-y-2">
                {action.review_questions?.map((question) => <p key={question}>{question}</p>)}
                {action.intro && <p>{action.intro}</p>}
                <h5 className="font-semibold">Perguntas frequentes</h5>
                <dl className="space-y-2">{action.faq.map((entry) => (
                  <div key={entry.question}><dt className="font-medium">{entry.question}</dt><dd>{entry.answer}</dd></div>
                ))}</dl>
                <h5 className="font-semibold">JSON-LD para revisão</h5>
                <pre className="overflow-x-auto rounded bg-slate-950 p-3 text-xs">{JSON.stringify(action.structured_data, null, 2)}</pre>
                {action.titles.length > 0 && (
                  <><h5 className="font-semibold">Títulos de produto</h5><ul className="list-disc pl-5">{action.titles.map((title) => <li key={title}>{title}</li>)}</ul></>
                )}
                <h5 className="font-semibold">Fontes externas a buscar</h5>
                <p>{action.external_notes}</p>
                <References references={action.external_sources} />
              </div>
            )}
            <h5 className="font-semibold">Perguntas-alvo e evolução</h5>
            {targets.map((question) => (
              <div key={question.prompt_id} className="space-y-1">
                <p>{question.question}</p>
                <Evolution question={question} />
              </div>
            ))}
          </article>
        )
      })}
    </div>
  )
}

export function PresencePlanReport({ plan }: { plan: PresenceClientPlan }) {
  const priority = plan.questions.filter((question) => question.priority != null)
    .sort((a, b) => (a.priority ?? 0) - (b.priority ?? 0)).slice(0, 3)
  return (
    <section className="space-y-3 text-sm" aria-label="Plano do mês">
      <h3 className="text-base font-semibold">Perguntas prioritárias em que faltou presença</h3>
      {priority.map((question) => <QuestionCard compact key={question.prompt_id} question={question} />)}
      <h3 className="text-base font-semibold">Ações do mês e evolução das perguntas-alvo</h3>
      <p>A evolução descreve as rodadas da amostra e não mede o efeito isolado de cada ação.</p>
      <MonthActions plan={plan} compact />
    </section>
  )
}

export function PresencePlanTabs({ plan }: { plan: PresenceClientPlan }) {
  const [active, setActive] = useState<'questions' | 'actions'>('questions')
  const themes = [...new Set(plan.questions.map((question) => question.theme))]
  return (
    <section className="space-y-4 rounded-xl border border-slate-700 p-5 text-sm text-slate-200">
      <div className="flex gap-2" aria-label="Plano de AI Presence">
        <button type="button" aria-pressed={active === 'questions'} onClick={() => setActive('questions')} className="rounded border border-slate-700 px-3 py-2 aria-pressed:bg-indigo-700">Perguntas perdidas</button>
        <button type="button" aria-pressed={active === 'actions'} onClick={() => setActive('actions')} className="rounded border border-slate-700 px-3 py-2 aria-pressed:bg-indigo-700">Ações do mês</button>
      </div>
      {active === 'questions' ? themes.map((theme) => (
        <section key={theme} className="space-y-2">
          <h3 className="text-base font-semibold">{theme}</h3>
          {plan.questions.filter((question) => question.theme === theme).map((question) => <QuestionCard key={question.prompt_id} question={question} />)}
        </section>
      )) : <><p>Plano de {plan.month.split('-').reverse().join('/')}. Os materiais aguardam revisão conforme seu status.</p><MonthActions plan={plan} /></>}
    </section>
  )
}
