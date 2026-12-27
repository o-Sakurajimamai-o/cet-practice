import { useCallback, useEffect, useRef, useState } from 'react'
import { api } from './api'
import Icon from './components/Icon'

export type Track = {
  id: string
  exam: 'cet4' | 'cet6'
  year: number
  month: number
  papers: {key: string; number: number}[]
  size: number
  ready: boolean
  managed: boolean
  partial: number
  job?: {state: 'queued' | 'downloading' | 'stopping' | 'error'; received: number; error?: string}
}
type Action = 'download' | 'cancel' | 'remove'

export const mib = (bytes: number) => (bytes / 1048576).toFixed(2) + ' MiB'
export const running = (t: Track) => !!t.job && t.job.state !== 'error'
export const remaining = (t: Track) => Math.max(0, t.size - (t.job?.received || t.partial || 0))

// One poller per visible page. The server queue survives route changes and window reloads.
export function useListening(enabled = true) {
  const [tracks, setTracks] = useState<Track[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const seq = useRef(0)
  const timer = useRef<number>()
  const mounted = useRef(false)
  const refresh = useCallback(async function reload() {
    const current = ++seq.current
    window.clearTimeout(timer.current)
    try {
      const rows = await api<Track[]>('/api/listening')
      if (current !== seq.current) return
      setTracks(rows)
      setError('')
      if (rows.some(running)) timer.current = window.setTimeout(reload, 900)
    } catch (e: any) {
      if (current === seq.current) setError(e.message || '无法读取听力目录')
    } finally {
      if (current === seq.current) setLoading(false)
    }
  }, [])
  useEffect(() => {
    if (!enabled) return
    mounted.current = true
    void refresh()
    window.addEventListener('focus', refresh)
    return () => {
      mounted.current = false
      ++seq.current
      window.clearTimeout(timer.current)
      window.removeEventListener('focus', refresh)
    }
  }, [refresh, enabled])
  async function change(rows: Track[], action: Action = 'download') {
    if (busy || !rows.length) return false
    setBusy(true)
    try {
      await api('/api/listening', { method: 'POST', body: JSON.stringify({ action, ids: rows.map(t => t.id) }) })
      if (mounted.current) await refresh()
      return true
    } catch (e: any) {
      setError(e.message || '操作失败')
      return false
    } finally { setBusy(false) }
  }
  const byPaper = new Map<string, Track>()
  for (const t of tracks) for (const p of t.papers) byPaper.set(p.key, t)
  return { tracks, byPaper, loading, refresh, change, error, busy }
}

export function DownloadButton({ track, audio, compact = false }: {
  track: Track; audio: ReturnType<typeof useListening>; compact?: boolean
}) {
  const state = track.job?.state
  const active = running(track)
  const label = state === 'queued' ? '排队中' : state === 'stopping' ? '暂停中'
    : state === 'downloading' ? Math.floor(track.job!.received * 100 / track.size) + '%'
    : state === 'error' ? '重试' : track.partial ? '继续下载' : compact ? '下载' : '下载听力'
  return <button type="button" className={compact ? 'sm audio-get' : 'sm primary audio-get'}
    disabled={audio.busy || state === 'stopping'}
    aria-label={label + (active ? '，点击暂停' : ' ' + mib(remaining(track)))}
    title={track.job?.error || (active ? '点击暂停下载' : '仅下载这一份音频，已下载的自动跳过')}
    onClick={() => void audio.change([track], active ? 'cancel' : 'download')}>
    <Icon name={active ? 'pause' : 'download'} size={14}/>{label}
    {!active && <span>{mib(remaining(track))}</span>}
  </button>
}
