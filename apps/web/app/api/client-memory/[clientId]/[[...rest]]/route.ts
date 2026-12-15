import { NextRequest, NextResponse } from 'next/server'
import { requireAgencyBffAuth } from '@/lib/bff-auth'

const base = process.env.AGENCY_API_BASE_URL || process.env.NEXT_PUBLIC_API_URL
  || 'https://ecommerce-tracking-ia-production.up.railway.app'
const itemId = /^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i
type Context = { params: Promise<{ clientId: string; rest?: string[] }> }

async function forward(req: NextRequest, { params }: Context) {
  const { clientId, rest = [] } = await params
  const reading = req.method === 'GET'
  const allowed = rest.length === 0 && (reading || req.method === 'POST')
    || rest.length === 1 && req.method === 'PUT' && itemId.test(rest[0])
    || rest.length === 2 && req.method === 'POST' && itemId.test(rest[0]) && rest[1] === 'expire'
  if (!allowed || !clientId) return NextResponse.json({ error: 'Forbidden' }, { status: 403 })
  if (!reading && (req.headers.get('sec-fetch-site') === 'cross-site'
    || req.headers.get('content-type')?.split(';')[0] !== 'application/json')) {
    return NextResponse.json({ error: 'Forbidden' }, { status: 403 })
  }

  const access = await requireAgencyBffAuth({
    clientRef: clientId,
    exactPixelId: true,
    allowedRoles: reading ? undefined : ['owner', 'admin', 'member'],
  })
  if (!access.ok) return access.response
  const key = process.env.AGENCY_API_PLATFORM_KEY
  if (!key) return NextResponse.json({ error: 'Indisponível' }, { status: 503 })

  const path = ['/agency/v1/clients', encodeURIComponent(clientId), 'memory', ...rest].join('/')
  const upstream = new URL(path, base)
  if (reading) upstream.searchParams.set('include_expired', 'true')
  try {
    const response = await fetch(upstream, {
      method: req.method,
      headers: { Authorization: `Bearer ${key}`, 'Content-Type': 'application/json' },
      body: reading ? undefined : await req.text(),
      cache: 'no-store',
      redirect: 'error',
    })
    const payload = response.ok ? await response.json() : { error: 'Operação indisponível' }
    return NextResponse.json(payload, {
      status: response.status,
      headers: { 'Cache-Control': 'no-store' },
    })
  } catch {
    return NextResponse.json({ error: 'Indisponível' }, { status: 503 })
  }
}

export const GET = forward
export const POST = forward
export const PUT = forward
