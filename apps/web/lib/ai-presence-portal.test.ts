import assert from 'node:assert/strict'
import test from 'node:test'
import { isClientProxyAllowed } from './client-proxy-allowlist.ts'
import { projectAiPresencePortalSummary } from './ai-presence-portal.ts'

test('portal summary strips internal findings and sensitive check evidence', () => {
  const summary = projectAiPresencePortalSummary({
    audit: { status: 'done', score_total: 70, audit_coverage: 0.8, private: 'internal' },
    checks: [{ check_id: 'local.gbp_complete', status: 'UNKNOWN', evidence_snapshot: { internal: true } }],
    findings: [{ summary: 'internal' }],
    ai_visibility: { appearance_period: { average: 0.5, minimum: 0.25, maximum: 0.75, rounds: [{ private: true }, {}] } },
  })
  assert.deepEqual(summary, {
    available: true, score: 70, coverage: 0.8, provisional: false, finishedAt: null, profilePending: true,
    appearance: { average: 0.5, minimum: 0.25, maximum: 0.75, rounds: 2 },
  })
})

test('portal summary is read-only and does not expose running audits', () => {
  assert.ok(isClientProxyAllowed('GET', 'presence', ['portal-summary']))
  assert.equal(isClientProxyAllowed('POST', 'presence', ['portal-summary']), false)
  assert.deepEqual(projectAiPresencePortalSummary({ audit: { status: 'running' } }), { available: false })
})
