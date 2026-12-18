/**
 * Strict domain + subpath allowlist for the authenticated client BFF proxy
 * (`/api/client-proxy/[domain]/[clientId]/[[...rest]]`).
 *
 * Security invariants (AGENTS.md §§ 2-4):
 *   - Only explicitly listed read-only analytics/reporting routes and safe
 *     internal sync/analysis triggers are permitted.
 *   - Zero media writes or arbitrary path forwarding. Report approval has a
 *     separate owner/admin and tenant gate in the proxy handler.
 */

export type ClientProxyMethod = 'GET' | 'POST' | 'PATCH' | 'PUT' | 'DELETE'

const GET_ALLOWLIST: Record<string, ReadonlySet<string>> = {
  'meta-ads':   new Set(['overview']),
  'google-ads': new Set(['overview']),
  'tiktok-ads': new Set(['overview']),
  creatives:    new Set(['', 'latest-analysis']),
  ga4:          new Set(['report', 'funnel', 'top-pages', 'sources', 'ai-traffic', 'audience']),
  journey:      new Set(['by-ad']),
  pacing:       new Set(['']),
  annotations:  new Set(['']),
  technical:    new Set(['pipeline', 'schema/audit/latest', 'llms-txt', 'robots', 'pending', 'history', 'onboarding', 'time-logs', 'prompt-templates']),
  presence:     new Set(['latest', 'report', 'export', 'portal-summary']),
  'search-console': new Set(['overview', 'snapshots', 'opportunities', 'opportunities-db', 'ai-overviews']),
}

const POST_ALLOWLIST: Record<string, ReadonlySet<string>> = {
  creatives: new Set(['sync', 'analyze']),
  journey:   new Set(['sync-meta-attribution']),
  annotations: new Set(['']),
  technical: new Set(['schema/audit', 'prompts/seed', 'time-logs']),
  presence:  new Set(['audits/run', 'report/approval']),
  'search-console': new Set(['sync', 'backfill']),
}

export function isClientProxyAllowed(
  method: ClientProxyMethod,
  domain: string,
  rest: string[] = [],
): boolean {
  const subpath = rest.join('/')
  const uuid = '[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}'
  if (domain === 'content') {
    const matches = (pattern: string) => new RegExp('^(?:' + pattern + ')$', 'i').test(subpath)
    switch (method) {
      case 'GET':
        return matches('knowledge-base|documents|briefings|pieces|approvals|costs|documents/' + uuid + '/status|briefings/' + uuid + '|pieces/' + uuid)
      case 'POST':
        return matches('documents(?:/upload)?|briefings|documents/' + uuid + '/index|briefings/' + uuid + '/generate|pieces/' + uuid + '/(?:factcheck|regen|send-for-approval)')
      case 'PUT':
        return subpath === 'knowledge-base'
      case 'PATCH':
        return matches('(?:briefings|pieces)/' + uuid)
      case 'DELETE':
        return matches('documents/' + uuid)
    }
  }
  if (method === 'DELETE') {
    return domain === 'annotations' && new RegExp('^' + uuid + '$', 'i').test(subpath)
  }
  if (method === 'PUT') return false
  if (method === 'PATCH') {
    return (domain === 'technical' && (subpath === 'onboarding' || new RegExp('^optimizations/' + uuid + '$', 'i').test(subpath)))
      || (domain === 'search-console' && new RegExp('^opportunities-db/' + uuid + '$', 'i').test(subpath))
  }
  if (method === 'POST' && domain === 'technical' && new RegExp('^schema/issues/' + uuid + '/generate$', 'i').test(subpath)) {
    return true
  }
  const table = method === 'GET' ? GET_ALLOWLIST : POST_ALLOWLIST
  return Object.hasOwn(table, domain) && table[domain].has(subpath)
}

export function buildClientProxyUpstreamPath(
  domain: string,
  clientId: string,
  rest: string[] = [],
): string {
  const encodedClient = encodeURIComponent(clientId)
  const suffix = rest.length > 0 ? `/${rest.map(encodeURIComponent).join('/')}` : ''
  return `/${domain}/${encodedClient}${suffix}`
}
