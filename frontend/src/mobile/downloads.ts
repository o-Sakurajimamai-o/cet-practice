import { native } from './platform'
import type { Track } from '../listening'

// The two native shells stream a single, hash-verified byte range to a .part
// file. This queue is shared by the library, player and downloads page.
type Job = NonNullable<Track['job']>
const jobs = new Map<string, Job>()
let working = false
async function drain() {
  if (working) return
  working = true
  try {
    while (true) {
      const entry = [...jobs].find(([,job]) => job.state === 'queued')
      if (!entry) break
      const [id, job] = entry
      job.state = 'downloading'
      try {
        await native('download', id)
        jobs.delete(id)
      } catch (e: any) {
        if (jobs.get(id)?.state === 'stopping') jobs.delete(id)
        else {
          jobs.set(id,{state:'error', received:0, error:e.message || '下载失败，可稍后重试'})
          for (const [key, pending] of jobs) if (pending.state === 'queued') jobs.delete(key)
          break
        }
      }
    }
  } finally { working = false }
}

export async function manage(tracks: Track[], body?: {ids:string[]; action:string}) {
  if (body) {
    const valid = new Set(tracks.map(t => t.id))
    for (const id of body.ids) {
      if (!valid.has(id)) throw new Error('无效的听力编号')
      const current = jobs.get(id)
      if (body.action === 'download') {
        if (!current || current.state === 'error') jobs.set(id,{state:'queued',received:0})
      } else if (body.action === 'cancel') {
        if (current?.state === 'downloading') {
          current.state = 'stopping'
          await native('cancel',id)
        } else if (current?.state !== 'stopping') jobs.delete(id)
      } else if (body.action === 'remove' && !current) await native('remove',id)
    }
    void drain()
    return {ok:true}
  }
  const files = await native('files') as Record<string,number>
  return tracks.map(t => {
    const size = Math.abs(files[t.id] || 0)
    const ready = files[t.id] === t.size
    const job = jobs.get(t.id)
    return {...t,ready,managed:ready,partial:ready ? 0 : size,
      job:job ? {...job,received:size} : undefined}
  })
}
