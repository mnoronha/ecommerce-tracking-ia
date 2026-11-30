/**
 * Strict domain + subpath allowlist for the authenticated client BFF proxy
 * (`/api/client-proxy/[domain]/[clientId]/[[...rest]]`).
 *
 * Security invariants (AGENTS.md §§ 2-4):
 *   - Only explicitly listed read-only analytics/reporting routes and safe
 *     internal sync/analysis triggers are permitted.
 *   - Zero media writes, zero admin routes, zero arbitrary path forwarding.
 */

export type ClientProxyMethod = 'GET' | 'POST'

const GET_ALLOWLIST: Record<string, ReadonlySet<string>> = {
  'meta-ads':   new Set(['overview']),
  'google-ads': new Set(['overview']),
  'tiktok-ads': new Set(['overview']),
  creatives:    new Set(['', 'latest-analysis']),
  ga4:          new Set(['report', 'funnel', 'top-pages', 'sources']),
  journey:      new Set(['by-ad']),
  pacing:       new Set(['']),
}

const POST_ALLOWLIST: Record<string, ReadonlySet<string>> = {
  creatives: new Set(['sync', 'analyze']),
  journey:   new Set(['sync-meta-attribution']),
}

export function isClientProxyAllowed(
  method: ClientProxyMethod,
  domain: string,
  rest: string[] = [],
): boolean {
  const table = method === 'GET' ? GET_ALLOWLIST : POST_ALLOWLIST
  const allowedSubpaths = table[domain]
  if (!allowedSubpaths) return false
  const subpath = rest.join('/')
  return allowedSubpaths.has(subpath)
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
