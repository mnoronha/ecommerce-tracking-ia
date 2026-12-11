/**
 * Pure client-portal BFF authorization policy & allowlists (AGENTS.md §2).
 *
 * Kept free of Next.js / Supabase runtime imports so it can be unit-tested
 * directly in isolation (`node --experimental-strip-types --test`).
 *
 * Security invariants:
 *   - Client portal users are strictly READ-ONLY (GET only; zero POST/PUT/PATCH/DELETE).
 *   - Client portal users MUST supply an explicit `clientRef` belonging to their own
 *     assigned client(s) — zero portfolio-wide lists, zero admin routes, zero cross-tenant reads.
 *   - Report listings for portal users are forced server-side to `status=PUBLISHED`.
 *   - Task listings for portal users are filtered server-side to `visibility_scope === 'CLIENT_VISIBLE'`.
 */

export const PORTAL_V1_CLIENT_GET_SUBPATHS: ReadonlySet<string> = new Set([
  'metrics',
  'data-health',
  'truth',
  'health',
  'changes',
  'recommendations',
  'alerts',
  'tasks',
  'reports',
])

const SAFE_IDENT_RE = /^[a-zA-Z0-9._-]+$/

export type ScopedCallerIdentity =
  | { kind: 'agency'; agencyId: string; allowedClientIds: ReadonlySet<string> }
  | { kind: 'portal'; allowedClientIds: ReadonlySet<string> }

export type ScopedAccessDecision =
  | { ok: true }
  | { ok: false; status: 403; error: string }

/**
 * Return true ONLY when a `/api/v1/[...segments]` GET request targets an
 * explicitly allowlisted client-scoped read endpoint safe for portal viewers.
 */
export function isPortalV1GetAllowed(
  segments: string[],
  clientRef: string | null,
): boolean {
  const ref = (clientRef ?? '').trim()
  if (!ref || !SAFE_IDENT_RE.test(ref)) {
    return false
  }

  // Never allow admin or internal operational prefixes
  if (segments.length === 0 || segments[0] === 'admin' || segments[0] === 'jobs') {
    return false
  }

  // 1) GET /api/v1/clients/{clientRef}/{subpath}
  if (
    segments.length === 3 &&
    segments[0] === 'clients' &&
    segments[1] === ref &&
    PORTAL_V1_CLIENT_GET_SUBPATHS.has(segments[2])
  ) {
    return true
  }

  // 2) GET /api/v1/canonical-reports/list?client_id={clientRef}&...
  if (
    segments.length === 2 &&
    segments[0] === 'canonical-reports' &&
    segments[1] === 'list'
  ) {
    return true
  }

  return false
}

/**
 * Enforce server-side query guards for client portal callers so the browser
 * cannot escalate visibility by passing `?status=DRAFT` or omitting filters.
 */
export function applyPortalV1QueryGuards(
  segments: string[],
  upstreamParams: URLSearchParams,
): void {
  const isCanonicalReportList =
    segments.length === 2 &&
    segments[0] === 'canonical-reports' &&
    segments[1] === 'list'

  const isLegacyClientReports =
    segments.length === 3 &&
    segments[0] === 'clients' &&
    segments[2] === 'reports'

  if (isCanonicalReportList || isLegacyClientReports) {
    upstreamParams.set('status', 'PUBLISHED')
  }

  const isClientMetricsOrDataHealth =
    segments.length === 3 &&
    segments[0] === 'clients' &&
    (segments[2] === 'metrics' || segments[2] === 'data-health')

  if (isClientMetricsOrDataHealth) {
    upstreamParams.set('audience', 'portal')
  }
}

/**
 * Filter upstream JSON payloads for portal viewers (defense in depth):
 *   - `/clients/{id}/tasks`: only `CLIENT_VISIBLE` tasks.
 *   - `/canonical-reports/list` & `/clients/{id}/reports`: only `PUBLISHED` items.
 */
export function filterPortalV1ResponseBody(
  segments: string[],
  body: unknown,
): unknown {
  if (!Array.isArray(body)) {
    return body
  }

  if (segments.length === 3 && segments[0] === 'clients' && segments[2] === 'tasks') {
    return body.filter(
      (item) =>
        item !== null &&
        typeof item === 'object' &&
        (item as Record<string, unknown>).visibility_scope === 'CLIENT_VISIBLE',
    )
  }

  const isReportList =
    (segments.length === 2 && segments[0] === 'canonical-reports' && segments[1] === 'list') ||
    (segments.length === 3 && segments[0] === 'clients' && segments[2] === 'reports')

  if (isReportList) {
    return body.filter(
      (item) =>
        item !== null &&
        typeof item === 'object' &&
        (item as Record<string, unknown>).status === 'PUBLISHED',
    )
  }

  return body
}

/**
 * Verify that `clientRef` is permitted for `identity` (either agency or portal).
 */
export function authorizeScopedClientAccess(
  identity: ScopedCallerIdentity,
  clientRef: string | null,
): ScopedAccessDecision {
  const ref = (clientRef ?? '').trim()

  if (identity.kind === 'portal') {
    if (!ref || !SAFE_IDENT_RE.test(ref)) {
      return { ok: false, status: 403, error: 'Forbidden: client scope required' }
    }
    if (identity.allowedClientIds.size === 0) {
      return { ok: false, status: 403, error: 'Forbidden: portal client access required' }
    }
    if (!identity.allowedClientIds.has(ref)) {
      return { ok: false, status: 403, error: 'Forbidden: client scope denied' }
    }
    return { ok: true }
  }

  // Agency identity: if clientRef is present, it must belong to the agency
  if (ref) {
    if (!SAFE_IDENT_RE.test(ref) || !identity.allowedClientIds.has(ref)) {
      return { ok: false, status: 403, error: 'Forbidden: client scope denied' }
    }
  }
  return { ok: true }
}
