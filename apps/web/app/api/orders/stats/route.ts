import { NextRequest, NextResponse } from 'next/server'
import { createClient } from '@supabase/supabase-js'
import { requireClientReadBffAuth } from '@/lib/bff-auth'

const UUID_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i

function getServiceClient() {
  const url = process.env.NEXT_PUBLIC_SUPABASE_URL
  const key = process.env.SUPABASE_SERVICE_ROLE_KEY
  if (!url || !key) return null
  return createClient(url, key, {
    auth: { autoRefreshToken: false, persistSession: false },
  })
}

/**
 * Authenticated, tenant-scoped BFF endpoint replacing direct browser calls to
 * SECURITY DEFINER RPCs (`new_returning_stats`, `orders_revenue_sum`).
 *
 * Auth:
 *   - Enforces Supabase Auth session + agency_members OR portal own-client scope
 *     via `requireClientReadBffAuth`.
 *   - Only invokes the service_role RPC after verifying `clientId` belongs to the caller.
 */
export async function GET(req: NextRequest) {
  const sp = req.nextUrl.searchParams
  const mode = (sp.get('mode') || '').trim()
  const clientId = (sp.get('clientId') || '').trim()

  if (!clientId || !UUID_RE.test(clientId)) {
    return NextResponse.json({ error: 'Invalid or missing clientId' }, { status: 400 })
  }

  const check = await requireClientReadBffAuth({ clientRef: clientId })
  if (!check.ok) return check.response

  const admin = getServiceClient()
  if (!admin) {
    return NextResponse.json({ error: 'Server database configuration missing' }, { status: 500 })
  }

  if (mode === 'new_returning') {
    const start = sp.get('start')
    const end = sp.get('end')
    if (!start || !end) {
      return NextResponse.json({ error: 'Missing start or end' }, { status: 400 })
    }
    const { data, error } = await admin.rpc('new_returning_stats', {
      p_client_id: clientId,
      p_start: start,
      p_end: end,
    })
    if (error) {
      return NextResponse.json({ error: 'Failed to compute new/returning stats' }, { status: 500 })
    }
    return NextResponse.json({ data })
  }

  if (mode === 'revenue_sum') {
    const gte = sp.get('gte') || null
    const lte = sp.get('lte') || null
    const status = sp.get('status') || null
    const { data, error } = await admin.rpc('orders_revenue_sum', {
      p_client_id: clientId,
      p_gte: gte,
      p_lte: lte,
      p_status: status && status !== 'all' ? status : null,
      p_email_search: null,
    })
    if (error) {
      return NextResponse.json({ error: 'Failed to compute orders revenue sum' }, { status: 500 })
    }
    return NextResponse.json({ data: Number(data) || 0 })
  }

  return NextResponse.json({ error: 'Unsupported mode' }, { status: 400 })
}
