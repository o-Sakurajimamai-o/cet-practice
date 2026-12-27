/** API 访问层：全部后端接口的薄封装。 */
import { mobile } from './mobile/platform'
import type { Exam } from './exam'

export class ApiError extends Error {
  constructor(message: string, readonly status: number) { super(message) }
}

export async function api<T = any>(path: string, init?: RequestInit): Promise<T> {
  if (mobile) return (await import('./mobile/service')).offline(path,init)
  const headers = new Headers(init?.headers)
  if (!headers.has('Content-Type')) headers.set('Content-Type', 'application/json')
  if (!headers.has('X-CET-Request')) headers.set('X-CET-Request', '1')
  const r = await fetch(path, {
    ...init,
    headers,
  })
  if (!r.ok) {
    let msg = `${r.status}`
    try {
      const detail = (await r.json()).detail
      if (typeof detail === 'string') msg = detail
      else if (Array.isArray(detail)) msg = detail.map(d => [d.loc?.join('.'), d.msg].filter(Boolean).join('：')).join('；') || msg
    } catch { /* The HTTP status still identifies non-JSON failures. */ }
    throw new ApiError(msg, r.status)
  }
  return r.json()
}

export const listPapers = (params: URLSearchParams = new URLSearchParams()) =>
  api(`/api/papers?${params}`)
export const paperDetail = (key: string) => api(`/api/papers/${key}`)
export const createSession = (paperKey: string, restart = false) =>
  api(`/api/sessions?paper_key=${encodeURIComponent(paperKey)}&restart=${restart}`, { method: 'POST' })
export const restartSession = (sid: number) =>
  api(`/api/sessions/${sid}/restart`, { method: 'POST' })
export const createRedo = (uids: string[]) =>
  api('/api/sessions/redo', { method: 'POST', body: JSON.stringify({ uids }) })
export const getSession = (sid: number) => api(`/api/sessions/${sid}`)
export const saveState = (sid: number, body: object) =>
  api(`/api/sessions/${sid}`, { method: 'PUT', body: JSON.stringify(body) })
export const saveDrafts = (sid: number, body: object) =>
  api(`/api/sessions/${sid}/drafts`, { method: 'PUT', body: JSON.stringify(body) })
export const markRevealed = (sid: number, uid: string) =>
  api(`/api/sessions/${sid}/reveal`, { method: 'POST', body: JSON.stringify({ uid }) })
export const submitSession = (sid: number) =>
  api(`/api/sessions/${sid}/submit`, { method: 'POST' })
// The practice page passes its session: before submission a kaoyan reveal then returns only that question's references.
export const questionDetail = (uid: string, sid?: number) =>
  api(`/api/questions/${encodeURIComponent(uid)}${sid ? `?session=${sid}` : ''}`)
export const addFavorite = (uid: string) =>
  api(`/api/favorites/${encodeURIComponent(uid)}`, { method: 'POST' })
export const delFavorite = (uid: string) =>
  api(`/api/favorites/${encodeURIComponent(uid)}`, { method: 'DELETE' })
export const saveNote = (uid: string, text: string) =>
  api(`/api/notes/${encodeURIComponent(uid)}`, { method: 'PUT', body: JSON.stringify({ text }) })
export const fixQuestion = (uid: string, field: string, value: any) =>
  api(`/api/questions/${encodeURIComponent(uid)}/fix`, { method: 'POST', body: JSON.stringify({ field, value }) })
export const wrongBook = () => api('/api/review/wrong')
export const favoritesList = () => api('/api/review/favorites')
// One request covers every board; the Review page filters by exam on the client.
export const historyList = () => api('/api/history?limit=1000')
export const reportApi = (exam?: Exam) => api(`/api/report${exam ? `?exam=${encodeURIComponent(exam)}` : ''}`)
export const backupImport = (data: object, merge: boolean) =>
  api(`/api/backup/import?merge=${merge}`, { method: 'POST', body: JSON.stringify({ data }) })

export interface AutoMergeSource {
  path: string
  db_path: string
  source_type: 'registry' | 'sibling'
  imported: Record<string, number>
  skipped: Record<string, number>
}

export interface AutoMergeNoticeData {
  id: string
  merged_at: string
  dismissed: boolean
  sources: AutoMergeSource[]
  totals: Record<string, number>
  skipped?: Record<string, number>
  skipped_total: number
  settings_migrated: string[]
}

export interface DiscoveredInstall {
  db_path: string
  home: string
  app_version?: string | null
  source_type: 'registry' | 'sibling'
  counts: Record<string, number>
  personal_count: number
  byo_count: number
  latest_timestamp?: string | null
  already_merged: boolean
}

