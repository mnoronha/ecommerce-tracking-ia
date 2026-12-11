import test from 'node:test'
import assert from 'node:assert/strict'
import {
  applyPortalV1QueryGuards,
  authorizeScopedClientAccess,
  filterPortalV1ResponseBody,
  isPortalV1GetAllowed,
} from './portal-auth-policy.ts'
import { isClientProxyAllowed } from './client-proxy-allowlist.ts'

const DIPUA_IDS = new Set([
  '84585b15-acdf-4d07-91b8-e5ae51d22ff5',
  'dipua',
  'dipua-qe5p',
])

const ENUTRI_IDS = new Set([
  'f7731f1b-d132-4a81-ab9d-1bd37c52b8e5',
  'enutri',
  'enutri-4sph',
])

test('portal user can access all 10 dashboard /api/v1 GET routes for own client_id', () => {
  const ownRef = 'dipua-qe5p'
  const allowedRoutes: Array<[string[], string]> = [
    [['clients', ownRef, 'metrics'], ownRef],
    [['clients', ownRef, 'truth'], ownRef],
    [['clients', ownRef, 'health'], ownRef],
    [['clients', ownRef, 'changes'], ownRef],
    [['clients', ownRef, 'recommendations'], ownRef],
    [['clients', ownRef, 'alerts'], ownRef],
    [['clients', ownRef, 'tasks'], ownRef],
    [['clients', ownRef, 'reports'], ownRef],
    [['canonical-reports', 'list'], ownRef],
  ]

  for (const [segments, ref] of allowedRoutes) {
    assert.equal(
      isPortalV1GetAllowed(segments, ref),
      true,
      `Expected portal route to be allowed: /${segments.join('/')}`,
    )
    const decision = authorizeScopedClientAccess(
      { kind: 'portal', allowedClientIds: DIPUA_IDS },
      ref,
    )
    assert.deepEqual(decision, { ok: true })
  }

  // Also works with canonical slug or UUID of the same client
  assert.deepEqual(
    authorizeScopedClientAccess({ kind: 'portal', allowedClientIds: DIPUA_IDS }, 'dipua'),
    { ok: true },
  )
  assert.deepEqual(
    authorizeScopedClientAccess(
      { kind: 'portal', allowedClientIds: DIPUA_IDS },
      '84585b15-acdf-4d07-91b8-e5ae51d22ff5',
    ),
    { ok: true },
  )
})

test('portal user receives 403 when attempting to access another client (cross-tenant isolation)', () => {
  const crossTenantTargets = [
    'enutri',
    'enutri-4sph',
    'f7731f1b-d132-4a81-ab9d-1bd37c52b8e5',
    'lk-sneakers',
    '3e20e8b9-c1b5-449f-bc5c-eb0a00704387',
  ]

  for (const target of crossTenantTargets) {
    const decision = authorizeScopedClientAccess(
      { kind: 'portal', allowedClientIds: DIPUA_IDS },
      target,
    )
    assert.equal(decision.ok, false)
    if (!decision.ok) {
      assert.equal(decision.status, 403)
      assert.equal(decision.error, 'Forbidden: client scope denied')
    }
  }
})

test('portal user with no client bindings or missing clientRef is denied with 403', () => {
  const noAccess = authorizeScopedClientAccess(
    { kind: 'portal', allowedClientIds: new Set() },
    'dipua-qe5p',
  )
  assert.equal(noAccess.ok, false)
  if (!noAccess.ok) assert.equal(noAccess.status, 403)

  const missingRef = authorizeScopedClientAccess(
    { kind: 'portal', allowedClientIds: DIPUA_IDS },
    null,
  )
  assert.equal(missingRef.ok, false)
  if (!missingRef.ok) assert.equal(missingRef.status, 403)
})

test('blocks admin, portfolio-wide, internal agency, and settings /api/v1 GET routes for portal users', () => {
  const blockedRoutes: Array<[string[], string | null]> = [
    [['clients'], null],
    [['admin', 'health-details'], null],
    [['admin', 'pipeline-audit'], 'dipua-qe5p'],
    [['jobs'], null],
    [['jobs', '123'], 'dipua-qe5p'],
    [['clients', 'dipua-qe5p', 'context-bundle'], 'dipua-qe5p'],
    [['clients', 'dipua-qe5p', 'learning-candidates'], 'dipua-qe5p'],
    [['clients', 'dipua-qe5p', 'meetings'], 'dipua-qe5p'],
    [['clients', 'dipua-qe5p', 'meeting-context'], 'dipua-qe5p'],
    [['clients', 'dipua-qe5p', 'diagnoses'], 'dipua-qe5p'],
    [['canonical-reports', 'delivery-settings'], 'dipua-qe5p'],
    [['canonical-reports', 'rep-1', 'artifact'], 'dipua-qe5p'],
    [['canonical-reports', 'rep-1', 'deliveries'], 'dipua-qe5p'],
    [['canonical-reports', 'rep-1', 'analysis-request'], 'dipua-qe5p'],
    [['canonical-reports', 'analysis-requests', 'pending'], 'dipua-qe5p'],
    [['canonical-reports', 'list'], null], // missing client_id must be rejected
    [['clients', 'enutri-4sph', 'metrics'], 'dipua-qe5p'], // path/ref mismatch rejected
  ]

  for (const [segments, ref] of blockedRoutes) {
    assert.equal(
      isPortalV1GetAllowed(segments, ref),
      false,
      `Expected portal route to be BLOCKED: /${segments.join('/')} (ref=${ref})`,
    )
  }
})

