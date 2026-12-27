import { useEffect, useRef, useState } from 'react'
import {
  api,
  backupImport,
  backupImportDb,
  discoverOldInstalls,
  mergeDiscoveredInstall,
  type DiscoveredInstall,
} from '../api'
import { discardRestoredNoteDrafts, persistAllNoteDrafts, waitForNoteSaves } from '../noteDrafts'
import Icon from '../components/Icon'
import { examOf } from '../exam'

const BACKUP_TABLES = ['sessions', 'wrong_book', 'favorites', 'notes', 'text_marks', 'manual_fixes']
const DB_EXT_RE = /\.(db|sqlite|sqlite3)$/i

/** Records in a backup that belong to the 考研 board: sessions and marks name their paper, the other rows a question uid. */
function kaoyanRecords(data: any): number {
  return BACKUP_TABLES.reduce((n, table) => n + (Array.isArray(data?.[table]) ? data[table].filter((row: any) => row && typeof row === 'object' && examOf(row) === 'kaoyan').length : 0), 0)
}

function summarizeCounts(counts: Record<string, number> | undefined): string {
  if (!counts) return ''
  const labels: [string, string][] = [
    ['sessions', '条练习'],
    ['wrong_book', '道错题'],
    ['favorites', '条收藏'],
    ['notes', '条笔记'],
    ['text_marks', '处标记'],
    ['manual_fixes', '条校正'],
    ['coach_words', '个复习词'],
    ['byo_packs', '套自建题包'],
  ]
  return labels.filter(([k]) => Number(counts[k]) > 0).map(([k, u]) => `${counts[k]} ${u}`).join(' · ')
}