export const getAutoMergeStatus = (): Promise<{ notice: AutoMergeNoticeData | null }> =>
  api('/api/backup/auto-merge/status')
export const dismissAutoMergeNotice = (): Promise<{ ok: boolean }> =>
  api('/api/backup/auto-merge/dismiss', { method: 'POST' })
export const discoverOldInstalls = (): Promise<{ installs: DiscoveredInstall[] }> =>
  api('/api/backup/discover')
export const mergeDiscoveredInstall = (dbPath: string, merge = true) =>
  api(`/api/backup/discover/merge?merge=${merge}`, { method: 'POST', body: JSON.stringify({ db_path: dbPath }) })

export async function backupImportDb(file: File, merge: boolean) {
  const form = new FormData()
  form.append('file', file)
  const r = await fetch(`/api/backup/import-db?merge=${merge}`, {
    method: 'POST',
    headers: { 'X-CET-Request': '1' },
    body: form,
  })
  if (!r.ok) {
    let msg = `${r.status}`
    try {
      const detail = (await r.json()).detail
      if (typeof detail === 'string') msg = detail
      else if (Array.isArray(detail)) msg = detail.map((d: any) => [d.loc?.join('.'), d.msg].filter(Boolean).join('：')).join('；') || msg
    } catch { /* ignore */ }
    throw new ApiError(msg, r.status)
  }
  return r.json()
}
export const allMarks = (exam?: Exam) => api(`/api/marks/all${exam ? `?exam=${encodeURIComponent(exam)}` : ''}`)
export const deleteMark = (id: string) => api(`/api/marks/${encodeURIComponent(id)}`, { method: 'DELETE' })
export const getSettings = () => api('/api/settings')
export const updateSettings = (body: { ai_grading?: boolean; resource_directory?: string; pdf_resource_directory?: string }) =>
  api('/api/settings', { method: 'PUT', body: JSON.stringify(body) })

export interface DictSuggestion {
  word: string
  phonetic?: string
  brief?: string
  exams?: string[]
}

export interface DictResult {
  query: string
  found: boolean
  word?: string
  lemma?: string | null
  phonetic?: string
  meanings?: string[]
  lemma_meanings?: string[]
  exams?: string[]
  reason?: string
  suggestions?: DictSuggestion[]
}

export const dictLookup = (q: string): Promise<DictResult> =>
  api(`/api/dict?q=${encodeURIComponent(q)}`)
export const dictSuggest = (q: string, limit = 8): Promise<{ query: string; suggestions: DictSuggestion[] }> =>
  api(`/api/dict/suggest?q=${encodeURIComponent(q)}&limit=${limit}`)
export const dictBatch = (words: string[]): Promise<{ items: Record<string, DictResult> }> =>
  api('/api/dict/batch', { method: 'POST', body: JSON.stringify({ words }) })

export const ANSWER_CHECK_ORDER = ['external_agree', 'disputed_resolved', 'disputed_unresolved', 'source_only', 'manual'] as const
export type AnswerCheckStatus = typeof ANSWER_CHECK_ORDER[number]
/** Badge text, identical to the backend `label`. Reference answers are never called 官方 or 标准. */
export const ANSWER_CHECK_LABEL: Record<AnswerCheckStatus, string> = {
  external_agree: '外部资料一致', disputed_resolved: '有分歧·已复核', disputed_unresolved: '有分歧·待裁定', source_only: '仅来源答案', manual: '已人工校正',
}
/** Default explanation per status, worded for a count of questions rather than one question. */
export const ANSWER_CHECK_NOTE: Record<AnswerCheckStatus, string> = {
  external_agree: '参考答案与可逐题定位的本地存档外部资料一致（非官方答案）',
  disputed_resolved: '外部资料存在分歧，复核后保留参考答案（文本推理，非官方定论）',
  disputed_unresolved: '外部资料存在分歧，尚未裁定，暂按参考答案判分',
  source_only: '参考答案取自懒笔记，尚未找到可定位的外部资料核对',
  manual: '答案已由你人工校正',
}
/** Counts per status in display order (unknown statuses last), zero counts dropped. */
export function answerCheckEntries(counts: Record<string, number> | null | undefined): [string, number][] {
  const order: readonly string[] = ANSWER_CHECK_ORDER
  const rank = (s: string) => { const i = order.indexOf(s); return i < 0 ? order.length : i }
  return Object.entries(counts || {}).filter(([, n]) => Number(n) > 0).sort(([a], [b]) => rank(a) - rank(b) || a.localeCompare(b))
}
export const answerCheckLabel = (status: string) => ANSWER_CHECK_LABEL[status as AnswerCheckStatus] || status
