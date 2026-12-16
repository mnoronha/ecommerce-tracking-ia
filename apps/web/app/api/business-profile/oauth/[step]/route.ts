import { randomBytes } from 'node:crypto'
import { NextRequest, NextResponse } from 'next/server'
import { requireAgencyBffAuth, signOAuthState, verifyOAuthState } from '@/lib/bff-auth'

const nonceCookie = '_presence_gbp_oauth_nonce'
const roles = ['owner', 'admin'] as const
const safeRef = /^[a-zA-Z0-9_-]{1,96}$/
const causes = new Set([
  'awaiting_google_approval', 'api_not_enabled', 'google_rate_limit', 'google_access_denied',
  'accounts_empty', 'locations_empty', 'website_mismatch', 'location_missing_or_ambiguous',
  'token_exchange_failed', 'consent_incomplete', 'profile_unavailable', 'not_configured',
  'storage_encryption_unavailable', 'profile_storage_unavailable', 'too_many_locations',
])

export async function GET(req: NextRequest, { params }: { params: Promise<{ step: string }> }) {
  const { step } = await params
  const redirectUri = process.env.GOOGLE_BUSINESS_PROFILE_OAUTH_REDIRECT_URI
  const client = process.env.GOOGLE_BUSINESS_PROFILE_OAUTH_CLIENT_ID
  if (!redirectUri || !client || redirectUri !== `${req.nextUrl.origin}/api/business-profile/oauth/callback`) {
    return NextResponse.json({ error: 'business_profile_oauth_unavailable' }, { status: 503 })
  }
  const query = req.nextUrl.searchParams
  const key = process.env.AGENCY_API_PLATFORM_KEY
  const upstream = process.env.AGENCY_API_BASE_URL || process.env.NEXT_PUBLIC_API_URL
  if (step === 'status') {
    const clientRef = query.get('clientId') || ''
    if (!safeRef.test(clientRef)) return NextResponse.json({ error: 'Invalid client' }, { status: 400 })
    const auth = await requireAgencyBffAuth({ clientRef, exactPixelId: true, allowedRoles: [...roles] })
    if (!auth.ok) return auth.response
    if (!key || !upstream) return NextResponse.json({ error: 'Unavailable' }, { status: 503 })
    try {
      const result = await fetch(new URL(`/presence/${encodeURIComponent(clientRef)}/business-profile/status`, upstream), {
        headers: { Authorization: `Bearer ${key}` }, redirect: 'error', cache: 'no-store',
      })
      if (result.ok) {
        const { status } = await result.json()
        return NextResponse.json({ status: status === 'conectado' || causes.has(status) ? status : null }, {
          headers: { 'Cache-Control': 'no-store' },
        })
      }
    } catch {
      // Avoid logging upstream response details.
    }
    return NextResponse.json({ error: 'Unavailable' }, { status: 503 })
  }
  if (step === 'start') {
    const clientRef = query.get('clientId') || ''
    if (!safeRef.test(clientRef)) return NextResponse.json({ error: 'Invalid client' }, { status: 400 })
    const auth = await requireAgencyBffAuth({ clientRef, exactPixelId: true, allowedRoles: [...roles] })
    if (!auth.ok) return auth.response
    const nonce = randomBytes(24).toString('hex')
    const url = new URL('https://accounts.google.com/o/oauth2/v2/auth')
    url.search = new URLSearchParams({
      client_id: client, redirect_uri: redirectUri, response_type: 'code',
      scope: 'https://www.googleapis.com/auth/business.manage',
      access_type: 'offline', prompt: 'consent', include_granted_scopes: 'false',
      state: signOAuthState({ c: clientRef, n: nonce, r: 'settings' }),
    }).toString()
    const response = NextResponse.redirect(url)
    response.cookies.set(nonceCookie, nonce, {
      httpOnly: true, secure: true, sameSite: 'lax', maxAge: 600, path: '/api/business-profile/oauth',
    })
    return response
  }
  if (step !== 'callback') return NextResponse.json({ error: 'Not found' }, { status: 404 })
  const state = verifyOAuthState(query.get('state') || '')
  const nonce = req.cookies.get(nonceCookie)?.value
  if (!state || !nonce || nonce !== state.n || !safeRef.test(state.c)) {
    return NextResponse.json({ error: 'Invalid consent' }, { status: 400 })
  }
  const auth = await requireAgencyBffAuth({ clientRef: state.c, exactPixelId: true, allowedRoles: [...roles] })
  if (!auth.ok) return auth.response

  const back = new URL(`/clients/${encodeURIComponent(state.c)}/settings`, req.nextUrl.origin)
  const code = query.get('code')
  let status = 'pendente'
  if (code && !query.has('error') && key && upstream) {
    try {
      const result = await fetch(new URL(`/presence/${encodeURIComponent(state.c)}/business-profile/consent`, upstream), {
        method: 'POST',
        headers: { Authorization: `Bearer ${key}`, 'Content-Type': 'application/json' },
        body: JSON.stringify({ code }),
        redirect: 'error',
        cache: 'no-store',
      })
      if (result.ok) status = 'conectado'
      else {
        const { detail } = await result.json()
        if (typeof detail === 'string' && causes.has(detail)) status = detail
      }
    } catch {
      // The authorization code and upstream response are never logged.
    }
  }
  back.searchParams.set('business_profile', status)
  const response = NextResponse.redirect(back)
  response.cookies.set(nonceCookie, '', { maxAge: 0, path: '/api/business-profile/oauth' })
  return response
}