test('forces status=PUBLISHED server-side for portal report queries and filters response bodies', () => {
  const canonicalParams = new URLSearchParams({ client_id: 'dipua-qe5p', status: 'DRAFT' })
  applyPortalV1QueryGuards(['canonical-reports', 'list'], canonicalParams)
  assert.equal(canonicalParams.get('status'), 'PUBLISHED')

  const legacyParams = new URLSearchParams({ status: 'READY_FOR_REVIEW' })
  applyPortalV1QueryGuards(['clients', 'dipua-qe5p', 'reports'], legacyParams)
  assert.equal(legacyParams.get('status'), 'PUBLISHED')

  // Metrics & data-health force audience=portal server-side (preventing ?audience=agency spoofing)
  const metricsParams = new URLSearchParams({ period: '7d', audience: 'agency' })
  applyPortalV1QueryGuards(['clients', 'dipua-qe5p', 'metrics'], metricsParams)
  assert.equal(metricsParams.get('status'), null)
  assert.equal(metricsParams.get('audience'), 'portal')

  const dhParams = new URLSearchParams({ days: '30', audience: 'agency' })
  applyPortalV1QueryGuards(['clients', 'dipua-qe5p', 'data-health'], dhParams)
  assert.equal(dhParams.get('audience'), 'portal')
  assert.equal(isPortalV1GetAllowed(['clients', 'dipua-qe5p', 'data-health'], 'dipua-qe5p'), true)

  // Task response filtering strips INTERNAL_ONLY tasks
  const filteredTasks = filterPortalV1ResponseBody(['clients', 'dipua-qe5p', 'tasks'], [
    { id: 't1', title: 'Public task', visibility_scope: 'CLIENT_VISIBLE' },
    { id: 't2', title: 'Internal ops task', visibility_scope: 'INTERNAL_ONLY' },
  ]) as Array<{ id: string }>
  assert.deepEqual(filteredTasks.map((t) => t.id), ['t1'])

  // Report response filtering strips non-PUBLISHED reports (defense in depth)
  const filteredReports = filterPortalV1ResponseBody(['canonical-reports', 'list'], [
    { report_id: 'r1', status: 'PUBLISHED' },
    { report_id: 'r2', status: 'READY_FOR_REVIEW' },
    { report_id: 'r3', status: 'DRAFT' },
  ]) as Array<{ report_id: string }>
  assert.deepEqual(filteredReports.map((r) => r.report_id), ['r1'])
})

test('client-proxy GET routes are allowed for portal dashboard while POST triggers remain agency-only', () => {
  assert.equal(isClientProxyAllowed('GET', 'pacing', []), true)
  assert.equal(isClientProxyAllowed('GET', 'ga4', ['report']), true)
  assert.equal(isClientProxyAllowed('GET', 'ga4', ['funnel']), true)
  assert.equal(isClientProxyAllowed('GET', 'ga4', ['top-pages']), true)
  assert.equal(isClientProxyAllowed('GET', 'ga4', ['sources']), true)
  assert.equal(isClientProxyAllowed('GET', 'meta-ads', ['overview']), true)
  assert.equal(isClientProxyAllowed('GET', 'google-ads', ['overview']), true)
  assert.equal(isClientProxyAllowed('GET', 'tiktok-ads', ['overview']), true)
})

test('agency caller retains full own-agency access and cross-agency isolation', () => {
  const agencyClients = new Set([...DIPUA_IDS, ...ENUTRI_IDS])
  assert.deepEqual(
    authorizeScopedClientAccess(
      { kind: 'agency', agencyId: 'ag-1', allowedClientIds: agencyClients },
      'dipua-qe5p',
    ),
    { ok: true },
  )
  assert.deepEqual(
    authorizeScopedClientAccess(
      { kind: 'agency', agencyId: 'ag-1', allowedClientIds: agencyClients },
      null,
    ),
    { ok: true },
  )
  const crossAgency = authorizeScopedClientAccess(
    { kind: 'agency', agencyId: 'ag-1', allowedClientIds: agencyClients },
    'other-agency-client',
  )
  assert.equal(crossAgency.ok, false)
  if (!crossAgency.ok) assert.equal(crossAgency.status, 403)
})
