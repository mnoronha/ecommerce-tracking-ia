'use client'

import { useState, useEffect, useCallback, useMemo } from 'react'
import Link from 'next/link'
import { useParams, useSearchParams } from 'next/navigation'
import { supabase } from '@/lib/supabase'
import { ArrowLeft, Loader2, Save, CheckCircle, AlertCircle, Send, Zap, Plus, Trash2, MessageSquare } from 'lucide-react'

const API_URL = process.env.NEXT_PUBLIC_API_URL || 'https://ecommerce-tracking-ia-production.up.railway.app'

interface ClientRow {
  id: string
  name: string
  ecommerce_platform: string
  shopify_domain: string | null
  shopify_access_token: string | null
  shopify_app_client_id?: string | null
  shopify_app_installed_at?: string | null
  shopify_app_scopes?: string | null
  meta_pixel_id: string | null
  meta_access_token: string | null
  meta_ad_account_id: string | null
  meta_token_expires_at: string | null
  meta_token_health: string | null
  ga4_measurement_id: string | null
  ga4_api_secret: string | null
  ga4_property_id: string | null
  ga4_reporting_enabled: boolean
  google_ads_customer_id: string | null
  google_ads_conversion_action_id: string | null
  google_ads_add_to_cart_action_id: string | null
  google_ads_checkout_action_id: string | null
  google_ads_aw_id: string | null
  google_ads_refresh_token: string | null
  tiktok_pixel_id: string | null
  tiktok_access_token: string | null
  tiktok_advertiser_id: string | null
  logo_url: string | null
  alert_email: string | null
  alert_emails: string[]
  whatsapp_group_jid: string | null
  webhook_secret: string | null
  slack_webhook_url: string | null
  is_active: boolean
  client_type: string | null
  reports_enabled: boolean | null
  tracking_cname: string | null
  tracking_cname_verified: boolean | null
  tracking_cname_secret: string | null
  meta_prepaid: boolean
  google_prepaid: boolean
  meta_balance_threshold: number | null
  google_balance_threshold: number | null
  merchant_center_id: string | null
  merchant_center_refresh_token: string | null
  search_console_site_url: string | null
  shopify_sync_enabled: boolean
}

const INPUT = 'w-full bg-[#0f1117] border border-[#2a2f3e] rounded-lg px-3 py-2.5 text-sm text-white placeholder-slate-600 outline-none transition-colors focus:border-indigo-500'

