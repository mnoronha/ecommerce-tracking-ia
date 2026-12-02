/**
 * Authenticated BFF proxy for client analytics & ads endpoints:
 *   /api/client-proxy/[domain]/[clientId]/[[...rest]]
 *
 * Enforces:
 *   1. Path traversal / unsafe segment validation (400)
 *   2. Strict domain + subpath + HTTP method allowlist (403)
 *   3. Server-side Supabase Auth + agency_members + client scope check via
 *      `requireAgencyBffAuth({ clientRef: clientId })` (401 / 403)
 *   4. Server-side `Authorization: Bearer ${AGENCY_API_PLATFORM_KEY}` injection
 *      (key is never exposed to the browser)
 */
import type { NextRequest } from 'next/server'
import { NextResponse } from 'next/server'
import {
  hasUnsafePathSegments,
  requireAgencyBffAuth,
  requireClientReadBffAuth,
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

  // GET allows authenticated agency members (own agency clients) AND portal users
  // (strictly own client). POST triggers remain agency-only.
  const check =
    method === 'GET'
      ? await requireClientReadBffAuth({ clientRef: clientId })
      : await requireAgencyBffAuth({ clientRef: clientId })
  if (!check.ok) return check.response

  const key = process.env.AGENCY_API_PLATFORM_KEY || ''
  const upstreamPath = buildClientProxyUpstreamPath(domain, clientId, rest)
  const upstream = new URL(upstreamPath, _BASE)
  req.nextUrl.searchParams.forEach((v, k) => upstream.searchParams.set(k, v))

  const headers: Record<string, string> = {
    Authorization: `Bearer ${key}`,
  }

  const init: RequestInit = {
    method,
    headers,
    cache: 'no-store',
  }

  if (method === 'POST') {
    const rawBody = await req.text().catch(() => '')
    if (rawBody) {
      headers['Content-Type'] = req.headers.get('content-type') || 'application/json'
      init.body = rawBody
    }
  }

  try {
    const res = await fetch(upstream.toString(), init)
    const body = await res.json().catch(() => null)
    return NextResponse.json(body, { status: res.status })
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
