import { useEffect, useState } from 'react'
import { api } from '../api'
import { isDesktopApp } from '../desktop'
import Icon from './Icon'
import './UpdateNotice.css'

type Update = {
  phase: 'current' | 'available' | 'downloading' | 'verifying' | 'ready' | 'installing' | 'error'
  tag: string
  nonce?: string
  size: number
  received?: number
}
const RELEASES = 'https://github.com/o-Sakurajimamai-o/cet-practice/releases'
const AUTO = 'cet.autoCheck'
const LATER = 'cet.updateLater.'
const interval = 6 * 60 * 60 * 1000
const read = (key: string) => { try { return localStorage.getItem(key) } catch { return null } }
const write = (key: string, value: string) => { try { localStorage.setItem(key, value) } catch { /* private mode */ } }
const post = (path: string) => api<Update>('/api/updates/' + path, { method: 'POST', headers: { 'X-CET-Update': '1' } })

export function UpdateSettings() {
  const [auto, setAuto] = useState(() => read(AUTO) !== 'off')
  return <div className="settings-actions-bar update-settings">
    <label><input type="checkbox" checked={auto} onChange={e => {
      setAuto(e.target.checked)
      write(AUTO, e.target.checked ? 'on' : 'off')
    }}/> 自动检查 GitHub 正式版</label>
    <button type="button" className="sm" onClick={() => window.dispatchEvent(new Event('cet:check-update'))}>
      <Icon name="review" size={15}/>检查更新
    </button>
  </div>
}

export default function UpdateNotice({ practicing }: { practicing: boolean }) {
  const [update, setUpdate] = useState<Update | null>(null)
  const [message, setMessage] = useState('')
  const [busy, setBusy] = useState(false)

  useEffect(() => {
    let active = true, sequence = 0
    async function check(manual = false) {
      if (!manual && read(AUTO) === 'off') return
      const id = ++sequence
      if (manual) setMessage('正在检查更新…')
      try {
        const result = await post('check?manual=' + manual)
        if (!active || id !== sequence) return
        if (!manual && result.phase === 'available' && Number(read(LATER + result.tag)) > Date.now()) return
        setUpdate(result.phase === 'current' ? null : result)
        setMessage(manual && result.phase === 'current' ? '当前已是最新版本' : '')
      } catch {
        if (active && id === sequence && manual) setMessage('暂时无法检查更新，请稍后重试。')
      }
    }
    const manual = () => { void check(true) }
    const initial = window.setTimeout(() => check(), 1600)
    const timer = window.setInterval(() => check(), interval)
    window.addEventListener('cet:check-update', manual)
    return () => {
      active = false
      window.clearTimeout(initial)
      window.clearInterval(timer)
      window.removeEventListener('cet:check-update', manual)
    }
  }, [])

  const phase = update?.phase
  const pending = phase === 'downloading' || phase === 'verifying'
  useEffect(() => {
    if (!pending) return
    let active = true
    const timer = window.setInterval(async () => {
      try {
        const result = await post('status')
        if (active) setUpdate(result)
      } catch {
        if (active) setMessage('未能读取下载进度，请在应用设置里重新检查。')
      }
    }, 900)
    return () => { active = false; window.clearInterval(timer) }
  }, [pending])

  async function proceed() {
    if (!update?.nonce || busy) return
    const install = phase === 'ready'
    setBusy(true)
    setMessage('')
    try {
      const next = await post((install ? 'install' : 'download') + '?nonce=' + update.nonce + '&desktop=' + isDesktopApp())
      setUpdate({ ...update, ...next })
      if (install && isDesktopApp()) window.close()
    } catch {
      setMessage('更新未能启动，请重试或前往发布页下载。')
    } finally { setBusy(false) }
  }

  if (practicing || (!message && !update)) return null
  const pct = update?.size ? Math.floor(100 * (update.received || 0) / update.size) : 0
  const installing = phase === 'installing'
  const ready = phase === 'ready'
  const detail = message || (installing ? '正在重启。新版打开后可关闭此页面。'
    : ready ? '校验通过。请先保存并关闭其他练习页面。'
    : phase === 'error' ? '下载或校验未通过，原版本已保留。请检查网络和可用空间。'
    : phase === 'verifying' ? '正在校验并解压更新包…'
    : pending ? '正在下载更新包 · ' + pct + '%'
    : update?.nonce ? '下载约 ' + Math.ceil(update.size / 1024 ** 2) + ' MB，安装前会请你确认重启。'
    : '请前往 GitHub 查看新版和下载方式。')

  function dismiss() {
    if (update?.tag && !pending) write(LATER + update.tag, String(Date.now() + 24 * 60 * 60 * 1000))
    setMessage('')
    setUpdate(null)
  }

  return <aside className="update-notice" aria-label="版本更新">
    <div className="update-head">
      <Icon name="download" size={18}/>
      <strong>{update ? '发现新版本 ' + update.tag : '版本检查'}</strong>
      {!installing && <button className="ghost sm" aria-label="关闭更新提示" onClick={dismiss}><Icon name="close" size={16}/></button>}
    </div>
    <p role="status">{detail}</p>
    {pending && <progress max={100} value={pct}/>}
    {update && !installing && <div className="update-actions">
      <a href={RELEASES + '/tag/' + update.tag} rel="noopener noreferrer" target="_blank">发布说明 ↗</a>
      {!pending && <button className="ghost sm" onClick={dismiss}>稍后提醒</button>}
      {update.nonce && !pending && <button className="primary sm" disabled={busy} onClick={proceed}>
        {ready ? '重启并安装' : phase === 'error' ? '重试' : '自动更新'}
      </button>}
    </div>}
  </aside>
}