export default function ClientSettingsPage() {
  const params       = useParams()
  const searchParams = useSearchParams()
  const clientId     = params.clientId as string
  const [profileStatus, setProfileStatus] = useState<string | null>(null)
  useEffect(() => {
    if (!clientId) return
    const controller = new AbortController()
    setProfileStatus(null)
    fetch(`/api/business-profile/oauth/status?clientId=${encodeURIComponent(clientId)}`, {
      cache: 'no-store', signal: controller.signal,
    }).then(async response => {
      if (response.ok) setProfileStatus((await response.json()).status)
    }).catch(() => {})
    return () => controller.abort()
  }, [clientId, searchParams])
  const businessProfileState = profileStatus || searchParams.get('business_profile')
  const businessProfileMessages: Record<string, string> = {
    conectado: 'Perfil conectado.',
    awaiting_google_approval: 'Aguardando aprovação do Google. A API informou cota zero. A Platform tentará novamente uma vez por dia.',
    api_not_enabled: 'O Google informou que uma API do Perfil da Empresa está desativada no projeto OAuth.',
    google_access_denied: 'O Google recusou o acesso (403). Confira a aprovação das APIs e as permissões da conta.',
    google_rate_limit: 'O Google limitou as consultas (429). Verifique a cota no projeto Google Cloud.',
    accounts_empty: 'O Google não retornou contas do Perfil. Confira a conta usada e aceite o convite de acesso, se houver.',
    locations_empty: 'O Google encontrou contas, mas não retornou locais acessíveis. Confira o acesso ao local.',
    website_mismatch: 'O Google retornou locais, mas nenhum tem o domínio deste cliente no campo Site.',
    location_missing_or_ambiguous: 'Mais de um local usa o domínio deste cliente. A localização precisa ser identificada.',
    token_exchange_failed: 'O Google recusou a autorização. Conecte o Perfil novamente.',
    consent_incomplete: 'O consentimento do Perfil está incompleto. Conecte o Perfil novamente e aceite o acesso solicitado.',
  }
  const justCreated       = searchParams.get('created')   === '1'
  const connected         = searchParams.get('connected')
  const justConnectedGA   = connected === 'google'
  const justConnectedMeta = connected === 'meta'
  const oauthError        = searchParams.get('error')

  const [client,  setClient]  = useState<ClientRow | null>(null)
  const [form,    setForm]    = useState<Partial<ClientRow>>({})
  const [loading, setLoading] = useState(true)
  const [saving,  setSaving]  = useState(false)
  const [saved,   setSaved]   = useState(false)
  const [error,   setError]   = useState('')
  const [registeringHooks, setRegisteringHooks] = useState(false)
  const [appSecret, setAppSecret] = useState('')
  const [savingApp, setSavingApp] = useState(false)
  const [appMsg, setAppMsg] = useState<{ ok: boolean; text: string } | null>(null)
  const [hooksResult, setHooksResult] = useState<{ ok: number; fail: number } | null>(null)
  const [cnameInput, setCnameInput] = useState('')
  const [cnameSecret, setCnameSecret] = useState<string | null>(null)
  const [cnameVerifying, setCnameVerifying] = useState(false)
  const [cnameMsg, setCnameMsg] = useState<{ ok: boolean; text: string } | null>(null)
  const [testingSlack, setTestingSlack] = useState(false)
  const [slackTestMsg, setSlackTestMsg] = useState<{ ok: boolean; text: string } | null>(null)
  const [testingEmail, setTestingEmail] = useState(false)
  const [emailTestMsg, setEmailTestMsg] = useState<{ ok: boolean; text: string } | null>(null)
  const [waGroupInput,  setWaGroupInput]  = useState('')
  const [resolvingWA,   setResolvingWA]   = useState(false)
  const [waResolveMsg,  setWaResolveMsg]  = useState<{ ok: boolean; text: string } | null>(null)
  const [lgpdEmail,  setLgpdEmail]  = useState('')
  const [lgpdBusy,   setLgpdBusy]   = useState<'preview' | 'forget' | null>(null)
  const [lgpdResult, setLgpdResult] = useState<{ kind: 'preview' | 'forget'; data: Record<string, number | string> } | null>(null)
  const [mcSaving,  setMcSaving]  = useState(false)
  const [mcMsg,     setMcMsg]     = useState<{ ok: boolean; text: string } | null>(null)
  const [mcId,      setMcId]      = useState('')
  const [mcToken,   setMcToken]   = useState('')

  // Portal access
  const [portalUsers,    setPortalUsers]    = useState<{ id: string; email: string; role: string; created_at: string }[]>([])
  const [portalEmail,    setPortalEmail]    = useState('')
  const [portalPassword, setPortalPassword] = useState('')
  const [portalInviting, setPortalInviting] = useState(false)
  const [portalMsg,      setPortalMsg]      = useState<{ ok: boolean; text: string } | null>(null)
  const [portalRemoving, setPortalRemoving] = useState<string | null>(null)
  const [resetTarget,    setResetTarget]    = useState<string | null>(null)
  const [resetPassword,  setResetPassword]  = useState('')
  const [resetBusy,      setResetBusy]      = useState(false)

  // Delivery settings
  type DSRecipient = { id: string; name: string; email: string; active: boolean; created_at?: string; updated_at?: string }
  type DSSettings  = { weekly_enabled: boolean; monthly_enabled: boolean; weekly_day_of_week: number; weekly_hour: number; monthly_day_of_month: number; monthly_hour: number; report_timezone: string; recipients: DSRecipient[] }
  const [dsSettings, setDsSettings] = useState<DSSettings | null>(null)
  const [dsLoading,  setDsLoading]  = useState(true)
  const [dsSaving,   setDsSaving]   = useState(false)
  const [dsMsg,      setDsMsg]      = useState<{ ok: boolean; text: string } | null>(null)
  const [dsNewName,  setDsNewName]  = useState('')
  const [dsNewEmail, setDsNewEmail] = useState('')
  const [dsDraft,    setDsDraft]    = useState<DSSettings | null>(null)

  const load = useCallback(async () => {
    const { data } = await supabase
      .from('clients')
      .select(
        'id, pixel_id, name, client_type, is_active, reports_enabled, ' +
        'shopify_domain, shopify_app_client_id, shopify_sync_enabled, ' +
        'meta_pixel_id, meta_ad_account_id, meta_token_health, meta_token_expires_at, meta_prepaid, meta_balance_threshold, ' +
        'ga4_measurement_id, ga4_property_id, ga4_reporting_enabled, ' +
        'google_ads_customer_id, google_ads_conversion_action_id, google_ads_add_to_cart_action_id, google_ads_checkout_action_id, google_ads_aw_id, google_prepaid, google_balance_threshold, ' +
        'tiktok_pixel_id, tiktok_advertiser_id, ' +
        'merchant_center_id, ' +
        'logo_url, alert_email, alert_emails, whatsapp_group_jid, slack_webhook_url, ' +
        'search_console_site_url'
      )
      .eq('pixel_id', clientId)
      .single()
    if (data) {
      const row = data as unknown as ClientRow
      setClient(row); setForm(row)
      if (row.merchant_center_id) setMcId(row.merchant_center_id)
    }
    const { data: pu } = await supabase
      .from('client_users')
      .select('id, email, role, created_at')
      .eq('pixel_id', clientId)
      .order('created_at', { ascending: true })
    setPortalUsers(pu || [])
    setLoading(false)
  }, [clientId])

  const loadDS = useCallback(async () => {
    setDsLoading(true)
    try {
      const res = await fetch(`/api/v1/canonical-reports/delivery-settings?client_id=${clientId}`)
      if (res.ok) {
        const data = await res.json()
        setDsSettings(data); setDsDraft(data)
      } else {
        const defaults: DSSettings = {
          weekly_enabled: false,
          monthly_enabled: false,
          weekly_day_of_week: 1,
          weekly_hour: 8,
          monthly_day_of_month: 5,
          monthly_hour: 8,
          report_timezone: 'America/Sao_Paulo',
          recipients: [],
        }
        setDsSettings(defaults); setDsDraft(defaults)
      }
    } catch {
      const defaults: DSSettings = {
        weekly_enabled: false,
        monthly_enabled: false,
        weekly_day_of_week: 1,
        weekly_hour: 8,
        monthly_day_of_month: 5,
        monthly_hour: 8,
        report_timezone: 'America/Sao_Paulo',
        recipients: [],
      }
      setDsSettings(defaults); setDsDraft(defaults)
    }
    finally { setDsLoading(false) }
  }, [clientId])

  const saveDS = useCallback(async (draft: DSSettings) => {
    setDsSaving(true); setDsMsg(null)
    try {
      const body = {
        weekly_enabled:       draft.weekly_enabled,
        monthly_enabled:      draft.monthly_enabled,
        weekly_day_of_week:   draft.weekly_day_of_week  ?? 0,
        weekly_hour:          draft.weekly_hour          ?? 8,
        monthly_day_of_month: draft.monthly_day_of_month ?? 1,
        monthly_hour:         draft.monthly_hour         ?? 8,
        report_timezone:      draft.report_timezone      ?? 'America/Sao_Paulo',
        recipients: draft.recipients.map(r => ({
          id:     r.id,
          name:   r.name,
          email:  r.email,
          active: r.active,
        })),
      }
      const res = await fetch(`/api/v1/canonical-reports/delivery-settings?client_id=${clientId}`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
      })
      if (!res.ok) {
        const errData = await res.json().catch(() => ({}))
        const detail = errData.detail
        const msg = typeof detail === 'string'
          ? detail
          : Array.isArray(detail)
            ? detail.map((e: { loc?: unknown[]; msg?: string }) => `${e.loc?.slice(-1)?.[0] ?? '?'}: ${e.msg ?? ''}`).join(' · ')
            : `Erro ${res.status}`
        throw new Error(msg)
      }
      const saved = await res.json()
      setDsSettings(saved); setDsDraft(saved)
      setDsMsg({ ok: true, text: 'Configurações salvas' })
      setTimeout(() => setDsMsg(null), 3000)
    } catch (e) {
      setDsMsg({ ok: false, text: e instanceof Error ? e.message : String(e) })
    } finally {
      setDsSaving(false)
    }
  }, [clientId])

  const dsDirty = useMemo(() => {
    if (!dsSettings || !dsDraft) return false
    const normalize = (s: DSSettings) => JSON.stringify({
      weekly_enabled: s.weekly_enabled,
      monthly_enabled: s.monthly_enabled,
      weekly_day_of_week: s.weekly_day_of_week,
      weekly_hour: s.weekly_hour,
      monthly_day_of_month: s.monthly_day_of_month,
      monthly_hour: s.monthly_hour,
      report_timezone: s.report_timezone,
      recipients: s.recipients.map(r => ({ id: r.id, name: r.name, email: r.email, active: r.active })),
    })
    return normalize(dsDraft) !== normalize(dsSettings)
  }, [dsSettings, dsDraft])

  useEffect(() => {
    if (!dsDirty) return
    const handler = (e: BeforeUnloadEvent) => { e.preventDefault() }
    window.addEventListener('beforeunload', handler)
    return () => window.removeEventListener('beforeunload', handler)
  }, [dsDirty])

  async function invitePortalUser() {
    const email = portalEmail.trim().toLowerCase()
    const password = portalPassword.trim()
    if (!email || !password) return
    setPortalInviting(true); setPortalMsg(null)
    try {
      const res = await fetch(`${API_URL}/portal/users/${clientId}`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ email, password }),
      })
      if (!res.ok) {
        const err = await res.json().catch(() => ({}))
        setPortalMsg({ ok: false, text: err.detail || 'Erro ao criar usuário.' })
      } else {
        setPortalEmail(''); setPortalPassword('')
        setPortalMsg({ ok: true, text: `Usuário ${email} criado. Compartilhe o email, senha e o link do portal.` })
        load()
      }
    } catch {
      setPortalMsg({ ok: false, text: 'Falha de rede.' })
    }
    setPortalInviting(false)
  }

  async function removePortalUser(id: string, email: string) {
    if (!confirm(`Remover acesso de ${email}?`)) return
    setPortalRemoving(id)
    await fetch(`${API_URL}/portal/users/${clientId}/${encodeURIComponent(email)}`, { method: 'DELETE' })
    setPortalUsers(u => u.filter(x => x.id !== id))
    setPortalRemoving(null)
  }

  async function resetPortalPassword(email: string) {
    const password = resetPassword.trim()
    if (!password || password.length < 6) return
    setResetBusy(true)
    try {
      const res = await fetch(`${API_URL}/portal/users/${clientId}/${encodeURIComponent(email)}/password`, {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ password }),
      })
      if (res.ok) {
        setResetTarget(null); setResetPassword('')
        setPortalMsg({ ok: true, text: `Senha de ${email} atualizada.` })
      } else {
        const err = await res.json().catch(() => ({}))
        setPortalMsg({ ok: false, text: err.detail || 'Erro ao redefinir senha.' })
      }
    } catch {
      setPortalMsg({ ok: false, text: 'Falha de rede.' })
    }
    setResetBusy(false)
  }

  useEffect(() => { load() }, [load])
  useEffect(() => { loadDS() }, [loadDS])

  async function lgpdPreview() {
    const e = lgpdEmail.trim()
    if (!e) return
    setLgpdBusy('preview'); setLgpdResult(null)
    try {
      const res = await fetch(`${API_URL}/lgpd/${clientId}/subject?email=${encodeURIComponent(e)}`)
      if (res.ok) setLgpdResult({ kind: 'preview', data: await res.json() })
    } catch (_) {}
    setLgpdBusy(null)
  }

  async function lgpdForget() {
    const e = lgpdEmail.trim()
    if (!e) return
    if (!confirm(`Apagar/anonimizar os dados pessoais de ${e}? Esta ação não pode ser desfeita.`)) return
    setLgpdBusy('forget'); setLgpdResult(null)
    try {
      const res = await fetch(`${API_URL}/lgpd/${clientId}/forget`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ email: e }),
      })
      if (res.ok) setLgpdResult({ kind: 'forget', data: await res.json() })
    } catch (_) {}
    setLgpdBusy(null)
  }

  function set(key: string, value: string | boolean | string[]) {
    setForm(f => ({ ...f, [key]: value }))
  }

  // alert_emails helpers
  const emailList: string[] = (form.alert_emails as string[] | undefined) || []

  function addEmail() {
    set('alert_emails', [...emailList, ''])
  }
  function updateEmail(i: number, val: string) {
    const next = [...emailList]; next[i] = val; set('alert_emails', next)
  }
  function removeEmail(i: number) {
    set('alert_emails', emailList.filter((_, idx) => idx !== i))
  }

  // WhatsApp group resolve
  async function resolveWAGroup() {
    if (!waGroupInput.trim()) return
    setResolvingWA(true); setWaResolveMsg(null)
    try {
      const res = await fetch(
        `${API_URL}/notifications/whatsapp/resolve-invite?invite=${encodeURIComponent(waGroupInput.trim())}`,
        { method: 'POST' }
      )
      const data = await res.json()
      if (res.ok) {
        set('whatsapp_group_jid', data.jid)
        setWaGroupInput('')
        setWaResolveMsg({ ok: true, text: `JID resolvido: ${data.subject || data.jid}` })
      } else {
        setWaResolveMsg({ ok: false, text: data.detail || 'Não foi possível resolver' })
      }
    } catch {
      setWaResolveMsg({ ok: false, text: 'Erro de conexão' })
    }
    setResolvingWA(false)
  }

  async function handleDisconnectGoogle() {
    const apiUrl = process.env.NEXT_PUBLIC_API_URL || 'https://ecommerce-tracking-ia-production.up.railway.app'
    await fetch(`${apiUrl}/setup/${encodeURIComponent(clientId)}/credentials`, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ google_ads_refresh_token: null }),
    })
    setForm(f => ({ ...f, google_ads_refresh_token: null }))
  }

  async function initCname() {
    setCnameMsg(null)
    if (!cnameInput || !/^[a-zA-Z0-9.-]+$/.test(cnameInput)) {
      setCnameMsg({ ok: false, text: 'Hostname inválido' })
      return
    }
    const apiUrl = process.env.NEXT_PUBLIC_API_URL || 'https://ecommerce-tracking-ia-production.up.railway.app'
    const res = await fetch(`${apiUrl}/setup/cname/${clientId}/init`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ cname: cnameInput }),
    })
    if (!res.ok) {
      setCnameMsg({ ok: false, text: 'Falha ao inicializar' })
      return
    }
    const data = await res.json()
    setCnameSecret(data.secret)
    setCnameMsg({ ok: true, text: 'CNAME registrado. Configure DNS e clique em Verificar.' })
    load()
  }

  async function verifyCname() {
    setCnameVerifying(true)
    setCnameMsg(null)
    try {
      const apiUrl = process.env.NEXT_PUBLIC_API_URL || 'https://ecommerce-tracking-ia-production.up.railway.app'
      const res = await fetch(`${apiUrl}/setup/cname/${clientId}/verify`, { method: 'POST' })
      const data = await res.json()
      if (data.verified) {
        setCnameMsg({ ok: true, text: '✓ CNAME verificado. Pixel agora usa first-party tracking.' })
        load()
      } else {
        setCnameMsg({ ok: false, text: data.hint || data.error || 'Verificação falhou' })
      }
    } finally {
      setCnameVerifying(false)
    }
  }

  async function handleRegisterHooks() {
    setRegisteringHooks(true)
    setHooksResult(null)
    try {
      const apiUrl = process.env.NEXT_PUBLIC_API_URL || 'https://ecommerce-tracking-ia-production.up.railway.app'
      const res = await fetch(`${apiUrl}/setup/shopify/${clientId}/webhooks`, { method: 'POST' })
      if (!res.ok) {
        setHooksResult({ ok: 0, fail: 1 })
        return
      }
      const data = await res.json()
      setHooksResult({ ok: data.summary?.succeeded || 0, fail: data.summary?.failed || 0 })
    } catch {
      setHooksResult({ ok: 0, fail: 1 })
    } finally {
      setRegisteringHooks(false)
    }
  }

  async function saveMerchantCenter() {
    if (!mcId.trim()) { setMcMsg({ ok: false, text: 'Merchant ID obrigatório' }); return }
    if (!mcToken.trim()) { setMcMsg({ ok: false, text: 'Refresh Token obrigatório' }); return }
    setMcSaving(true); setMcMsg(null)
    try {
      const res = await fetch(`${API_URL}/merchant-center/${clientId}/setup`, {
        method:  'POST',
        headers: { 'Content-Type': 'application/json' },
        body:    JSON.stringify({ merchant_id: mcId.trim(), refresh_token: mcToken.trim() }),
      })
      const json = await res.json()
      if (res.ok) {
        setMcMsg({ ok: true, text: 'Merchant Center conectado com sucesso!' })
        setMcToken('')
        setForm(f => ({ ...f, merchant_center_id: mcId.trim(), merchant_center_refresh_token: '••••' }))
      } else {
        setMcMsg({ ok: false, text: json.detail || `Erro ${res.status}` })
      }
    } catch {
      setMcMsg({ ok: false, text: 'Erro de conexão' })
    } finally {
      setMcSaving(false)
    }
  }

  async function handleDisconnectMerchant() {
    const apiUrl = process.env.NEXT_PUBLIC_API_URL || 'https://ecommerce-tracking-ia-production.up.railway.app'
    await Promise.all([
      fetch(`${apiUrl}/setup/${encodeURIComponent(clientId)}/credentials`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ merchant_center_refresh_token: null }),
      }),
      supabase.from('clients').update({ merchant_center_id: null }).eq('pixel_id', clientId),
    ])
    setForm(f => ({ ...f, merchant_center_id: null, merchant_center_refresh_token: null }))
    setMcId(''); setMcToken(''); setMcMsg(null)
  }

  async function handleDisconnectMeta() {
    const apiUrl = process.env.NEXT_PUBLIC_API_URL || 'https://ecommerce-tracking-ia-production.up.railway.app'
    await Promise.all([
      fetch(`${apiUrl}/setup/${encodeURIComponent(clientId)}/credentials`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ meta_access_token: null }),
      }),
      supabase.from('clients').update({ meta_token_expires_at: null, meta_token_health: 'unknown' }).eq('pixel_id', clientId),
    ])
    setForm(f => ({
      ...f,
      meta_access_token:     null,
      meta_token_expires_at: null,
      meta_token_health:     'unknown',
    }))
  }

  async function testSlack() {
    setTestingSlack(true)
    setSlackTestMsg(null)
    try {
      const res  = await fetch(`${API_URL}/insights/${clientId}/test-alert`, { method: 'POST' })
      const json = await res.json()
      setSlackTestMsg(json.status === 'ok'
        ? { ok: true,  text: 'Mensagem enviada! Verifique o canal Slack.' }
        : { ok: false, text: 'Falha ao enviar. Verifique a URL do webhook.' })
    } catch {
      setSlackTestMsg({ ok: false, text: 'Erro de conexão.' })
    } finally {
      setTestingSlack(false)
    }
  }

  async function testEmail() {
    setTestingEmail(true)
    setEmailTestMsg(null)
    try {
      const res  = await fetch(`${API_URL}/insights/${clientId}/report`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ email: form.alert_email }),
      })
      const json = await res.json()
      if (!res.ok) {
        setEmailTestMsg({ ok: false, text: json.detail || `Erro ${res.status}` })
      } else {
        setEmailTestMsg({ ok: true, text: `Relatório enviado para ${json.email}` })
      }
    } catch {
      setEmailTestMsg({ ok: false, text: 'Erro de conexão.' })
    } finally {
      setTestingEmail(false)
    }
  }

  // App Shopify (Dev Dashboard): grava Client ID/secret via backend (secret cifrado).
  async function handleSaveShopifyApp() {
    setSavingApp(true)
    setAppMsg(null)
    try {
      const API_URL = process.env.NEXT_PUBLIC_API_URL || 'https://ecommerce-tracking-ia-production.up.railway.app'
      const body: Record<string, string | null> = { shopify_app_client_id: form.shopify_app_client_id || null }
      if (appSecret.trim()) body.shopify_app_client_secret = appSecret.trim()
      const res = await fetch(`${API_URL}/setup/${encodeURIComponent(clientId)}/credentials`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
      })
      if (!res.ok) throw new Error(String(res.status))
      setAppSecret('')
      setAppMsg({ ok: true, text: 'App salvo. Agora instale o app na loja pelo link da Shopify.' })
    } catch {
      setAppMsg({ ok: false, text: 'Não foi possível salvar o app.' })
    } finally {
      setSavingApp(false)
    }
  }

  async function handleSave(e: React.FormEvent) {
    e.preventDefault()
    setSaving(true)
    setError('')
    setSaved(false)

    // Only non-credential fields go to Supabase directly.
    // Secrets (tokens/keys) are written exclusively via the encrypted credentials BFF below.
    const { error: updateError } = await supabase
      .from('clients')
      .update({
        name:                            form.name,
        shopify_domain:                  form.shopify_domain   || null,
        meta_pixel_id:                   form.meta_pixel_id    || null,
        meta_ad_account_id:              form.meta_ad_account_id || null,
        ga4_measurement_id:              form.ga4_measurement_id || null,
        ga4_property_id:                 form.ga4_property_id  || null,
        ga4_reporting_enabled:           form.ga4_reporting_enabled ?? false,
        google_ads_customer_id:           form.google_ads_customer_id || null,
        google_ads_conversion_action_id:  form.google_ads_conversion_action_id || null,
        google_ads_add_to_cart_action_id: form.google_ads_add_to_cart_action_id || null,
        google_ads_checkout_action_id:    form.google_ads_checkout_action_id || null,
        google_ads_aw_id:                 form.google_ads_aw_id || null,
        tiktok_pixel_id:                 form.tiktok_pixel_id      || null,
        tiktok_advertiser_id:            form.tiktok_advertiser_id || null,
        logo_url:                        form.logo_url                  || null,
        alert_email:                     (form.alert_emails as string[] | undefined)?.[0] || form.alert_email || null,
        alert_emails:                    (form.alert_emails as string[] | undefined)?.filter(e => e.trim()) || [],
        whatsapp_group_jid:              form.whatsapp_group_jid    || null,
        slack_webhook_url:               form.slack_webhook_url     || null,
        is_active:                       form.is_active,
        client_type:                     form.client_type           || 'ecommerce',
        reports_enabled:                 form.reports_enabled       ?? false,
        meta_prepaid:                    form.meta_prepaid          ?? false,
        google_prepaid:                  form.google_prepaid        ?? false,
        meta_balance_threshold:          form.meta_balance_threshold ?? 200,
        google_balance_threshold:        form.google_balance_threshold ?? 200,
        search_console_site_url:         (form as any).search_console_site_url || null,
        shopify_sync_enabled:            (form as any).shopify_sync_enabled ?? false,
      })
      .eq('pixel_id', clientId)

    if (updateError) {
      setError(updateError.message)
      setSaving(false)
      return
    }

    // Write secrets via backend only (encrypted at rest).
    // Only send fields the user explicitly filled in — empty means "don't change".
    try {
      const API_URL = process.env.NEXT_PUBLIC_API_URL || 'https://ecommerce-tracking-ia-production.up.railway.app'
      const newSecrets: Record<string, string | null> = {}
      if ((form as any).shopify_access_token?.trim())     newSecrets.shopify_access_token     = (form as any).shopify_access_token.trim()
      if ((form as any).meta_access_token?.trim())        newSecrets.meta_access_token        = (form as any).meta_access_token.trim()
      if ((form as any).ga4_api_secret?.trim())           newSecrets.ga4_api_secret           = (form as any).ga4_api_secret.trim()
      if ((form as any).google_ads_refresh_token?.trim()) newSecrets.google_ads_refresh_token = (form as any).google_ads_refresh_token.trim()
      if ((form as any).tiktok_access_token?.trim())      newSecrets.tiktok_access_token      = (form as any).tiktok_access_token.trim()
      if ((form as any).webhook_secret?.trim())           newSecrets.webhook_secret           = (form as any).webhook_secret.trim()
      if (Object.keys(newSecrets).length > 0) {
        await fetch(`${API_URL}/setup/${encodeURIComponent(clientId)}/credentials`, {
          method:  'PUT',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(newSecrets),
        })
      }
    } catch (_) {
      // Non-blocking; cron re-encrypts daily as safety net.
    }

    setSaved(true)
    setSaving(false)
  }

  if (loading) return (
    <div className="flex items-center justify-center h-64">
      <Loader2 size={20} className="animate-spin text-slate-500" />
    </div>
  )

  return (
    <div className="p-6 max-w-2xl mx-auto">
      <div className="flex items-center gap-3 mb-6">
        <Link href="/clients" className="text-slate-500 hover:text-white transition-colors">
          <ArrowLeft size={18} />
        </Link>
        <div>
          <h1 className="text-xl font-bold text-white">{client?.name || clientId}</h1>
          <p className="text-xs text-slate-500 mt-0.5">Configurações e credenciais</p>
        </div>
      </div>

      {justCreated && (
        <div className="flex items-center gap-2 bg-emerald-500/10 border border-emerald-500/20 text-emerald-400 text-sm rounded-lg px-4 py-3 mb-5">
          <CheckCircle size={15} />
          Cliente criado com sucesso! Configure as credenciais abaixo.
        </div>
      )}

      {justConnectedGA && (
        <div className="flex items-center gap-2 bg-emerald-500/10 border border-emerald-500/20 text-emerald-400 text-sm rounded-lg px-4 py-3 mb-5">
          <CheckCircle size={15} />
          Google Ads conectado com sucesso!
        </div>
      )}

      {justConnectedMeta && (
        <div className="flex items-center gap-2 bg-emerald-500/10 border border-emerald-500/20 text-emerald-400 text-sm rounded-lg px-4 py-3 mb-5">
          <CheckCircle size={15} />
          Meta conectado com sucesso! Token válido por 60 dias.
        </div>
      )}

      {oauthError && (
        <div className="flex items-center gap-2 bg-red-500/10 border border-red-500/20 text-red-400 text-sm rounded-lg px-4 py-3 mb-5">
          <AlertCircle size={15} />
          {oauthError.startsWith('google_oauth_') && (
            <>
              {oauthError === 'google_oauth_denied'     && 'Autorização Google negada pelo usuário.'}
              {oauthError === 'google_oauth_csrf'       && 'Sessão expirada. Tente conectar novamente.'}
              {oauthError === 'google_oauth_no_refresh' && 'Token Google não retornado. Clique em "Conectar" novamente para re-autorizar.'}
              {oauthError === 'google_oauth_token'      && 'Falha ao trocar código Google por token. Verifique as credenciais OAuth no servidor.'}
              {oauthError === 'google_oauth_db'         && 'Token Google obtido, mas falhou ao salvar no banco. Tente novamente.'}
            </>
          )}
          {oauthError.startsWith('meta_oauth_') && (
            <>
              {oauthError === 'meta_oauth_denied'        && 'Autorização Meta negada pelo usuário.'}
              {oauthError === 'meta_oauth_csrf'          && 'Sessão expirada. Tente conectar novamente.'}
              {oauthError === 'meta_oauth_token'         && 'Falha ao trocar código Meta por token. Verifique as credenciais do app no servidor.'}
              {oauthError === 'meta_oauth_no_token'      && 'Token Meta não retornado. Tente novamente.'}
              {oauthError === 'meta_oauth_long_token'    && 'Falha ao gerar token de longa duração Meta. Tente novamente.'}
              {oauthError === 'meta_oauth_no_long_token' && 'Token de longa duração Meta não retornado. Tente novamente.'}
              {oauthError === 'meta_oauth_db'            && 'Token Meta obtido, mas falhou ao salvar no banco. Tente novamente.'}
            </>
          )}
          {!oauthError.startsWith('google_oauth_') && !oauthError.startsWith('meta_oauth_') && `Erro: ${oauthError}`}
        </div>
      )}

      {/* Integration health summary */}
      <IntegrationHealth form={form} />

      <form onSubmit={handleSave} className="space-y-6">
        <Section title="Dados básicos">
          <Field label="Nome do cliente">
            <input value={form.name || ''} onChange={e => set('name', e.target.value)} className={INPUT} />
          </Field>
          <Field label="Logo do cliente" hint="URL da imagem (PNG/SVG, fundo transparente, ideal 200×60px) — aparece nos relatórios de email">
            <div className="space-y-2">
              <input value={form.logo_url || ''} onChange={e => set('logo_url', e.target.value)}
                placeholder="https://cdn.suaempresa.com/logo.png" className={INPUT} />
              {form.logo_url && (
                <div className="flex items-center gap-3 bg-[#1a1f2e] border border-[#2a2f3e] rounded-lg px-3 py-2">
                  <img src={form.logo_url} alt="preview" className="h-8 max-w-[140px] object-contain" onError={e => (e.currentTarget.style.display='none')} />
                  <span className="text-xs text-slate-500">preview</span>
                </div>
              )}
            </div>
          </Field>
          {form.ecommerce_platform === 'shopify' && (
            <>
              <Field label="Domínio Shopify">
                <input value={form.shopify_domain || ''} onChange={e => set('shopify_domain', e.target.value)}
                  placeholder="minhaloja.myshopify.com" className={INPUT} />
              </Field>
              <Field label="Shopify Access Token">
                <input type="password" value={form.shopify_access_token || ''} onChange={e => set('shopify_access_token', e.target.value)}
                  placeholder="shpat_..." className={INPUT} />
              </Field>
              <Field label="App Shopify (Dev Dashboard)" hint="acesso somente leitura via instalação do app — substitui o token manual">
                <div className="space-y-2 text-xs">
                  {searchParams.get('shopify') === 'connected' && (
                    <p className="text-emerald-400">✓ App instalado — token salvo e cifrado.</p>
                  )}
                  {searchParams.get('shopify') === 'error' && (
                    <p className="text-red-400">A instalação falhou. Confira Client ID/secret e tente o link de instalação de novo.</p>
                  )}
                  {form.shopify_app_installed_at ? (
                    <p className="text-emerald-400">
                      Conectado em {new Date(form.shopify_app_installed_at).toLocaleString('pt-BR')}
                      {form.shopify_app_scopes ? ` · ${form.shopify_app_scopes}` : ''}
                    </p>
                  ) : (
                    <p className="text-slate-500">Não instalado.</p>
                  )}
                  <div className="bg-[#0f1117] border border-[#2a2f3e] rounded-lg p-3 space-y-1 text-slate-400">
                    <p>No Dev Dashboard, na versão do app:</p>
                    <p>App URL: <code className="text-slate-200 break-all">{(process.env.NEXT_PUBLIC_API_URL || 'https://ecommerce-tracking-ia-production.up.railway.app')}/shopify/app/{clientId}/install</code></p>
                    <p>Redirect URL: <code className="text-slate-200 break-all">{(process.env.NEXT_PUBLIC_API_URL || 'https://ecommerce-tracking-ia-production.up.railway.app')}/shopify/app/{clientId}/callback</code></p>
                    <p>Escopos: <code className="text-slate-200">read_orders, read_customers, read_products, read_inventory</code></p>
                  </div>
                  <input value={form.shopify_app_client_id || ''} onChange={e => set('shopify_app_client_id', e.target.value)}
                    placeholder="Client ID" className={INPUT} />
                  <input type="password" value={appSecret} onChange={e => setAppSecret(e.target.value)}
                    placeholder="Client secret (deixe vazio para manter o atual)" className={INPUT} autoComplete="new-password" />
                  <button
                    type="button"
                    onClick={handleSaveShopifyApp}
                    disabled={savingApp || !form.shopify_app_client_id}
                    className="flex items-center justify-center gap-2 w-full bg-[#0f1117] border border-[#2a2f3e] hover:border-indigo-500 disabled:opacity-50 text-slate-300 hover:text-white text-sm font-medium py-2.5 rounded-lg transition-colors"
                  >
                    {savingApp ? <><Loader2 size={14} className="animate-spin" /> Salvando…</> : 'Salvar app Shopify'}
                  </button>
                  {appMsg && <p className={appMsg.ok ? 'text-emerald-400' : 'text-red-400'}>{appMsg.text}</p>}
                </div>
              </Field>
              <Field label="Webhooks" hint="cria automaticamente todos os webhooks necessários na Shopify">
                <div className="space-y-2">
                  <button
                    type="button"
                    onClick={handleRegisterHooks}
                    disabled={registeringHooks || !form.shopify_domain || !form.shopify_access_token}
                    className="flex items-center justify-center gap-2 w-full bg-[#0f1117] border border-[#2a2f3e] hover:border-indigo-500 disabled:opacity-50 text-slate-300 hover:text-white text-sm font-medium py-2.5 rounded-lg transition-colors"
                  >
                    {registeringHooks ? (
                      <><Loader2 size={14} className="animate-spin" /> Registrando…</>
                    ) : (
                      'Registrar webhooks Shopify'
                    )}
                  </button>
                  {hooksResult && (
                    <p className={`text-xs ${hooksResult.fail === 0 ? 'text-emerald-400' : 'text-yellow-400'}`}>
                      {hooksResult.fail === 0
                        ? `✓ ${hooksResult.ok} webhooks configurados`
                        : `${hooksResult.ok} ok · ${hooksResult.fail} falharam — verifique access token e domínio`}
                    </p>
                  )}
                </div>
              </Field>
              <Field label="Shopify Sync" hint="importa pedidos pagos via API a cada hora — necessário quando o pixel Noro está desativado">
                <button
                  type="button"
                  onClick={() => set('shopify_sync_enabled', !(form as any).shopify_sync_enabled)}
                  className={`flex items-center gap-2 px-4 py-2 rounded-lg border text-sm font-medium transition-colors ${
                    (form as any).shopify_sync_enabled
                      ? 'border-emerald-500/50 bg-emerald-500/10 text-emerald-300'
                      : 'border-[#2a2f3e] text-slate-500 hover:border-slate-500 hover:text-white'
                  }`}
                >
                  <span className={`w-2 h-2 rounded-full ${(form as any).shopify_sync_enabled ? 'bg-emerald-400' : 'bg-slate-600'}`} />
                  {(form as any).shopify_sync_enabled ? 'Ativado — sincroniza a cada hora' : 'Desativado'}
                </button>
              </Field>
            </>
          )}
          <Field label="Tipo de cliente" hint="define as métricas dos relatórios: e-commerce ou geração de leads">
            <div className="grid grid-cols-2 gap-3">
              {([
                { v: 'ecommerce', label: 'E-commerce', hint: 'Faturamento, ROAS, pedidos' },
                { v: 'leads',     label: 'Leads',      hint: 'Leads, CPL, agendamentos' },
              ] as const).map(opt => (
                <button key={opt.v} type="button" onClick={() => set('client_type', opt.v)}
                  className={`py-3 px-3 rounded-xl border text-sm font-medium transition-colors text-left ${
                    (form.client_type || 'ecommerce') === opt.v
                      ? 'border-indigo-500 bg-indigo-500/10 text-indigo-300'
                      : 'border-[#2a2f3e] text-slate-400 hover:border-slate-500 hover:text-white'
                  }`}>
                  <span className="block">{opt.label}</span>
                  <span className="block text-[11px] font-normal text-slate-500 mt-0.5">{opt.hint}</span>
                </button>
              ))}
            </div>
          </Field>
          <Field label="Status">
            <label className="flex items-center gap-2 cursor-pointer">
              <input type="checkbox" checked={!!form.is_active} onChange={e => set('is_active', e.target.checked)}
                className="w-4 h-4 accent-indigo-500" />
              <span className="text-sm text-slate-300">Cliente ativo</span>
            </label>
          </Field>
        </Section>

        <Section title="Tracking first-party (CNAME)">
          <Field label="Subdomínio do cliente" hint="ex: track.lojadocliente.com.br — bypass de ITP/iOS, +30% match rate">
            {form.tracking_cname_verified ? (
              <div className="flex items-center justify-between px-3 py-2.5 bg-emerald-500/10 border border-emerald-500/20 rounded-lg">
                <div className="flex items-center gap-2 text-emerald-400 text-sm">
                  <CheckCircle size={14} />
                  <span className="font-mono text-xs">{form.tracking_cname}</span>
                  <span className="text-xs text-slate-500 ml-2">first-party ativo</span>
                </div>
              </div>
            ) : (
              <div className="space-y-2">
                <div className="flex gap-2">
                  <input
                    value={cnameInput || form.tracking_cname || ''}
                    onChange={e => setCnameInput(e.target.value)}
                    placeholder="track.lojadocliente.com.br"
                    className={INPUT}
                  />
                  <button
                    type="button"
                    onClick={form.tracking_cname ? verifyCname : initCname}
                    disabled={cnameVerifying}
                    className="px-4 py-2 bg-indigo-600 hover:bg-indigo-700 disabled:opacity-50 text-white text-sm font-medium rounded-lg transition-colors whitespace-nowrap"
                  >
                    {cnameVerifying ? 'Verificando…' : (form.tracking_cname ? 'Verificar' : 'Salvar')}
                  </button>
                </div>
                {form.tracking_cname && !form.tracking_cname_verified && (
                  <p className="text-xs text-slate-500">
                    Configure CNAME <code className="bg-[#0f1117] px-1 rounded">{form.tracking_cname} → tracking.pareto.plus</code> e clique em Verificar.
                  </p>
                )}
                {cnameMsg && (
                  <p className={`text-xs ${cnameMsg.ok ? 'text-emerald-400' : 'text-yellow-400'}`}>
                    {cnameMsg.text}
                  </p>
                )}
              </div>
            )}
          </Field>
        </Section>

        <Section title="Meta (Facebook/Instagram)">
          <Field label="Autenticação OAuth">
            {form.meta_access_token ? (
              <div className="space-y-2">
                <div className="flex items-center justify-between px-3 py-2.5 bg-emerald-500/10 border border-emerald-500/20 rounded-lg">
                  <div className="flex items-center gap-2 text-emerald-400 text-sm">
                    <CheckCircle size={14} />
                    Conta Meta vinculada
                    {form.meta_token_expires_at && (
                      <span className="text-xs text-slate-500 ml-2">
                        · expira {new Date(form.meta_token_expires_at).toLocaleDateString('pt-BR')}
                      </span>
                    )}
                  </div>
                  <button
                    type="button"
                    onClick={handleDisconnectMeta}
                    className="text-xs text-slate-500 hover:text-red-400 transition-colors"
                  >
                    Desconectar
                  </button>
                </div>
                {form.meta_token_health === 'expiring_soon' && (
                  <p className="text-xs text-yellow-400 flex items-center gap-1.5">
                    <AlertCircle size={12} /> Token expira em breve — clique em &quot;Conectar Meta&quot; para renovar
                  </p>
                )}
                {form.meta_token_health === 'expired' && (
                  <p className="text-xs text-red-400 flex items-center gap-1.5">
                    <AlertCircle size={12} /> Token expirado — reconecte para continuar enviando eventos
                  </p>
                )}
              </div>
            ) : (
              <a
                href={`/api/meta/oauth/start?clientId=${clientId}`}
                className="flex items-center justify-center gap-2 w-full bg-[#0f1117] border border-[#2a2f3e] hover:border-indigo-500 text-slate-300 hover:text-white text-sm font-medium py-2.5 rounded-lg transition-colors"
              >
                <svg width="16" height="16" viewBox="0 0 24 24" fill="#1877F2">
                  <path d="M24 12.073c0-6.627-5.373-12-12-12s-12 5.373-12 12c0 5.99 4.388 10.954 10.125 11.854v-8.385H7.078v-3.47h3.047V9.43c0-3.007 1.792-4.669 4.533-4.669 1.312 0 2.686.235 2.686.235v2.953H15.83c-1.491 0-1.956.925-1.956 1.874v2.25h3.328l-.532 3.47h-2.796v8.385C19.612 23.027 24 18.062 24 12.073z"/>
                </svg>
                Conectar Meta
              </a>
            )}
          </Field>
          <Field label="Access Token" hint="System User token (permanente) — cole aqui ou use OAuth acima">
            <input
              type="password"
              value={form.meta_access_token || ''}
              onChange={e => set('meta_access_token', e.target.value)}
              placeholder={form.meta_access_token ? '••••••••••••••••' : 'EAAxxxxxxx...'}
              className={INPUT}
            />
          </Field>
          <Field label="Pixel ID" hint="auto-detectado após conectar OAuth, ou preencha manualmente">
            <input value={form.meta_pixel_id || ''} onChange={e => set('meta_pixel_id', e.target.value)}
              placeholder="1018779385487104" className={INPUT} />
          </Field>
          <Field label="Ad Account ID" hint="auto-detectado após conectar OAuth">
            <input value={form.meta_ad_account_id || ''} onChange={e => set('meta_ad_account_id', e.target.value)}
              placeholder="act_1234567890" className={INPUT} />
          </Field>
        </Section>

        <Section title="Google Analytics 4">
          <Field label="Measurement ID">
            <input value={form.ga4_measurement_id || ''} onChange={e => set('ga4_measurement_id', e.target.value)}
              placeholder="G-XXXXXXXXXX" className={INPUT} />
          </Field>
          <Field label="API Secret">
            <input type="password" value={form.ga4_api_secret || ''} onChange={e => set('ga4_api_secret', e.target.value)}
              placeholder="api_secret..." className={INPUT} />
          </Field>
          <Field label="Property ID" hint="ID numérico da propriedade — ex: 267533911 (aparece na URL do GA4)">
            <input value={form.ga4_property_id || ''} onChange={e => set('ga4_property_id', e.target.value)}
              placeholder="267533911" className={INPUT} />
          </Field>
          <Field label="URL do Search Console" hint="ex: sc-domain:lksneakers.com.br ou https://www.loja.com.br/ — obrigatório para a aba Search Console">
            <input value={(form as { search_console_site_url?: string }).search_console_site_url || ''} onChange={e => set('search_console_site_url', e.target.value)}
              placeholder="sc-domain:seudominio.com.br" className={INPUT} />
          </Field>
          <Field label="Relatórios GA4 no dashboard" hint="Ativa leitura de sessões e conversões do GA4 para este cliente">
            <button
              type="button"
              onClick={() => set('ga4_reporting_enabled', !form.ga4_reporting_enabled)}
              className={`flex items-center gap-2 px-4 py-2 rounded-lg border text-sm font-medium transition-colors ${
                form.ga4_reporting_enabled
                  ? 'border-emerald-500 bg-emerald-500/10 text-emerald-300'
                  : 'border-[#2a2f3e] text-slate-400 hover:border-slate-500'
              }`}
            >
              <span className={`w-2 h-2 rounded-full ${form.ga4_reporting_enabled ? 'bg-emerald-400' : 'bg-slate-600'}`} />
              {form.ga4_reporting_enabled ? 'Ativado' : 'Desativado'}
            </button>
          </Field>
        </Section>

        <Section title="Perfil da Empresa no Google">
          <a
            href={`/api/business-profile/oauth/start?clientId=${encodeURIComponent(clientId)}`}
            className="inline-flex rounded-lg border border-slate-600 px-4 py-2 text-sm text-white hover:bg-slate-800"
          >
            Conectar Perfil da Empresa
          </a>
          {businessProfileState && (
            <p role={businessProfileState === 'conectado' ? 'status' : 'alert'}>
              {Object.hasOwn(businessProfileMessages, businessProfileState)
                ? businessProfileMessages[businessProfileState]
                : 'Conexão pendente. Não foi possível concluir a consulta ao Google.'}
            </p>
          )}
        </Section>

        <Section title="Google Ads">
          <Field label="Customer ID" hint="ex: 162-897-1213">
            <input value={form.google_ads_customer_id || ''} onChange={e => set('google_ads_customer_id', e.target.value)}
              placeholder="162-897-1213" className={INPUT} />
          </Field>
          <Field label="AW-ID (snippet Shopify)" hint="AW-XXXXXXXXXX — para o script de remarketing">
            <input value={form.google_ads_aw_id || ''} onChange={e => set('google_ads_aw_id', e.target.value)}
              placeholder="AW-123456789" className={INPUT} />
          </Field>
          <Field label="Conversion Action ID — Compra">
            <input value={form.google_ads_conversion_action_id || ''} onChange={e => set('google_ads_conversion_action_id', e.target.value)}
              placeholder="11392887484" className={INPUT} />
          </Field>
          <Field label="Conversion Action ID — Add to Cart">
            <input value={form.google_ads_add_to_cart_action_id || ''} onChange={e => set('google_ads_add_to_cart_action_id', e.target.value)}
              placeholder="11392887485" className={INPUT} />
          </Field>
          <Field label="Conversion Action ID — Checkout Iniciado">
            <input value={form.google_ads_checkout_action_id || ''} onChange={e => set('google_ads_checkout_action_id', e.target.value)}
              placeholder="11392887486" className={INPUT} />
          </Field>
          <Field label="Autenticação OAuth">
            {form.google_ads_refresh_token ? (
              <div className="flex items-center justify-between px-3 py-2.5 bg-emerald-500/10 border border-emerald-500/20 rounded-lg">
                <div className="flex items-center gap-2 text-emerald-400 text-sm">
                  <CheckCircle size={14} />
                  Conta Google Ads vinculada
                </div>
                <a
                  href={`/api/google-ads/oauth/start?clientId=${encodeURIComponent(clientId)}`}
                  className="text-xs text-indigo-400 hover:text-indigo-300 transition-colors"
                >
                  Reconectar Google
                </a>
                <button
                  type="button"
                  onClick={handleDisconnectGoogle}
                  className="text-xs text-slate-500 hover:text-red-400 transition-colors"
                >
                  Desconectar
                </button>
              </div>
            ) : (
              <a
                href={`/api/google-ads/oauth/start?clientId=${clientId}`}
                className="flex items-center justify-center gap-2 w-full bg-[#0f1117] border border-[#2a2f3e] hover:border-indigo-500 text-slate-300 hover:text-white text-sm font-medium py-2.5 rounded-lg transition-colors"
              >
                <svg width="16" height="16" viewBox="0 0 24 24" fill="currentColor" className="text-slate-400">
                  <path d="M22.56 12.25c0-.78-.07-1.53-.2-2.25H12v4.26h5.92c-.26 1.37-1.04 2.53-2.21 3.31v2.77h3.57c2.08-1.92 3.28-4.74 3.28-8.09z" fill="#4285F4"/>
                  <path d="M12 23c2.97 0 5.46-.98 7.28-2.66l-3.57-2.77c-.98.66-2.23 1.06-3.71 1.06-2.86 0-5.29-1.93-6.16-4.53H2.18v2.84C3.99 20.53 7.7 23 12 23z" fill="#34A853"/>
                  <path d="M5.84 14.09c-.22-.66-.35-1.36-.35-2.09s.13-1.43.35-2.09V7.07H2.18C1.43 8.55 1 10.22 1 12s.43 3.45 1.18 4.93l2.85-2.22.81-.62z" fill="#FBBC05"/>
                  <path d="M12 5.38c1.62 0 3.06.56 4.21 1.64l3.15-3.15C17.45 2.09 14.97 1 12 1 7.7 1 3.99 3.47 2.18 7.07l3.66 2.84c.87-2.6 3.3-4.53 6.16-4.53z" fill="#EA4335"/>
                </svg>
                Conectar Google Ads
              </a>
            )}
          </Field>
        </Section>

        <Section title="Google Merchant Center">
          <Field label="Merchant ID" hint="ID numérico da conta no Google Merchant Center (ex: 123456789)">
            <input
              value={mcId}
              onChange={e => { setMcId(e.target.value); setMcMsg(null) }}
              placeholder="123456789"
              className={INPUT}
            />
          </Field>
          <Field label="Refresh Token OAuth" hint="Token com escopo https://www.googleapis.com/auth/content — gere via Google OAuth Playground">
            {form.merchant_center_refresh_token ? (
              <div className="space-y-2">
                <div className="flex items-center justify-between px-3 py-2.5 bg-emerald-500/10 border border-emerald-500/20 rounded-lg">
                  <div className="flex items-center gap-2 text-emerald-400 text-sm">
                    <CheckCircle size={14} />
                    Merchant Center vinculado (ID: {form.merchant_center_id})
                  </div>
                  <button
                    type="button"
                    onClick={handleDisconnectMerchant}
                    className="text-xs text-slate-500 hover:text-red-400 transition-colors"
                  >
                    Desconectar
                  </button>
                </div>
                <div className="space-y-2">
                  <p className="text-xs text-slate-500">Para reconectar, preencha um novo refresh token abaixo:</p>
                  <input
                    type="password"
                    value={mcToken}
                    onChange={e => { setMcToken(e.target.value); setMcMsg(null) }}
                    placeholder="1//0g... (novo token)"
                    className={INPUT}
                  />
                </div>
              </div>
            ) : (
              <input
                type="password"
                value={mcToken}
                onChange={e => { setMcToken(e.target.value); setMcMsg(null) }}
                placeholder="1//0g..."
                className={INPUT}
              />
            )}
          </Field>
          <div className="flex items-center gap-3 flex-wrap">
            <button
              type="button"
              onClick={saveMerchantCenter}
              disabled={mcSaving || !mcId.trim() || !mcToken.trim()}
              className="flex items-center gap-2 bg-[#0f1117] border border-[#2a2f3e] hover:border-indigo-500 disabled:opacity-50 text-slate-300 hover:text-white text-sm font-medium px-4 py-2 rounded-lg transition-colors"
            >
              {mcSaving ? <><Loader2 size={14} className="animate-spin" />Salvando…</> : <><Save size={14} />Salvar Merchant Center</>}
            </button>
            {mcMsg && (
              <span className={`text-xs ${mcMsg.ok ? 'text-emerald-400' : 'text-red-400'}`}>
                {mcMsg.ok ? '✓' : '✗'} {mcMsg.text}
              </span>
            )}
          </div>
        </Section>

        <Section title="TikTok Ads">
          <Field label="Pixel Code" hint="TikTok Pixel Code (ex: C3XXXXXXXXXXXX)">
            <input value={form.tiktok_pixel_id || ''} onChange={e => set('tiktok_pixel_id', e.target.value)}
              placeholder="C3XXXXXXXXXXXX" className={INPUT} />
          </Field>
          <Field label="Events API Access Token">
            <input type="password" value={form.tiktok_access_token || ''} onChange={e => set('tiktok_access_token', e.target.value)}
              placeholder="TikTok Events API token..." className={INPUT} />
          </Field>
          <Field label="Advertiser ID" hint="ID da conta no TikTok Ads Manager — necessário para sincronizar gasto diário">
            <input value={form.tiktok_advertiser_id || ''} onChange={e => set('tiktok_advertiser_id', e.target.value)}
              placeholder="7012345678901234567" className={INPUT} />
          </Field>
        </Section>

        <Section title="Alertas e notificações">
          {/* Multi-email list */}
          <Field label="Emails para relatórios e alertas" hint="todos os endereços receberão relatórios semanais, mensais e alertas críticos">
            <div className="space-y-2">
              {emailList.map((addr, i) => (
                <div key={i} className="flex items-center gap-2">
                  <input
                    type="email"
                    value={addr}
                    onChange={e => updateEmail(i, e.target.value)}
                    placeholder="marketing@empresa.com"
                    className={INPUT + ' flex-1'}
                  />
                  <button
                    type="button"
                    onClick={() => removeEmail(i)}
                    className="shrink-0 p-2 text-slate-600 hover:text-red-400 transition-colors"
                    title="Remover email"
                  >
                    <Trash2 size={13} />
                  </button>
                </div>
              ))}
              <div className="flex items-center gap-3 pt-1">
                <button
                  type="button"
                  onClick={addEmail}
                  className="flex items-center gap-1.5 text-xs text-indigo-400 hover:text-indigo-300 transition-colors"
                >
                  <Plus size={12} /> Adicionar email
                </button>
                {emailList.some(e => e.trim()) && (
                  <>
                    <span className="text-slate-700">·</span>
                    <button
                      type="button"
                      onClick={testEmail}
                      disabled={testingEmail}
                      className="flex items-center gap-1.5 text-xs text-slate-400 hover:text-white bg-[#0f1117] border border-[#2a2f3e] hover:border-slate-600 px-3 py-1.5 rounded-lg transition-colors disabled:opacity-50"
                    >
                      {testingEmail ? <Loader2 size={11} className="animate-spin" /> : <Send size={11} />}
                      Enviar teste
                    </button>
                    {emailTestMsg && (
                      <span className={`text-xs ${emailTestMsg.ok ? 'text-emerald-400' : 'text-red-400'}`}>
                        {emailTestMsg.ok ? '✓' : '✗'} {emailTestMsg.text}
                      </span>
                    )}
                  </>
                )}
              </div>
              {emailList.length === 0 && (
                <p className="text-xs text-slate-600">Nenhum email cadastrado. Clique em "Adicionar email" para começar.</p>
              )}
            </div>
          </Field>

          {/* WhatsApp group */}
          <Field label="Grupo WhatsApp" hint="Resumo semanal/mensal + alertas críticos enviados para o grupo da empresa">
            <div className="space-y-2">
              {form.whatsapp_group_jid ? (
                <div className="flex items-center gap-2">
                  <div className="flex-1 flex items-center gap-2 bg-emerald-500/10 border border-emerald-500/20 rounded-lg px-3 py-2">
                    <MessageSquare size={13} className="text-emerald-400 shrink-0" />
                    <span className="text-xs text-emerald-300 font-mono truncate">{form.whatsapp_group_jid}</span>
                  </div>
                  <button
                    type="button"
                    onClick={() => { set('whatsapp_group_jid', ''); setWaResolveMsg(null) }}
                    className="p-2 text-slate-600 hover:text-red-400 transition-colors shrink-0"
                    title="Remover grupo"
                  >
                    <Trash2 size={13} />
                  </button>
                </div>
              ) : (
                <div className="space-y-2">
                  <div className="flex gap-2">
                    <input
                      value={waGroupInput}
                      onChange={e => setWaGroupInput(e.target.value)}
                      placeholder="https://chat.whatsapp.com/... ou JID (120363xxx@g.us)"
                      className={INPUT + ' flex-1'}
                    />
                    <button
                      type="button"
                      onClick={resolveWAGroup}
                      disabled={resolvingWA || !waGroupInput.trim()}
                      className="flex items-center gap-1.5 text-xs bg-emerald-700 hover:bg-emerald-600 disabled:opacity-50 text-white px-3 py-2 rounded-lg transition-colors shrink-0"
                    >
                      {resolvingWA ? <Loader2 size={11} className="animate-spin" /> : <MessageSquare size={11} />}
                      Resolver
                    </button>
                  </div>
                  {waResolveMsg && (
                    <p className={`text-xs ${waResolveMsg.ok ? 'text-emerald-400' : 'text-red-400'}`}>
                      {waResolveMsg.ok ? '✓' : '✗'} {waResolveMsg.text}
                    </p>
                  )}
                  <p className="text-xs text-slate-600">Cole o link de convite do grupo ou o JID direto. Salve após resolver.</p>
                </div>
              )}
            </div>
          </Field>
          <Field label="Relatórios de tráfego pago" hint="gera os relatórios semanal e mensal para este cliente">
            <label className="flex items-start gap-3 cursor-pointer">
              <input
                type="checkbox"
                checked={form.reports_enabled ?? false}
                onChange={e => set('reports_enabled', e.target.checked)}
                className="w-4 h-4 mt-0.5 accent-indigo-500 shrink-0"
              />
              <span>
                <span className="block text-sm text-slate-300">Ativar relatórios automáticos</span>
                <span className="block text-xs text-slate-500 mt-0.5">
                  Perfil {(form.client_type || 'ecommerce') === 'leads' ? 'Leads' : 'E-commerce'} — ajuste o tipo de cliente em Dados básicos.
                </span>
              </span>
            </label>
          </Field>
          {/* Pre-paid balance alerts */}
          <Field label="Conta Pré-Paga Meta Ads"
            hint="Ativa alerta de saldo baixo quando o crédito da conta Meta estiver abaixo do limite">
            <div className="space-y-3">
              <label className="flex items-center gap-3 cursor-pointer">
                <input
                  type="checkbox"
                  checked={form.meta_prepaid ?? false}
                  onChange={e => set('meta_prepaid', e.target.checked)}
                  className="w-4 h-4 rounded border-slate-600 bg-[#0f1117] text-indigo-600 focus:ring-indigo-500"
                />
                <span className="text-sm text-slate-300">Cliente usa conta pré-paga Meta Ads</span>
              </label>
              {form.meta_prepaid && (
                <div>
                  <label className="block text-xs text-slate-400 mb-1">Alerta quando saldo &lt; R$</label>
                  <input
                    type="number" min="0" step="50"
                    value={form.meta_balance_threshold ?? 200}
                    onChange={e => set('meta_balance_threshold', e.target.value)}
                    className={INPUT + ' w-40'}
                  />
                </div>
              )}
            </div>
          </Field>
          <Field label="Conta Pré-Paga Google Ads"
            hint="Ativa alerta quando o orçamento mensal restante for inferior ao burn rate de X dias">
            <div className="space-y-3">
              <label className="flex items-center gap-3 cursor-pointer">
                <input
                  type="checkbox"
                  checked={form.google_prepaid ?? false}
                  onChange={e => set('google_prepaid', e.target.checked)}
                  className="w-4 h-4 rounded border-slate-600 bg-[#0f1117] text-indigo-600 focus:ring-indigo-500"
                />
                <span className="text-sm text-slate-300">Cliente usa conta pré-paga Google Ads</span>
              </label>
              {form.google_prepaid && (
                <div>
                  <label className="block text-xs text-slate-400 mb-1">Alerta quando restar menos de R$</label>
                  <input
                    type="number" min="0" step="50"
                    value={form.google_balance_threshold ?? 200}
                    onChange={e => set('google_balance_threshold', e.target.value)}
                    className={INPUT + ' w-40'}
                  />
                </div>
              )}
            </div>
          </Field>

          <Field label="Slack Webhook URL">
            <div className="space-y-2">
              <input value={form.slack_webhook_url || ''} onChange={e => set('slack_webhook_url', e.target.value)}
                placeholder="https://hooks.slack.com/services/..." className={INPUT} />
              {form.slack_webhook_url && (
                <div className="flex items-center gap-2">
                  <button
                    type="button"
                    onClick={testSlack}
                    disabled={testingSlack}
                    className="flex items-center gap-1.5 text-xs text-slate-400 hover:text-white bg-[#0f1117] border border-[#2a2f3e] hover:border-slate-600 px-3 py-1.5 rounded-lg transition-colors disabled:opacity-50"
                  >
                    {testingSlack ? <Loader2 size={11} className="animate-spin" /> : <Zap size={11} />}
                    Testar webhook
                  </button>
                  {slackTestMsg && (
                    <span className={`text-xs ${slackTestMsg.ok ? 'text-emerald-400' : 'text-red-400'}`}>
                      {slackTestMsg.ok ? '✓' : '✗'} {slackTestMsg.text}
                    </span>
                  )}
                </div>
              )}
            </div>
          </Field>
          <Field label="Webhook Secret" hint="segredo compartilhado para autenticar webhooks de Klaviyo, etc.">
            <input
              type="password"
              value={form.webhook_secret || ''}
              onChange={e => set('webhook_secret', e.target.value)}
              placeholder={form.webhook_secret ? '••••••••••••••••' : 'meu-segredo-secreto'}
              className={INPUT}
            />
            {form.webhook_secret && (
              <p className="text-xs text-slate-500 mt-1.5">
                URL Klaviyo: <code className="bg-[#0f1117] px-1 rounded text-slate-400">
                  {process.env.NEXT_PUBLIC_API_URL || 'https://api.noroia.com'}/webhook/klaviyo/{clientId}
                </code>
              </p>
            )}
          </Field>
        </Section>

        {error && (
          <p className="text-sm text-red-400 bg-red-500/10 border border-red-500/20 rounded-lg px-4 py-3">{error}</p>
        )}
        {saved && (
          <div className="flex items-center gap-2 text-emerald-400 text-sm bg-emerald-500/10 border border-emerald-500/20 rounded-lg px-4 py-3">
            <CheckCircle size={14} />
            Configurações salvas com sucesso.
          </div>
        )}

        <div className="flex gap-3">
          <Link href={`/clients/${clientId}/dashboard`}
            className="flex-1 flex items-center justify-center bg-[#1a1f2e] hover:bg-[#252b3b] border border-[#2a2f3e] text-slate-300 text-sm font-medium py-2.5 rounded-lg transition-colors">
            Ver dashboard
          </Link>
          <button type="submit" disabled={saving}
            className="flex-1 flex items-center justify-center gap-2 bg-indigo-600 hover:bg-indigo-700 disabled:opacity-60 text-white text-sm font-medium py-2.5 rounded-lg transition-colors">
            {saving ? <><Loader2 size={14} className="animate-spin" />Salvando...</> : <><Save size={14} />Salvar</>}
          </button>
        </div>
      </form>

      {/* Acesso Portal do Cliente */}
      <div className="mt-8 bg-[#1a1f2e] border border-[#2a2f3e] rounded-xl p-5">
        <h3 className="text-xs font-semibold text-slate-400 uppercase tracking-wide mb-1">Acesso Portal do Cliente</h3>
        <p className="text-xs text-slate-500 mb-4">
          Crie um login com email e senha para o cliente acessar o portal.
          Link:{' '}
          <span className="text-indigo-400 font-mono text-[11px] select-all">
            {typeof window !== 'undefined' ? window.location.origin : ''}/portal/{clientId}/dashboard
          </span>
        </p>

        <div className="flex items-end gap-2 mb-4 flex-wrap">
          <div>
            <label className="block text-[10px] text-slate-500 mb-1">Email</label>
            <input
              type="email"
              value={portalEmail}
              onChange={e => { setPortalEmail(e.target.value); setPortalMsg(null) }}
              placeholder="email@docliente.com"
              className="bg-[#0f1117] border border-[#2a2f3e] rounded-lg px-3 py-2 text-xs text-white placeholder-slate-600 outline-none focus:border-indigo-500 w-56"
            />
          </div>
          <div>
            <label className="block text-[10px] text-slate-500 mb-1">Senha</label>
            <input
              type="text"
              value={portalPassword}
              onChange={e => { setPortalPassword(e.target.value); setPortalMsg(null) }}
              placeholder="mínimo 6 caracteres"
              className="bg-[#0f1117] border border-[#2a2f3e] rounded-lg px-3 py-2 text-xs text-white placeholder-slate-600 outline-none focus:border-indigo-500 w-44"
            />
          </div>
          <button
            onClick={invitePortalUser}
            disabled={portalInviting || !portalEmail.trim() || portalPassword.trim().length < 6}
            className="flex items-center gap-1.5 bg-indigo-600 hover:bg-indigo-500 disabled:opacity-50 text-white text-xs font-medium px-3 py-2 rounded-lg transition-colors"
          >
            {portalInviting ? <Loader2 size={12} className="animate-spin" /> : <Plus size={12} />}
            Criar usuário
          </button>
        </div>

        {portalMsg && (
          <p className={`text-xs mb-3 ${portalMsg.ok ? 'text-emerald-400' : 'text-red-400'}`}>
            {portalMsg.ok ? <CheckCircle size={12} className="inline mr-1" /> : <AlertCircle size={12} className="inline mr-1" />}
            {portalMsg.text}
          </p>
        )}

        {portalUsers.length > 0 ? (
          <div className="space-y-2">
            {portalUsers.map(u => (
              <div key={u.id} className="bg-[#0f1117] rounded-lg px-3 py-2">
                <div className="flex items-center justify-between">
                  <div>
                    <p className="text-xs text-white">{u.email}</p>
                    <p className="text-[10px] text-slate-600">desde {new Date(u.created_at).toLocaleDateString('pt-BR')}</p>
                  </div>
                  <div className="flex items-center gap-2">
                    <button
                      onClick={() => { setResetTarget(resetTarget === u.email ? null : u.email); setResetPassword(''); setPortalMsg(null) }}
                      className="text-xs text-slate-500 hover:text-indigo-400 transition-colors"
                    >
                      Trocar senha
                    </button>
                    <button
                      onClick={() => removePortalUser(u.id, u.email)}
                      disabled={portalRemoving === u.id}
                      className="text-slate-600 hover:text-red-400 transition-colors disabled:opacity-50"
                    >
                      {portalRemoving === u.id ? <Loader2 size={13} className="animate-spin" /> : <Trash2 size={13} />}
                    </button>
                  </div>
                </div>
                {resetTarget === u.email && (
                  <div className="flex items-center gap-2 mt-2 pt-2 border-t border-[#2a2f3e]">
                    <input
                      type="text"
                      value={resetPassword}
                      onChange={e => setResetPassword(e.target.value)}
                      placeholder="nova senha (mín. 6 caracteres)"
                      className="bg-[#1a1f2e] border border-[#2a2f3e] rounded px-2 py-1 text-xs text-white placeholder-slate-600 outline-none focus:border-indigo-500 flex-1"
                    />
                    <button
                      onClick={() => resetPortalPassword(u.email)}
                      disabled={resetBusy || resetPassword.trim().length < 6}
                      className="text-xs bg-indigo-600 hover:bg-indigo-500 disabled:opacity-50 text-white px-2 py-1 rounded transition-colors"
                    >
                      {resetBusy ? <Loader2 size={11} className="animate-spin" /> : 'Salvar'}
                    </button>
                  </div>
                )}
              </div>
            ))}
          </div>
        ) : (
          <p className="text-xs text-slate-600">Nenhum usuário criado ainda.</p>
        )}
      </div>

      {/* Privacidade & LGPD — direito à eliminação */}
      <div className="mt-8 bg-[#1a1f2e] border border-[#2a2f3e] rounded-xl p-5">
        <h3 className="text-xs font-semibold text-slate-400 uppercase tracking-wide mb-1">Privacidade & LGPD</h3>
        <p className="text-xs text-slate-500 mb-4">
          Atende a solicitação de eliminação de um titular: anonimiza os dados pessoais (email, telefone, nome, IP, CEP)
          nos pedidos, visitantes e eventos, mantendo só o registro financeiro mínimo. Ação irreversível.
        </p>
        <div className="flex items-center gap-2 flex-wrap">
          <input
            type="email"
            value={lgpdEmail}
            onChange={e => { setLgpdEmail(e.target.value); setLgpdResult(null) }}
            placeholder="email@dotitular.com"
            className="bg-[#0f1117] border border-[#2a2f3e] rounded-lg px-3 py-2 text-xs text-white placeholder-slate-600 outline-none focus:border-indigo-500 w-64"
          />
          <button
            onClick={lgpdPreview}
            disabled={lgpdBusy !== null || !lgpdEmail.trim()}
            className="flex items-center gap-1.5 bg-[#0f1117] hover:bg-[#252b3b] border border-[#2a2f3e] disabled:opacity-50 text-slate-300 text-xs px-3 py-2 rounded-lg"
          >
            {lgpdBusy === 'preview' ? <Loader2 size={12} className="animate-spin" /> : null} Pré-visualizar
          </button>
          <button
            onClick={lgpdForget}
            disabled={lgpdBusy !== null || !lgpdEmail.trim()}
            className="flex items-center gap-1.5 bg-red-600/90 hover:bg-red-600 disabled:opacity-50 text-white text-xs font-medium px-3 py-2 rounded-lg"
          >
            {lgpdBusy === 'forget' ? <Loader2 size={12} className="animate-spin" /> : <Trash2 size={12} />} Apagar dados
          </button>
        </div>
        {lgpdResult && (
          <div className={`mt-3 text-xs rounded-lg px-4 py-2.5 border ${
            lgpdResult.kind === 'forget'
              ? 'bg-emerald-500/10 border-emerald-500/20 text-emerald-300'
              : 'bg-slate-500/10 border-slate-500/20 text-slate-300'
          }`}>
            {lgpdResult.kind === 'preview'
              ? `Encontrados: ${lgpdResult.data.orders} pedido(s), ${lgpdResult.data.visitors} visitante(s), ${lgpdResult.data.attribution_cookies} cookie(s).`
              : `Concluído: ${lgpdResult.data.orders_anonymized} pedido(s) anonimizado(s), ${lgpdResult.data.visitors_anonymized} visitante(s), ${lgpdResult.data.events_anonymized} evento(s), ${lgpdResult.data.attribution_cookies_deleted} cookie(s) apagado(s).`}
          </div>
        )}
      </div>

      {/* Relatórios — delivery settings */}
      <div className="mt-8 bg-[#1a1f2e] border border-[#2a2f3e] rounded-xl p-5">
        <h3 className="text-xs font-semibold text-slate-400 uppercase tracking-wide mb-1">Relatórios</h3>
        <p className="text-xs text-slate-500 mb-4">
          Configure a entrega de relatórios canônicos. Aprovação humana é sempre obrigatória antes do envio.
          Destinatários são endereços internos da agência — não informar email de cliente.
        </p>

        {dsLoading ? (
          <div className="flex items-center gap-2 text-xs text-slate-500">
            <Loader2 size={12} className="animate-spin" /> Carregando…
          </div>
        ) : dsDraft && (
          <div className="space-y-5">
            {/* Enabled toggles */}
            <div className="flex flex-wrap gap-5">
              <label className="flex items-center gap-2 cursor-pointer">
                <input
                  type="checkbox"
                  checked={dsDraft.weekly_enabled}
                  onChange={e => setDsDraft(d => d ? { ...d, weekly_enabled: e.target.checked } : d)}
                  disabled={dsSaving}
                  className="rounded border-slate-600 bg-[#0f1117] text-indigo-500 focus:ring-0"
                />
                <span className="text-xs text-slate-300">Habilitar semanal</span>
              </label>
              <label className="flex items-center gap-2 cursor-pointer">
                <input
                  type="checkbox"
                  checked={dsDraft.monthly_enabled}
                  onChange={e => setDsDraft(d => d ? { ...d, monthly_enabled: e.target.checked } : d)}
                  disabled={dsSaving}
                  className="rounded border-slate-600 bg-[#0f1117] text-indigo-500 focus:ring-0"
                />
                <span className="text-xs text-slate-300">Habilitar mensal</span>
              </label>
            </div>

            {/* Schedule timing — shown only when at least one is enabled */}
            {(dsDraft.weekly_enabled || dsDraft.monthly_enabled) && (
              <div className="space-y-3 pt-2 border-t border-[#2a2f3e]">
                <p className="text-[10px] text-slate-500 uppercase tracking-wider">Horário de disparo — horário de Brasília (America/Sao_Paulo, UTC−3)</p>
                {dsDraft.weekly_enabled && (
                  <div className="flex flex-wrap gap-2 items-center">
                    <span className="text-xs text-slate-400 w-14 shrink-0">Semanal</span>
                    <select value={dsDraft.weekly_day_of_week ?? 0}
                      onChange={e => setDsDraft(d => d ? { ...d, weekly_day_of_week: +e.target.value } : d)}
                      disabled={dsSaving}
                      className="bg-[#0f1117] border border-[#2a2f3e] rounded px-2 py-1 text-xs text-white outline-none focus:border-indigo-500">
                      {['Segunda','Terça','Quarta','Quinta','Sexta','Sábado','Domingo'].map((d,i) => (
                        <option key={i} value={i}>{d}</option>
                      ))}
                    </select>
                    <select value={dsDraft.weekly_hour ?? 8}
                      onChange={e => setDsDraft(d => d ? { ...d, weekly_hour: +e.target.value } : d)}
                      disabled={dsSaving}
                      className="bg-[#0f1117] border border-[#2a2f3e] rounded px-2 py-1 text-xs text-white outline-none focus:border-indigo-500">
                      {Array.from({length:24},(_,h) => {
                        const utc = (h + 3) % 24
                        return <option key={h} value={h}>{String(h).padStart(2,'0')}:00 Brasília = {String(utc).padStart(2,'0')}:00 UTC</option>
                      })}
                    </select>
                  </div>
                )}
                {dsDraft.monthly_enabled && (
                  <div className="flex flex-wrap gap-2 items-center">
                    <span className="text-xs text-slate-400 w-14 shrink-0">Mensal</span>
                    <select value={dsDraft.monthly_day_of_month ?? 1}
                      onChange={e => setDsDraft(d => d ? { ...d, monthly_day_of_month: +e.target.value } : d)}
                      disabled={dsSaving}
                      className="bg-[#0f1117] border border-[#2a2f3e] rounded px-2 py-1 text-xs text-white outline-none focus:border-indigo-500">
                      {Array.from({length:28},(_,i) => (
                        <option key={i+1} value={i+1}>Dia {i+1}</option>
                      ))}
                    </select>
                    <select value={dsDraft.monthly_hour ?? 8}
                      onChange={e => setDsDraft(d => d ? { ...d, monthly_hour: +e.target.value } : d)}
                      disabled={dsSaving}
                      className="bg-[#0f1117] border border-[#2a2f3e] rounded px-2 py-1 text-xs text-white outline-none focus:border-indigo-500">
                      {Array.from({length:24},(_,h) => {
                        const utc = (h + 3) % 24
                        return <option key={h} value={h}>{String(h).padStart(2,'0')}:00 Brasília = {String(utc).padStart(2,'0')}:00 UTC</option>
                      })}
                    </select>
                  </div>
                )}
              </div>
            )}

            {/* Human approval — read-only */}
            <div className="flex items-center gap-2">
              <CheckCircle size={12} className="text-emerald-400 shrink-0" />
              <span className="text-xs text-slate-400">Aprovação humana sempre obrigatória</span>
            </div>

            {/* Recipients list */}
            <div>
              <p className="text-xs font-medium text-slate-300 mb-2">Destinatários</p>
              <div className="space-y-2 mb-3">
                {dsDraft.recipients.length === 0 ? (
                  <p className="text-xs text-slate-600">Nenhum destinatário configurado.</p>
                ) : dsDraft.recipients.map(r => (
                  <div key={r.id} className="flex items-center gap-2 bg-[#0f1117] rounded-lg border border-[#2a2f3e] px-3 py-2">
                    <span className={`w-1.5 h-1.5 rounded-full shrink-0 ${r.active ? 'bg-emerald-400' : 'bg-slate-600'}`} />
                    <span className="text-xs text-slate-300 font-medium flex-1 min-w-0 truncate">{r.name}</span>
                    <span className="text-[10px] text-slate-500 truncate max-w-[160px]">{r.email}</span>
                    <button
                      onClick={() => setDsDraft(d => d ? { ...d, recipients: d.recipients.map(x => x.id === r.id ? { ...x, active: !x.active } : x) } : d)}
                      disabled={dsSaving}
                      className="text-[10px] text-slate-500 hover:text-slate-300 shrink-0 disabled:opacity-50"
                    >
                      {r.active ? 'Desativar' : 'Ativar'}
                    </button>
                    <button
                      onClick={() => setDsDraft(d => d ? { ...d, recipients: d.recipients.filter(x => x.id !== r.id) } : d)}
                      disabled={dsSaving}
                      className="text-slate-600 hover:text-red-400 transition-colors shrink-0 disabled:opacity-50"
                    >
                      <Trash2 size={11} />
                    </button>
                  </div>
                ))}
              </div>

              {/* Add recipient row */}
              <div className="flex gap-2 flex-wrap items-center">
                <input
                  type="text"
                  value={dsNewName}
                  onChange={e => setDsNewName(e.target.value)}
                  placeholder="Nome"
                  className="bg-[#0f1117] border border-[#2a2f3e] rounded px-2 py-1.5 text-xs text-white placeholder-slate-600 outline-none focus:border-indigo-500 w-32"
                />
                <input
                  type="email"
                  value={dsNewEmail}
                  onChange={e => setDsNewEmail(e.target.value)}
                  placeholder="email@norolabs.com.br"
                  className="bg-[#0f1117] border border-[#2a2f3e] rounded px-2 py-1.5 text-xs text-white placeholder-slate-600 outline-none focus:border-indigo-500 flex-1 min-w-[180px]"
                />
                <button
                  onClick={() => {
                    if (!dsNewName.trim() || !dsNewEmail.trim()) return
                    const newRec = { id: crypto.randomUUID(), name: dsNewName.trim(), email: dsNewEmail.trim().toLowerCase(), active: true }
                    setDsDraft(d => d ? { ...d, recipients: [...d.recipients, newRec] } : d)
                    setDsNewName(''); setDsNewEmail('')
                  }}
                  disabled={!dsNewName.trim() || !dsNewEmail.trim() || dsSaving}
                  className="flex items-center gap-1 bg-indigo-600 hover:bg-indigo-500 disabled:opacity-50 text-white text-xs px-2 py-1.5 rounded transition-colors shrink-0"
                >
                  <Plus size={11} />
                  Adicionar
                </button>
              </div>
            </div>

            {/* Save button */}
            <div className="pt-3 border-t border-[#2a2f3e] flex items-center gap-4">
              <button
                onClick={() => dsDraft && saveDS(dsDraft)}
                disabled={!dsDirty || dsSaving}
                className="flex items-center gap-1.5 text-xs font-medium px-4 py-2 rounded-lg transition-colors bg-indigo-600 hover:bg-indigo-500 disabled:opacity-40 disabled:cursor-not-allowed text-white"
              >
                {dsSaving
                  ? <><Loader2 size={11} className="animate-spin" /> Salvando…</>
                  : <><Save size={11} /> Salvar configurações</>
                }
              </button>
              {dsMsg && (
                <p className={`text-xs ${dsMsg.ok ? 'text-emerald-400' : 'text-red-400'}`}>{dsMsg.text}</p>
              )}
            </div>
          </div>
        )}
      </div>
    </div>
  )
}

