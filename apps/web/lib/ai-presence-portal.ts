export function isAiPresencePortalEnabled(): boolean {
  return process.env.AI_PRESENCE_PORTAL_ENABLED === 'true'
}

type Dictionary = Record<string, unknown>

function asObject(value: unknown): Dictionary {
  return value && typeof value === 'object' && !Array.isArray(value) ? value as Dictionary : {}
}

export function projectAiPresencePortalSummary(payload: unknown) {
  const source = asObject(payload)
  const audit = asObject(source.audit)
  if (audit.status !== 'done') return { available: false as const }

  const checks = Array.isArray(source.checks) ? source.checks.map(asObject) : []
  const profile = checks.find((check) => check.check_id === 'local.gbp_complete')
  const period = asObject(asObject(source.ai_visibility).appearance_period)
  return {
    available: true as const,
    score: typeof audit.score_total === 'number' ? audit.score_total : null,
    appearance: typeof period.average === 'number' && typeof period.minimum === 'number'
      && typeof period.maximum === 'number' && Array.isArray(period.rounds)
      ? { average: period.average, minimum: period.minimum, maximum: period.maximum, rounds: period.rounds.length }
      : null,
    coverage: typeof audit.audit_coverage === 'number' ? audit.audit_coverage : null,
    provisional: audit.score_is_provisional === true,
    finishedAt: typeof audit.finished_at === 'string' ? audit.finished_at : null,
    profilePending: profile?.status === 'UNKNOWN',
  }
}
