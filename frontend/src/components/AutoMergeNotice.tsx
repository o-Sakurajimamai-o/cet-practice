import { useEffect, useState } from 'react'
import { NavLink } from 'react-router-dom'
import { dismissAutoMergeNotice, getAutoMergeStatus, type AutoMergeNoticeData } from '../api'
import Icon from './Icon'
import './UpdateNotice.css'

const LABELS: [string, string][] = [
  ['sessions', '条练习'],
  ['wrong_book', '道错题'],
  ['favorites', '条收藏'],
  ['notes', '条笔记'],
  ['text_marks', '处标记'],
  ['manual_fixes', '条校正'],
  ['coach_words', '个复习词'],
  ['byo_packs', '套自建题包'],
]

function formatMergedSummary(totals: Record<string, number>): string {
  const parts = LABELS
    .filter(([key]) => Number(totals?.[key]) > 0)
    .map(([key, unit]) => `${totals[key]} ${unit}`)
  return parts.length ? `已自动合并 ${parts.join('、')}。` : '已从旧版本自动迁移相关学习设置。'
}

export default function AutoMergeNotice({ practicing }: { practicing: boolean }) {
  const [notice, setNotice] = useState<AutoMergeNoticeData | null>(null)
  const [busy, setBusy] = useState(false)

  useEffect(() => {
    let active = true
    getAutoMergeStatus()
      .then(res => { if (active && res?.notice) setNotice(res.notice) })
      .catch(() => { /* Ignore startup poll failure. */ })
    return () => { active = false }
  }, [])

  async function dismiss() {
    if (busy) return
    setBusy(true)
    try {
      await dismissAutoMergeNotice()
    } catch { /* Still hide locally. */ }
    setNotice(null)
    setBusy(false)
  }

  if (practicing || !notice) return null

  const sourcePaths = notice.sources?.map(s => s.path).filter(Boolean) || []
  const settingsNote = notice.settings_migrated?.length ? '已沿用原资源目录设置。' : ''
  const skippedNote = notice.skipped_total > 0 ? `另有 ${notice.skipped_total} 条旧题库残留记录已自动跳过。` : ''

  return <aside className="update-notice auto-merge-notice" aria-label="旧版记录自动合并提示">
    <div className="update-head">
      <Icon name="check" size={18}/>
      <strong>已自动合并旧版学习记录</strong>
      <button className="ghost sm" aria-label="关闭合并提示" disabled={busy} onClick={dismiss}><Icon name="close" size={16}/></button>
    </div>
    <p role="status">
      {formatMergedSummary(notice.totals)}
      {settingsNote ? ` ${settingsNote}` : ''}
      {skippedNote ? ` ${skippedNote}` : ''}
    </p>
    {sourcePaths.length > 0 && (
      <div className="auto-merge-sources" title={sourcePaths.join('\n')}>
        来源：{sourcePaths.length === 1 ? sourcePaths[0] : `${sourcePaths[0]} 等 ${sourcePaths.length} 个旧目录`}
      </div>
    )}
    <div className="update-actions">
      <NavLink to="/review?tab=history" onClick={dismiss}>查看练习历史</NavLink>
      <button className="primary sm" disabled={busy} onClick={dismiss}>知道了</button>
    </div>
  </aside>
}
