import { useState } from 'react'
import { Link } from 'react-router-dom'
import { mobile } from '../mobile/platform'
import { readExam } from '../exam'
import Icon from '../components/Icon'
import { DownloadButton, mib, remaining, running, useListening, type Track } from '../listening'
import './downloads.css'

const exams = { cet4: '四级', cet6: '六级' }
const missing = (t: Track) => !t.ready && !running(t)
const bytes = (tracks: Track[]) => tracks.reduce((n, t) => n + remaining(t), 0)
const label = (t: Track) => '第 ' + t.papers.map(p => p.number).join('、') + ' 套' + (t.papers.length > 1 ? ' · 共用' : '')

export default function Downloads() {
  const audio = useListening()
  const { tracks, busy, change, error } = audio
  const [exam, setExam] = useState<Track['exam']>(() => readExam() === 'cet4' ? 'cet4' : 'cet6')
  const [selected, setSelected] = useState<string[]>([])
  const [removing, setRemoving] = useState('')
  const [year, setYear] = useState(0)
  const group = tracks.filter(t => t.exam === exam)
  const years = [...new Set(group.map(t => t.year))]
  const filtered = group.filter(t => !year || t.year === year)
  const wanted = group.filter(t => selected.includes(t.id) && missing(t))
  const pending = tracks.filter(running)
  const failed = tracks.filter(t => t.job?.state === 'error')
  const stored = tracks.reduce((sum, t) => sum + (t.managed ? t.size : 0) + t.partial, 0)
  const current = pending.find(t => t.job?.state === 'downloading')
  function toggle(rows: Track[]) {
    const ids = rows.filter(missing).map(t => t.id)
    setSelected(prev => ids.every(k => prev.includes(k)) ? prev.filter(k => !ids.includes(k)) : [...new Set([...prev, ...ids])])
  }
  async function queue(rows: Track[]) {
    if (await change(rows)) setSelected(prev => prev.filter(id => !rows.some(t => t.id === id)))
  }
  return <div className="downloads-page">
    <header className="page-heading">
      <span className="eyebrow"><Icon name="headphones" size={15}/>听力资源</span>
      <h1>听力下载</h1>
      <p>共用听力只下载一次。下载使用设备网络，可能消耗代理流量。出错时暂停队列，稍后可重新选择未完成的听力。{!mobile && <Link to="/settings">使用已有资源目录</Link>}</p>
    </header>
    {error && <div className="notice error" role="alert">{error}<button onClick={audio.refresh}>刷新</button></div>}
    {audio.loading ? <div role="status">正在读取本地资源…</div> : <>
      <div className="dl-exams">
        {(['cet4','cet6'] as const).map(e => {
          const all = tracks.filter(t => t.exam === e)
          const ready = all.filter(t => t.ready)
          const need = all.filter(missing)
          return <section key={e} className={'card dl-overview' + (exam === e ? ' chosen' : '')}>
            <button className="dl-exam" aria-pressed={exam === e} onClick={() => {
              if (e !== exam) { setYear(0); setExam(e); setRemoving('') }
            }}>
              <span>英语{exams[e]}<small>{ready.length} / {all.length} 份可用</small></span>
              <Icon name={exam === e ? 'check' : 'chevron'} size={18}/>
            </button>
            <div className="progress-track"><span style={{width: (100 * ready.length / (all.length || 1)) + '%'}}/></div>
            <button className="sm dl-batch" disabled={busy || !need.length} onClick={() => queue(need)}>
              {need.length ? <><Icon name="download" size={15}/><span>下载全部{exams[e]}</span><span>{mib(bytes(need))}</span></>
                : ready.length === all.length ? '全部可用' : '已加入下载队列'}
            </button>
          </section>
        })}
      </div>
      <p className="dl-storage">下载占用 {mib(stored)} · 已有资源不重复下载
        <button className="ghost sm" onClick={audio.refresh}>重新检测</button></p>
      {!!pending.length && <section className="card dl-queue">
        <div className="dl-row"><span role="status">{current ? exams[current.exam] + ' ' + current.year + ' 年 ' + current.month + ' 月 ' + label(current) + ' · ' + Math.floor(100 * current.job!.received / current.size) + '%' : '正在处理'} · 队列 {pending.length} 份</span>
          <button className="sm" disabled={busy} onClick={() => change(pending,'cancel')}>全部暂停</button></div>
        {current && <progress max={current.size} value={current.job!.received}/>}
      </section>}
      {!!failed.length && <div className="notice error" role="alert">
        {failed.length} 份未完成 · {failed[0].job?.error}
        <button disabled={busy} onClick={() => queue(failed)}>全部重试</button>
        <button disabled={busy} onClick={() => change(failed,'cancel')}>清除提示</button>
      </div>}
      <section className="dl-picker">
        <h2>{exams[exam]}听力</h2>
        <select aria-label="按年份筛选" value={year} onChange={e => setYear(Number(e.target.value))}>
          <option value={0}>全部年份</option>
          {years.map(y => <option value={y} key={y}>{y} 年</option>)}
        </select>
        <button className="primary sm" disabled={busy || !wanted.length} onClick={() => queue(wanted)}>
          {wanted.length ? '下载所选 ' + wanted.length + ' 份 · ' + mib(bytes(wanted)) : '下载所选'}
        </button>
      </section>
      {years.filter(y => !year || y === year).map(y => {
        const rows = filtered.filter(t => t.year === y)
        const need = rows.filter(missing)
        return <section className="card dl-year" key={y}>
          <div className="dl-row"><h3>{y} 年</h3>
            {!!need.length && <button className="sm ghost" onClick={() => toggle(need)}>{need.every(t => selected.includes(t.id)) ? '取消本年' : '全选本年'}</button>}
          </div>
          {rows.map(t => <div className="dl-row dl-track" key={t.id}>
            <label>
              {t.ready ? <Icon name="check" size={18}/> : <input type="checkbox" checked={selected.includes(t.id) && missing(t)}
                disabled={!missing(t)} onChange={() => toggle([t])}/>}
              <span>{t.month} 月 · {label(t)}
              <small>{mib(t.size)}{t.ready ? t.managed ? ' · 已下载' : ' · 已有资源' : t.partial && !running(t) ? ' · 已暂停' : ''}</small></span>
            </label>
            {!t.ready && <DownloadButton track={t} audio={audio} compact/>}
            {t.job?.state === 'error' && <button className="sm ghost" disabled={busy} onClick={() => change([t],'cancel')}>取消</button>}
            {(t.managed || t.partial > 0) && !t.job && <button className="sm ghost" onClick={() => setRemoving(t.id)}>移除</button>}
            {removing === t.id && <div className="dl-confirm">
              <span>移除{exams[exam]} {t.year} 年 {t.month} 月{label(t)}的本机下载？保留做题记录和原有资源。</span>
              <button className="sm" onClick={() => setRemoving('')}>取消</button>
              <button className="sm" disabled={busy} onClick={async () => { if (await change([t],'remove')) setRemoving('') }}>确认移除</button>
            </div>}
          </div>)}
        </section>
      })}
    </>}
  </div>
}