type HealthStatus = 'ok' | 'warning' | 'error' | 'inactive'

function healthDot(status: HealthStatus) {
  const colors: Record<HealthStatus, string> = {
    ok:       'bg-emerald-400',
    warning:  'bg-yellow-400',
    error:    'bg-red-400',
    inactive: 'bg-slate-600',
  }
  return <span className={`w-2 h-2 rounded-full shrink-0 ${colors[status]}`} />
}

function IntegrationHealth({ form }: { form: Partial<ClientRow> }) {
  const daysUntilExpiry = form.meta_token_expires_at
    ? Math.ceil((new Date(form.meta_token_expires_at).getTime() - Date.now()) / 86_400_000)
    : null

  const metaStatus: HealthStatus = !form.meta_access_token ? 'inactive'
    : form.meta_token_health === 'expired' ? 'error'
    : form.meta_token_health === 'expiring_soon' || (daysUntilExpiry != null && daysUntilExpiry <= 7) ? 'warning'
    : 'ok'

  const metaLabel = !form.meta_access_token ? 'não conectado'
    : metaStatus === 'error' ? 'token expirado'
    : daysUntilExpiry != null && daysUntilExpiry <= 30 ? `expira em ${daysUntilExpiry}d`
    : 'conectado'

  const items: { label: string; status: HealthStatus; detail: string }[] = [
    {
      label:  'Meta CAPI',
      status: metaStatus,
      detail: metaLabel,
    },
    {
      label:  'Google Ads',
      status: form.google_ads_refresh_token ? 'ok' : 'inactive',
      detail: form.google_ads_refresh_token ? 'conectado via OAuth' : 'não conectado',
    },
    {
      label:  'GA4',
      status: (form.ga4_measurement_id && form.ga4_api_secret) ? 'ok' : 'inactive',
      detail: form.ga4_measurement_id ? form.ga4_measurement_id : 'não configurado',
    },
    {
      label:  'TikTok',
      status: (form.tiktok_pixel_id && form.tiktok_access_token) ? 'ok' : 'inactive',
      detail: form.tiktok_pixel_id ? form.tiktok_pixel_id : 'não configurado',
    },
    {
      label:  'CNAME',
      status: form.tracking_cname_verified ? 'ok' : form.tracking_cname ? 'warning' : 'inactive',
      detail: form.tracking_cname_verified ? form.tracking_cname || 'verificado'
        : form.tracking_cname ? 'aguardando verificação'
        : 'não configurado',
    },
    {
      label:  'Merchant Center',
      status: (form.merchant_center_id && form.merchant_center_refresh_token) ? 'ok' : 'inactive',
      detail: form.merchant_center_id
        ? `ID: ${form.merchant_center_id}`
        : 'não configurado',
    },
  ]

  const hasIssue = items.some(i => i.status === 'error' || i.status === 'warning')

  return (
    <div className={`bg-[#1a1f2e] border rounded-xl p-4 mb-2 ${hasIssue ? 'border-yellow-500/30' : 'border-[#2a2f3e]'}`}>
      <p className="text-xs font-semibold text-slate-400 uppercase tracking-wide mb-3">Saúde das integrações</p>
      <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-6 gap-3">
        {items.map(({ label, status, detail }) => (
          <div key={label} className="flex items-start gap-2">
            <div className="mt-1">{healthDot(status)}</div>
            <div className="min-w-0">
              <p className="text-xs font-medium text-slate-300">{label}</p>
              <p className={`text-xs truncate ${
                status === 'error'   ? 'text-red-400'
                : status === 'warning' ? 'text-yellow-400'
                : status === 'ok'    ? 'text-emerald-400'
                : 'text-slate-600'
              }`}>{detail}</p>
            </div>
          </div>
        ))}
      </div>
    </div>
  )
}

function Section({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <div className="bg-[#1a1f2e] border border-[#2a2f3e] rounded-xl p-5">
      <h3 className="text-xs font-semibold text-slate-400 uppercase tracking-wide mb-4">{title}</h3>
      <div className="space-y-4">{children}</div>
    </div>
  )
}

function Field({ label, hint, children }: { label: string; hint?: string; children: React.ReactNode }) {
  return (
    <div>
      <label className="block text-xs font-medium text-slate-300 mb-1.5">
        {label}
        {hint && <span className="text-slate-500 font-normal ml-1">— {hint}</span>}
      </label>
      {children}
    </div>
  )
}
