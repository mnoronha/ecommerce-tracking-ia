/**
 * Authenticated BFF proxy for client analytics & ads endpoints:
 *   /api/client-proxy/[domain]/[clientId]/[[...rest]]
 *
 * Enforces:
 *   1. Path traversal / unsafe segment validation (400)
 *   2. Strict domain + subpath + HTTP method allowlist (403)
 *   3. Server-side Supabase Auth + agency_members + client scope check via
 *      `requireAgencyBffAuth({ clientRef: clientId, exactPixelId: agencyOnly })` (401 / 403)
 *   4. Server-side `Authorization: Bearer ${AGENCY_API_PLATFORM_KEY}` injection
 *      (key is never exposed to the browser)
 */
import type { NextRequest } from 'next/server'
import { NextResponse } from 'next/server'
import { isAiPresencePortalEnabled, projectAiPresencePortalSummary } from '@/lib/ai-presence-portal'
import {
  hasUnsafePathSegments,
  requireAgencyBffAuth,
  requireClientReadBffAuth,
  verifyAgencyClientAccess,
} from '@/lib/bff-auth'
import {
  buildClientProxyUpstreamPath,
  isClientProxyAllowed,
  type ClientProxyMethod,
} from '@/lib/client-proxy-allowlist'

const _BASE =
  process.env.AGENCY_API_BASE_URL ||
  process.env.NEXT_PUBLIC_API_URL ||
  'https://ecommerce-tracking-ia-production.up.railway.app'

interface RouteParams {
  domain: string
  clientId: string
  rest?: string[]
}

async function handleProxy(
  req: NextRequest,
  method: ClientProxyMethod,
  paramsPromise: Promise<RouteParams>,
) {
  const { domain, clientId, rest = [] } = await paramsPromise
  const allSegments = [domain, clientId, ...rest]

  if (hasUnsafePathSegments(allSegments)) {
    return NextResponse.json({ error: 'Invalid path' }, { status: 400 })
  }

  if (!isClientProxyAllowed(method, domain, rest)) {
    return NextResponse.json({ error: 'Forbidden' }, { status: 403 })
  }

  const presencePortal = domain === 'presence' && rest.join('/') === 'portal-summary'
  if (presencePortal && !isAiPresencePortalEnabled()) {
    return NextResponse.json({ error: 'Not found' }, { status: 404 })
  }

  // Internal modules and GA4's agency tabs require an agency session.
  const agencyOnly = ['technical', 'search-console', 'content'].includes(domain)
    || (domain === 'presence' && !presencePortal)
    || (domain === 'ga4' && ['ai-traffic', 'audience'].includes(rest[0]))
  const check =
    method === 'GET' && !agencyOnly
      ? await requireClientReadBffAuth({ clientRef: clientId })
      : await requireAgencyBffAuth({ clientRef: clientId, exactPixelId: agencyOnly && domain !== 'presence' })
  if (!check.ok) return check.response

  const key = process.env.AGENCY_API_PLATFORM_KEY || ''
  const upstreamPath = buildClientProxyUpstreamPath(domain, clientId, presencePortal ? ['latest'] : rest)
  const upstream = new URL(upstreamPath, _BASE)
  if (!presencePortal) req.nextUrl.searchParams.forEach((v, k) => upstream.searchParams.set(k, v))

  const headers: Record<string, string> = {
    Authorization: `Bearer ${key}`,
  }

  const init: RequestInit = {
    method,
    headers,
    cache: 'no-store',
  }

  if (method !== 'GET') {
    const rawBody = await req.arrayBuffer()
    if (rawBody.byteLength) {
      headers['Content-Type'] = req.headers.get('content-type') || 'application/json'
      init.body = rawBody
    }
  }

  try {
    const res = await fetch(upstream.toString(), { ...init, redirect: 'error' })
    if (presencePortal) {
      if (!res.ok) return NextResponse.json({ error: 'presence_unavailable' }, { status: res.status })
      const payload = await res.json()
      const resolvedId: unknown = payload?.client?.id
      const allowed = typeof resolvedId === 'string' && (
        'kind' in check.auth && check.auth.kind === 'portal'
          ? check.auth.allowedClientIds.has(resolvedId)
          : await verifyAgencyClientAccess(check.auth.agencyId, resolvedId)
      )
      if (!allowed) return NextResponse.json({ error: 'Forbidden' }, { status: 403 })
      return NextResponse.json(projectAiPresencePortalSummary(payload), {
        headers: { 'Cache-Control': 'no-store' },
      })
    }
    const contentType = res.headers.get('content-type') || ''
    const contentDisposition = res.headers.get('content-disposition') || ''
    const isFileDownload =
      res.ok &&
      (contentDisposition.toLowerCase().includes('attachment') ||
        contentType.includes('text/csv') ||
        contentType.includes('spreadsheetml'))

    if (isFileDownload) {
      const buf = await res.arrayBuffer()
      const passHeaders = new Headers({
        'Content-Type': contentType || 'application/octet-stream',
        'Cache-Control': 'no-store',
      })
      if (contentDisposition) passHeaders.set('Content-Disposition', contentDisposition)
      const rowCount = res.headers.get('x-export-row-count')
      if (rowCount) passHeaders.set('X-Export-Row-Count', rowCount)
      return new NextResponse(buf, { status: res.status, headers: passHeaders })
    }

    const body = await res.json().catch(() => null)
    return res.status === 204 ? new NextResponse(null, { status: 204 }) : NextResponse.json(body, { status: res.status })
  } catch {
    return NextResponse.json({ error: 'upstream_unavailable' }, { status: 503 })
  }
}

export async function GET(
  req: NextRequest,
  { params }: { params: Promise<RouteParams> },
) {
  return handleProxy(req, 'GET', params)
}

export async function POST(
  req: NextRequest,
  { params }: { params: Promise<RouteParams> },
) {
  return handleProxy(req, 'POST', params)
}

export async function PATCH(
  req: NextRequest,
  { params }: { params: Promise<RouteParams> },
) {
  return handleProxy(req, 'PATCH', params)
}

export async function PUT(req: NextRequest, { params }: { params: Promise<RouteParams> }) {
  return handleProxy(req, 'PUT', params)
}

export async function DELETE(req: NextRequest, { params }: { params: Promise<RouteParams> }) {
  return handleProxy(req, 'DELETE', params)
}
