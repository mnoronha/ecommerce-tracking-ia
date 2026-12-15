import { NextRequest, NextResponse } from 'next/server'
import { requireAgencyBffAuth } from '@/lib/bff-auth'

const BASE =
  process.env.AGENCY_API_BASE_URL ||
  process.env.NEXT_PUBLIC_API_URL ||
  'https://ecommerce-tracking-ia-production.up.railway.app'

type Context = { params: Promise<{ clientId: string; rest?: string[] }> }

async function forward(req: NextRequest, { params }: Context) {
  const { clientId, rest = [] } = await params
  const isGet = req.method === 'GET' && rest.length === 0
  const isPatchAction =
    req.method === 'PATCH' && rest.length >= 2 && rest[0] === 'action-queue'
  const isPutEconomics =
    req.method === 'PUT' && rest.length === 1 && rest[0] === 'economics'
  if ((!isGet && !isPatchAction && !isPutEconomics) || !clientId) {
    return NextResponse.json({ error: 'Forbidden' }, { status: 403 })
  }
  if (
    !isGet &&
    (req.headers.get('sec-fetch-site') === 'cross-site' ||
      req.headers.get('content-type')?.split(';')[0] !== 'application/json')
  ) {
    return NextResponse.json({ error: 'Forbidden' }, { status: 403 })
  }

  const access = await requireAgencyBffAuth({
    clientRef: clientId,
    exactPixelId: true,
    allowedRoles: isGet ? undefined : ['owner', 'admin', 'member'],
  })
  if (!access.ok) return access.response

  const key = process.env.AGENCY_API_PLATFORM_KEY
  if (!key) {
    return NextResponse.json({ error: 'Indisponível' }, { status: 503 })
  }

  const path = isGet
    ? `/agency/v1/clients/${encodeURIComponent(clientId)}/command-center`
    : isPutEconomics
      ? `/agency/v1/clients/${encodeURIComponent(clientId)}/economics`
      : `/agency/v1/clients/${encodeURIComponent(clientId)}/action-queue/${rest
          .slice(1)
          .map(encodeURIComponent)
          .join('/')}`

  const upstream = new URL(path, BASE)
  req.nextUrl.searchParams.forEach((v, k) => upstream.searchParams.set(k, v))

  try {
    const response = await fetch(upstream, {
      method: req.method,
      headers: {
        Authorization: `Bearer ${key}`,
        'Content-Type': 'application/json',
      },
      body: isGet ? undefined : await req.text(),
      cache: 'no-store',
      redirect: 'error',
    })
    const payload = await response.json().catch(() => ({ error: 'Operação indisponível' }))
    return NextResponse.json(payload, {
      status: response.status,
      headers: { 'Cache-Control': 'no-store' },
    })
  } catch {
    return NextResponse.json({ error: 'Indisponível' }, { status: 503 })
  }
}

export const GET = forward
export const PATCH = forward
export const PUT = forward