export default function Backup() {
  const fileRef = useRef<HTMLInputElement | null>(null)
  const importBtnRef = useRef<HTMLButtonElement | null>(null)
  const confirmRef = useRef<HTMLDivElement | null>(null)
  const feedbackRef = useRef<HTMLDivElement | null>(null)
  const [mode, setMode] = useState<'merge' | 'replace'>('merge')
  const [result, setResult] = useState<any | null>(null)
  const [err, setErr] = useState(''), [busy, setBusy] = useState(false)
  const [confirming, setConfirming] = useState(false)
  const [fileName, setFileName] = useState('')
  const busyRef = useRef(false)
  const scanSeqRef = useRef(0)
  const [exporting, setExporting] = useState(false)
  const [scanning, setScanning] = useState(false)
  const [scanned, setScanned] = useState(false)
  const [installs, setInstalls] = useState<DiscoveredInstall[]>([])
  const [mergingPath, setMergingPath] = useState('')

  const anyBusy = busy || exporting || scanning || Boolean(mergingPath)

  useEffect(() => {
    if (confirming && confirmRef.current) {
      confirmRef.current.scrollIntoView({ behavior: 'smooth', block: 'nearest' })
      confirmRef.current.focus()
    }
  }, [confirming])

  useEffect(() => {
    if ((err || result?.imported) && feedbackRef.current) {
      feedbackRef.current.scrollIntoView({ behavior: 'smooth', block: 'nearest' })
    }
  }, [err, result])

  async function doExport() {
    if (busyRef.current) return
    busyRef.current = true
    setExporting(true)
    setErr('')
    try {
      await persistAllNoteDrafts()
      const data = await api('/api/backup/export')
      const url = URL.createObjectURL(new Blob([JSON.stringify(data, null, 2)], { type: 'application/json' }))
      const link = document.createElement('a')
      link.href = url
      link.download = `cet6-backup-${new Date().toISOString().replace(/[:.]/g, '-')}.json`
      link.click()
      setTimeout(() => URL.revokeObjectURL(url), 1000)
    } catch (e: any) { setErr('备份导出失败：' + String(e.message || e)) }
    finally { busyRef.current = false; setExporting(false) }
  }

  async function doImport(confirmed = false) {
    if (busyRef.current) return
    const f = fileRef.current?.files?.[0]
    if (!f) { setErr('请先选择备份 JSON 或旧版数据库（cet6.db）文件'); return }
    if (mode === 'replace' && !confirmed) { setConfirming(true); return }
    busyRef.current = true
    setErr(''); setResult(null); setBusy(true); setConfirming(false)
    let kaoyan = 0
    const isSqlite = DB_EXT_RE.test(f.name)
    try {
      await waitForNoteSaves()
      let restored: any
      if (isSqlite) {
        restored = await backupImportDb(f, mode === 'merge')
      } else {
        const data = JSON.parse(await f.text())
        if (!data || typeof data !== 'object' || Array.isArray(data) || data.format !== 'cet6-backup') throw new Error('请选择英语研习室（含原四六级研习室）导出的 JSON 备份文件，或旧版的 data/cet6.db 数据库文件。')
        kaoyan = kaoyanRecords(data)
        restored = await backupImport(data, mode === 'merge')
      }
      if (mode === 'replace') discardRestoredNoteDrafts()
      setResult(restored)
    } catch (e: any) {
      const msg = e instanceof SyntaxError ? '文件不是有效的 JSON，请选择导出的备份文件或旧版 cet6.db。' : String(e.message || e)
      // The server rejects the whole file when a paper or question is missing; with 考研 rows the usual cause is a bank without 考研 papers.
      setErr(kaoyan && /试卷尚未导入|题库中不存在/.test(msg) ? `${msg}。这份备份含 ${kaoyan} 条考研记录，请先导入考研题库再恢复。` : msg)
    }
    finally { busyRef.current = false; setBusy(false) }
  }

  async function doScan() {
    if (busyRef.current) return
    busyRef.current = true
    const seq = ++scanSeqRef.current
    setScanning(true)
    setErr('')
    try {
      const res = await discoverOldInstalls()
      if (seq === scanSeqRef.current) {
        setInstalls(res.installs || [])
        setScanned(true)
      }
    } catch (e: any) {
      if (seq === scanSeqRef.current) setErr('扫描旧版本失败：' + String(e.message || e))
    } finally {
      busyRef.current = false
      setScanning(false)
    }
  }

  async function doMergeDiscovered(item: DiscoveredInstall) {
    if (busyRef.current) return
    busyRef.current = true
    setMergingPath(item.db_path)
    setErr(''); setResult(null); setBusy(true); setConfirming(false)
    try {
      await waitForNoteSaves()
      const restored = await mergeDiscoveredInstall(item.db_path, true)
      setResult(restored)
      setInstalls(prev => prev.map(x => x.db_path === item.db_path ? { ...x, already_merged: true } : x))
    } catch (e: any) {
      setErr('合并旧版记录失败：' + String(e.message || e))
    } finally {
      busyRef.current = false
      setBusy(false)
      setMergingPath('')
    }
  }

  const skippedTotal = result?.skipped
    ? Object.values(result.skipped as Record<string, number>).reduce((a, b) => a + (Number(b) || 0), 0)
    : 0

  return <div className="backup-page">
    <header className="page-heading"><span className="eyebrow"><Icon name="backup" size={14}/>Keep your progress</span><h1>备份与恢复</h1><p>让每一份练习都有留存。新版首次启动会自动合并旧目录的做题记录，你也可以随时手动导出或导入 JSON 备份与旧版数据库。</p></header>
    <div className="backup-grid">
      <section className="card backup-card">
        <div className="feature-icon indigo"><Icon name="download" size={24}/></div>
        <h2>导出学习记录</h2>
        <p>将此设备上四级、六级与考研的个人学习数据保存为 JSON 文件，建议另存一份到其他磁盘。</p>
        <div className="backup-list">{['作答与草稿', '练习进度', '交卷结果', '错题与收藏', '学习笔记', '文章标记', '人工校正'].map(t => <span key={t}><Icon name="check" size={13}/>{t}</span>)}</div>
        <button className="primary big" disabled={anyBusy} onClick={doExport}><Icon name="download" size={17}/>{exporting ? '正在导出…' : '下载备份文件'}</button>
        <div className="backup-hint">导出文件只含个人记录（包括考研练习），不含题库本体：四六级题库由源 PDF 导入，考研题库由懒笔记存档导入。</div>
      </section>
      <section className="card backup-card">
        <div className="feature-icon violet"><Icon name="upload" size={24}/></div>
        <h2>恢复学习记录</h2>
        <p>选择导出的 JSON 备份文件，或直接选择旧版本的 <code>data/cet6.db</code> 数据库文件。合并模式会保留现有练习并自动去重。</p>
        <label className={`upload-field${fileName ? ' has-file' : ''}`}><Icon name={fileName ? 'file' : 'upload'} size={22}/><span>{fileName || '点击选择备份 JSON 或旧版 cet6.db'}<small>{fileName ? '点击可重新选择' : '支持导出的 JSON 备份文件，或旧版本目录下的 data/cet6.db'}</small></span><input className="visually-hidden" aria-label="选择备份文件" type="file" accept=".json,.db,.sqlite,.sqlite3,application/json" ref={fileRef} disabled={anyBusy} onChange={() => { setFileName(fileRef.current?.files?.[0]?.name || ''); setResult(null); setErr(''); setConfirming(false) }}/></label>
        <div className="mode-picker" role="radiogroup" aria-label="恢复模式">
          {([['merge', '合并记录', '推荐 · 保留现有练习'], ['replace', '替换学习记录', '保留题目校正']] as const).map(([v, t, d]) => (
            <label key={v} className={`mode-option${mode === v ? ' active' : ''}`}>
              <input type="radio" name="restore-mode" value={v} checked={mode === v} disabled={anyBusy} onChange={() => { setMode(v); setConfirming(false); setResult(null); setErr('') }}/>
              <span><b>{t}</b><small>{d}</small></span>
            </label>
          ))}
        </div>
        <button ref={importBtnRef} className="primary big" disabled={anyBusy} onClick={() => doImport()}><Icon name="upload" size={17}/>{busy ? '正在恢复…' : '导入备份'}</button>
        <p className="backup-hint">合并时，同一练习会自动保留较新的进度与交卷结果，笔记按更新时间保留较新内容；来源不同但编号相同的练习会另建记录，重复导入不会重复创建。直接导入旧版 <code>cet6.db</code> 时会先备份当前库，旧版个人记录仍会保留。</p>
        <p className="backup-hint">导入 JSON 备份时，备份涉及的试卷必须已在本机题库中；导入旧版 <code>cet6.db</code> 时若含旧题库残留记录，会自动跳过而不中断其余记录合并。</p>
      </section>
    </div>

    {confirming && <div ref={confirmRef} tabIndex={-1} className="notice error confirm-notice" role="alert"><div><b>确认用「{fileName}」替换学习记录？</b><div>当前的作答、错题、收藏、笔记、单词复习和文章标记将被所选文件（JSON 备份或旧版数据库）中的记录替换。未覆盖的题目校正会保留，建议先下载一份当前备份。</div></div><div className="notice-actions"><button className="danger" disabled={anyBusy} onClick={() => doImport(true)}>确认替换</button><button disabled={anyBusy} onClick={() => { setConfirming(false); importBtnRef.current?.focus() }}>取消</button></div></div>}
    <div ref={feedbackRef}>
      {err && <div className="notice error" role="alert"><span><Icon name="alert" size={16}/>{err}</span></div>}
      {result?.imported && <div className="card restore-result" role="status">
        <h3><Icon name="check" size={20}/>记录已恢复</h3>
        <div className="result-stats">
          {Object.entries({
            sessions: '新增/更新会话',
            wrong_book: '错题',
            favorites: '收藏',
            notes: '笔记',
            text_marks: '文章标记',
            manual_fixes: '人工校正',
            coach_words: '单词复习',
            ...(Number(result.imported.byo_packs) > 0 ? { byo_packs: '自建题包' } : {}),
          }).map(([k, v]) => <div className="rs" key={k}><b>{result.imported[k] ?? 0}</b><span>{v}</span></div>)}
        </div>
        {result.retained_manual_fixes > 0 && <p className="muted small">另保留了本地 {result.retained_manual_fixes} 条题目校正。</p>}
        {result.settings_migrated?.length > 0 && <p className="muted small">已同时沿用原资源目录设置。</p>}
        {skippedTotal > 0 && <p className="muted small">另有 {skippedTotal} 条旧题库残留或无效记录已安全跳过。</p>}
        <p className="muted small">可以在「复习空间 → 练习历史」核对恢复结果。</p>
      </div>}
    </div>

    <section className="card discover-card">
      <div className="discover-head">
        <div>
          <h2>扫描本机旧版本目录</h2>
          <p className="muted small">打包版更新后首次启动会自动发现并合并旧版记录。如果你之后又挪动了旧文件夹，或希望手动合并其他历史目录，可在此一键扫描并合并。</p>
        </div>
        <button type="button" disabled={anyBusy} onClick={doScan}>
          <Icon name="review" size={16}/>{scanning ? '正在扫描…' : scanned ? '重新扫描' : '扫描本机旧版本'}
        </button>
      </div>
      {scanned && installs.length === 0 && (
        <p className="muted small discover-empty">未在常用历史位置或相邻目录中发现含做题记录的其他版本。如果旧版在其他磁盘，可以直接在上方上传其 <code>data/cet6.db</code> 文件进行合并。</p>
      )}
      {installs.length > 0 && (
        <div className="discover-list">
          {installs.map(item => (
            <div key={item.db_path} className="discover-item">
              <div className="discover-meta">
                <div className="discover-path" title={item.db_path}>
                  <b>{item.home}</b>
                  {item.app_version && <span className="tag">v{item.app_version}</span>}
                  {item.already_merged && <span className="tag ok">已合并</span>}
                </div>
                <div className="muted small">{summarizeCounts(item.counts)}</div>
              </div>
              <button
                type="button"
                className={item.already_merged ? 'ghost sm' : 'primary sm'}
                disabled={anyBusy}
                onClick={() => doMergeDiscovered(item)}
              >
                {mergingPath === item.db_path ? '合并中…' : item.already_merged ? '再次检查合并' : '合并记录'}
              </button>
            </div>
          ))}
        </div>
      )}
    </section>
  </div>
}
