import { notFound } from 'next/navigation'
import { isAiPresencePortalEnabled } from '@/lib/ai-presence-portal'
import PresenceSummary from './summary'

export const dynamic = 'force-dynamic'

export default async function PresencePortalPage({ params }: { params: Promise<{ clientId: string }> }) {
  if (!isAiPresencePortalEnabled()) notFound()
  const { clientId } = await params
  return <PresenceSummary clientId={clientId} />
}
