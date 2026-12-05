import type { NextRequest } from 'next/server'
import { NextResponse } from 'next/server'
import { requireAgencyBffAuth } from '@/lib/bff-auth'

const base = process.env.AGENCY_API_BASE_URL || process.env.NEXT_PUBLIC_API_URL
  || 'https://ecommerce-tracking-ia-production.up.railway.app'
const keyId = /^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/i
type Context = { params: Promise<{ rest?: string[] }> }

async function forward(req: NextRequest, { params }: Context) {
  const { rest = [] } = await params
  const valid = (rest.length === 0 && ['GET', 'POST'].includes(req.method))
    || (rest.length === 1 && req.method === 'DELETE' && keyId.test(rest[0]))
    || (rest.length === 2 && req.method === 'POST' && keyId.test(rest[0]) && rest[1] === 'rotate')
  if (!valid) return NextResponse.json({ error: 'Forbidden' }, { status: 403 })

  const check = await requireAgencyBffAuth({ allowedRoles: ['owner', 'admin'] })
  if (!check.ok) return check.response

  // Core still requires the existing master credential for this global facility.
  const authorization = req.headers.get('authorization')
  if (!authorization?.startsWith('Bearer ')) {
    return NextResponse.json({ error: 'Unauthorized' }, { status: 401 })
  }

  const path = ['/api/v1/api-keys', ...rest].join('/')
  try {
    const upstream = await fetch(new URL(path, base), {
      method: req.method,
      headers: { Authorization: authorization, 'Content-Type': 'application/json' },
      body: req.method === 'POST' ? await req.text() : undefined,
      cache: 'no-store',
      redirect: 'error',
    })
    return new NextResponse(upstream.status === 204 ? null : await upstream.text(), {
      status: upstream.status,
      headers: { 'Cache-Control': 'no-store', 'Content-Type': 'application/json' },
    })
  } catch {
    return NextResponse.json({ error: 'upstream_unavailable' }, { status: 503 })
  }
}

export const GET = forward
export const POST = forward
export const DELETE = forward
