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
  const isPut = req.method === 'PUT' && rest.length === 0
  const isSimulate = req.method === 'POST' && rest.length === 1 && rest[0] === 'simulate'

  if ((!isGet && !isPut && !isSimulate) || !clientId) {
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

  const path = isSimulate
    ? `/agency/v1/clients/${encodeURIComponent(clientId)}/monthly-plan/simulate`
    : `/agency/v1/clients/${encodeURIComponent(clientId)}/monthly-plan`

  const upstream = new URL(path, BASE)
  req.nextUrl.searchParams.forEach((v, k) => upstream.searchParams.set(k, v))

  const res = await fetch(upstream.toString(), {
    method: req.method,
    headers: {
      Authorization: `Bearer ${key}`,
      'Content-Type': 'application/json',
    },
    body: isGet ? undefined : await req.text(),
    cache: 'no-store',
  })

  const text = await res.text()
  return new NextResponse(text, {
    status: res.status,
    headers: { 'Content-Type': 'application/json' },
  })
}

export const GET = forward
export const PUT = forward
export const POST = forward
