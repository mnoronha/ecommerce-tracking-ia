import { createServerClient } from '@supabase/ssr'
import { NextRequest, NextResponse } from 'next/server'

const PUBLIC_PATHS = ['/login', '/signup', '/auth']

function makeSupabase(request: NextRequest, response: { current: NextResponse }) {
  return createServerClient(
    process.env.NEXT_PUBLIC_SUPABASE_URL!,
    process.env.NEXT_PUBLIC_SUPABASE_ANON_KEY!,
    {
      cookies: {
        getAll()      { return request.cookies.getAll() },
        setAll(toSet) {
          toSet.forEach(({ name, value }) => request.cookies.set(name, value))
          response.current = NextResponse.next({ request })
          toSet.forEach(({ name, value, options }) => response.current.cookies.set(name, value, options))
        },
      },
    }
  )
}

export async function proxy(request: NextRequest) {
  const { pathname } = request.nextUrl

  // ── Portal routes (/portal and /portal/*) ──────────────────────────────────
  if (pathname === '/portal' || pathname.startsWith('/portal/')) {
    if (
      pathname.startsWith('/portal/login') ||
      pathname.startsWith('/portal/auth/')
    ) {
      return NextResponse.next()
    }

    const res = { current: NextResponse.next({ request }) }
    const supabase = makeSupabase(request, res)
    const { data: { user } } = await supabase.auth.getUser()

    if (!user) {
      const loginUrl = new URL('/portal/login', request.url)
      loginUrl.searchParams.set('redirect', pathname)
      return NextResponse.redirect(loginUrl)
    }

    const clientId = pathname.split('/')[2]
    if (clientId && clientId !== 'acesso-negado') {
      const userEmail = (user.email ?? '').trim().toLowerCase()
      let hasAccess = false

      // 1) Direct client_users match by email + pixel_id (case-insensitive email)
      if (userEmail) {
        const { data: cuMatch } = await supabase
          .from('client_users')
          .select('id')
          .ilike('email', userEmail)
          .eq('pixel_id', clientId)
          .limit(1)
          .maybeSingle()
        if (cuMatch) hasAccess = true
      }

      // 2) Fallback: resolve via clients (supports client_members, canonical client_id slug, and agency_members)
      if (!hasAccess) {
        const isUuid = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(clientId)
        const filter = isUuid
          ? `id.eq.${clientId},pixel_id.eq.${clientId},client_id.eq.${clientId}`
          : `pixel_id.eq.${clientId},client_id.eq.${clientId}`

        const { data: clientRow } = await supabase
          .from('clients')
          .select('id, pixel_id, agency_id')
          .or(filter)
          .limit(1)
          .maybeSingle()

        if (clientRow?.id) {
          if (userEmail && clientRow.pixel_id) {
            const { data: cuBySlug } = await supabase
              .from('client_users')
              .select('id')
              .ilike('email', userEmail)
              .eq('pixel_id', String(clientRow.pixel_id))
              .limit(1)
              .maybeSingle()
            if (cuBySlug) hasAccess = true
          }

          if (!hasAccess) {
            const { data: cmMatch } = await supabase
              .from('client_members')
              .select('id')
              .eq('user_id', user.id)
              .eq('client_id', String(clientRow.id))
              .limit(1)
              .maybeSingle()
            if (cmMatch) hasAccess = true
          }

          if (!hasAccess && clientRow.agency_id) {
            const { data: amMatch } = await supabase
              .from('agency_members')
              .select('agency_id')
              .eq('user_id', user.id)
              .eq('agency_id', String(clientRow.agency_id))
              .in('role', ['owner', 'admin', 'member'])
              .limit(1)
              .maybeSingle()
            if (amMatch) hasAccess = true
          }
        }
      }

      if (!hasAccess) {
        return NextResponse.redirect(new URL('/portal/acesso-negado', request.url))
      }
    }

    return res.current
  }

  // ── Main app routes ────────────────────────────────────────────────────────
  if (PUBLIC_PATHS.some(p => pathname === p || pathname.startsWith(p + '/'))) {
    return NextResponse.next()
  }

  const res = { current: NextResponse.next({ request }) }
  const supabase = makeSupabase(request, res)
  const { data: { user } } = await supabase.auth.getUser()

  if (!user) {
    const loginUrl = new URL('/login', request.url)
    if (pathname !== '/') loginUrl.searchParams.set('from', pathname)
    return NextResponse.redirect(loginUrl)
  }

  // Enforce agency membership on all routes outside /portal/* and PUBLIC_PATHS
  const { data: agencyMember } = await supabase
    .from('agency_members')
    .select('agency_id')
    .eq('user_id', user.id)
    .in('role', ['owner', 'admin', 'member'])
    .limit(1)
    .maybeSingle()

  if (!agencyMember?.agency_id) {
    return NextResponse.redirect(new URL('/portal/acesso-negado', request.url))
  }

  if (pathname === '/') {
    return NextResponse.redirect(new URL('/clients', request.url))
  }

  return res.current
}

export const config = {
  matcher: ['/((?!_next/static|_next/image|favicon.ico|api).*)'],
}
