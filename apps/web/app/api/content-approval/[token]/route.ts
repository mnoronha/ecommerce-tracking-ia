import type { NextRequest } from 'next/server'
import { NextResponse } from 'next/server'

const base = process.env.AGENCY_API_BASE_URL || process.env.NEXT_PUBLIC_API_URL
  || 'https://ecommerce-tracking-ia-production.up.railway.app'

type Context = { params: Promise<{ token: string }> }

async function forward(req: NextRequest, { params }: Context) {
  const { token } = await params
  // The Core validates the capability token, expiry and approval state.
  if (!/^[A-Za-z0-9_-]{43}$/.test(token)) {
    return NextResponse.json({ error: 'Invalid approval link' }, { status: 404 })
  }
  try {
    const upstream = await fetch(new URL('/content/approve/' + token, base), {
      method: req.method,
      headers: { 'Content-Type': 'application/json' },
      body: req.method === 'POST' ? await req.text() : undefined,
      cache: 'no-store',
      redirect: 'error',
    })
    return NextResponse.json(await upstream.json(), {
      status: upstream.status,
      headers: { 'Cache-Control': 'no-store' },
    })
  } catch {
    return NextResponse.json({ error: 'upstream_unavailable' }, { status: 503 })
  }
}

export const GET = forward
export const POST = forward
