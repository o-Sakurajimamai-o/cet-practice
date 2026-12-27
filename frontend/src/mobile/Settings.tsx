import {useEffect, useState} from 'react'
import {Link} from 'react-router-dom'
import ThemeToggle from '../components/ThemeToggle'
import {getSettings} from '../api'
import {native} from './platform'

export default function MobileSettings() {
  const [info,setInfo] = useState<any>(null)
  const [message,setMessage] = useState('')
  useEffect(()=>{getSettings().then(setInfo).catch(e=>setMessage(e.message))},[])
  async function backup() {
    try {
      const records = await native('load')
      const content = JSON.stringify({format:'cet-mobile', version:1, records})
      await native('export',{name:'cet-mobile-'+new Date().toISOString().slice(0,10)+'.json',content})
      setMessage('已完成导出操作，请妥善保存个人记录。')
    } catch(e:any) {setMessage(e.message)}
  }
  return <div className="settings-page">
    <header className="page-heading"><h1>应用设置</h1><p>英语研习室 · 移动端 Beta {info?.app_version}</p></header>
    <div className="settings-grid">
      <section className="card settings-card"><h2>本机题库</h2>
        {info && <p>共 {info.papers} 套 · {info.count.toLocaleString()} 道题</p>}
        <p>四级、六级和考研真题可离线练习。听力需要先联网下载。</p>
        <Link className="button primary" to="/downloads">听力下载</Link>
        <Link className="button" to="/report">题库报告</Link>
      </section>
      <section className="card settings-card"><h2>外观</h2><ThemeToggle/></section>
      <section className="card settings-card"><h2>学习记录</h2>
        <p>答题进度、错题、笔记和收藏保存在这台设备上。卸载应用或清除数据会移除记录和已下载的听力。</p>
        <p className="muted small">可导出移动版 JSON 记录留档，不包含题库和音频。本测试版暂不支持导入或跨设备同步。</p>
        <button onClick={backup}>导出学习记录</button>
        {message && <p role="status">{message}</p>}
      </section>
    </div>
  </div>
}
