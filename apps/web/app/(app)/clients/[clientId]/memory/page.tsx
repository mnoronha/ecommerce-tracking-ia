import { notFound } from 'next/navigation'
import { requireAgencyBffAuth } from '@/lib/bff-auth'
import { ClientMemoryEditor } from './editor'

export default async function MemoryPage({ params }: { params: Promise<{ clientId: string }> }) {
  const { clientId } = await params
  const access = await requireAgencyBffAuth({ clientRef: clientId, exactPixelId: true })
  if (!access.ok) notFound()
  return <ClientMemoryEditor key={clientId} clientId={clientId} />
}
