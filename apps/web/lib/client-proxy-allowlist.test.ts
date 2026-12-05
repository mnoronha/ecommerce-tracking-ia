import test from 'node:test'
import assert from 'node:assert/strict'
import {
  buildClientProxyUpstreamPath,
  isClientProxyAllowed,
} from './client-proxy-allowlist.ts'

test('allows read-only analytics & ads GET endpoints', () => {
  assert.equal(isClientProxyAllowed('GET', 'meta-ads', ['overview']), true)
  assert.equal(isClientProxyAllowed('GET', 'google-ads', ['overview']), true)
  assert.equal(isClientProxyAllowed('GET', 'tiktok-ads', ['overview']), true)
  assert.equal(isClientProxyAllowed('GET', 'creatives', []), true)
  assert.equal(isClientProxyAllowed('GET', 'creatives', ['latest-analysis']), true)
  assert.equal(isClientProxyAllowed('GET', 'ga4', ['report']), true)
  assert.equal(isClientProxyAllowed('GET', 'ga4', ['funnel']), true)
  assert.equal(isClientProxyAllowed('GET', 'ga4', ['top-pages']), true)
  assert.equal(isClientProxyAllowed('GET', 'ga4', ['sources']), true)
  assert.equal(isClientProxyAllowed('GET', 'journey', ['by-ad']), true)
  assert.equal(isClientProxyAllowed('GET', 'pacing', []), true)
})

test('allows only explicitly allowlisted internal POST sync/analysis triggers', () => {
  assert.equal(isClientProxyAllowed('POST', 'creatives', ['sync']), true)
  assert.equal(isClientProxyAllowed('POST', 'creatives', ['analyze']), true)
  assert.equal(isClientProxyAllowed('POST', 'journey', ['sync-meta-attribution']), true)
})

test('blocks media writes, admin routes, and arbitrary subpaths', () => {
  assert.equal(isClientProxyAllowed('POST', 'meta-ads', ['overview']), false)
  assert.equal(isClientProxyAllowed('POST', 'meta-ads', ['campaigns']), false)
  assert.equal(isClientProxyAllowed('POST', 'google-ads', ['overview']), false)
  assert.equal(isClientProxyAllowed('POST', 'ga4', ['report']), false)
  assert.equal(isClientProxyAllowed('GET', 'admin', ['clients']), false)
  assert.equal(isClientProxyAllowed('GET', 'meta-ads', ['overview', 'extra']), false)
  assert.equal(isClientProxyAllowed('POST', 'creatives', ['delete']), false)
})

test('builds encoded upstream paths cleanly', () => {
  assert.equal(
    buildClientProxyUpstreamPath('meta-ads', 'dipua', ['overview']),
    '/meta-ads/dipua/overview',
  )
  assert.equal(
    buildClientProxyUpstreamPath('creatives', 'lk-sneakers', []),
    '/creatives/lk-sneakers',
  )
})

test('AI Presence proxy allows its explicit operations and denies external writes', () => {
  const id = '550e8400-e29b-41d4-a716-446655440000'
  assert.equal(isClientProxyAllowed('GET', 'technical', ['pipeline']), true)
  assert.equal(isClientProxyAllowed('GET', 'search-console', ['overview']), true)
  assert.equal(isClientProxyAllowed('POST', 'technical', ['schema', 'issues', id, 'generate']), true)
  assert.equal(isClientProxyAllowed('PATCH', 'search-console', ['opportunities-db', id]), true)
  assert.equal(isClientProxyAllowed('POST', 'technical', ['schema', 'issues', id, 'apply']), false)
  assert.equal(isClientProxyAllowed('POST', 'technical', ['llms-txt', 'apply']), false)
  assert.equal(isClientProxyAllowed('GET', 'content', ['pieces', id]), true)
  assert.equal(isClientProxyAllowed('GET', 'content', ['prefix', 'pieces', id]), false)
  assert.equal(isClientProxyAllowed('POST', 'content', ['documents', 'upload', 'extra']), false)
  assert.equal(isClientProxyAllowed('GET', 'constructor', []), false)
})
