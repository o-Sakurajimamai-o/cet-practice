import { mobile } from './mobile/platform'
import { coachEnabled } from './features'
import { Suspense, lazy, useEffect } from 'react'
import { Routes, Route, NavLink, Navigate, useLocation } from 'react-router-dom'
import Papers from './pages/Papers'
import DesktopTitlebar from './components/DesktopTitlebar'
import FloatingDict from './components/FloatingDict'
import AutoMergeNotice from './components/AutoMergeNotice'
import UpdateNotice from './components/UpdateNotice'
import Icon, { type IconName } from './components/Icon'
import ThemeToggle from './components/ThemeToggle'
import { DictProvider, useDict } from './dictContext'
import { getDesktopApi, isDesktopApp, runDesktopFlushHandlers } from './desktop'
import { saveExam } from './exam'

const Downloads = lazy(() => import('./pages/Downloads'))
const Coach = lazy(() => import('./pages/Coach'))
const Practice = lazy(() => import('./pages/Practice'))
const Review = lazy(() => import('./pages/Review'))
const Report = lazy(() => import('./pages/Report'))
const Backup = lazy(() => import('./pages/Backup'))
const Settings = mobile ? lazy(() => import('./mobile/Settings')) : lazy(() => import('./pages/Settings'))

const BRAND = '英语研习室'
const NAV: { to: string; label: string; short: string; icon: IconName }[] = [
  { to: '/', label: '试卷库', short: '试卷', icon: 'grid' },
  { to: '/review', label: '复习空间', short: '复习', icon: 'review' },
  { to: '/downloads', label: '听力下载', short: '下载', icon: 'download' },
  { to: '/coach', label: '学习教练', short: '教练', icon: 'sparkle' },
  { to: '/report', label: '题库报告', short: '报告', icon: 'chart' },
  { to: '/backup', label: '备份与恢复', short: '备份', icon: 'backup' },
  { to: '/settings', label: '应用设置', short: '设置', icon: 'settings' },
]

// The 2026 英一 preview page is retired: old bookmarks open the 考研 board instead of a 404.
function PreviewRedirect() {
  saveExam('kaoyan')
  return <Navigate to="/" replace/>
}

function MobileDictionary() {
  const { open, setOpen } = useDict()
  return <button type="button" className="icon-btn" aria-label="离线查词" aria-expanded={open} onClick={() => setOpen(!open)}>
    <Icon name="book" size={18}/>
  </button>
}

export default function App() {
  const { pathname } = useLocation()
  const practicing = pathname.startsWith('/practice/')
  const desktop = isDesktopApp()
  const title = practicing ? '专注练习' : pathname === '/review' ? '复习空间' : pathname === '/downloads' ? '听力下载' : coachEnabled && pathname === '/coach' ? '学习教练' : pathname === '/report' ? '题库报告' : pathname === '/backup' ? '备份与恢复' : pathname === '/settings' ? '应用设置' : '试卷库'
  useEffect(() => { document.title = `${title} · ${BRAND}`; window.scrollTo(0, 0) }, [pathname, title])
  useEffect(() => {
    const api = getDesktopApi()
    if (!api) return
    return api.onBeforeClose(() => runDesktopFlushHandlers())
  }, [])
  return <DictProvider><div className={`app${practicing ? ' is-practicing' : ''}${desktop ? ' is-desktop' : ''}`}>
    <DesktopTitlebar title={title} practicing={practicing}/>
    <a className="skip-link" href="#main-content" onClick={e => {
      e.preventDefault()
      const main = document.getElementById('main-content')
      main?.focus({ preventScroll: true })
      main?.scrollIntoView({ block: 'start' })
    }}>跳到主要内容</a>
    <aside className="sidebar">
      <NavLink to="/" className="brand" aria-label={`${BRAND}首页`}>
        <span className="brand-mark" aria-hidden="true">研</span>
        <span className="brand-text">{BRAND}<small>四级 · 六级 · 考研</small></span>
      </NavLink>
      <nav className="main-nav" aria-label="主导航">
        {NAV.filter(n => (coachEnabled || n.to !== '/coach') && (!mobile || n.to !== '/backup')).map(n => <NavLink key={n.to} to={n.to} end={n.to === '/'}>
          <Icon name={n.icon} size={19}/><span className="nav-label-full">{n.label}</span><span className="nav-label-short">{n.short}</span>
        </NavLink>)}
      </nav>
      <div className="sidebar-bottom">
        <div className="sidebar-quote"><Icon name="sparkle" size={16}/><div><span>日积跬步，终至千里。</span><small>A little progress, every day.</small></div></div>
        <ThemeToggle/>
        <div className="local-status"><span className="status-dot"/>{desktop ? '桌面端 · 练习记录存于本机' : '本地运行 · 练习记录存于本机'}</div>
      </div>
      <div className="mobile-theme"><MobileDictionary/><ThemeToggle compact/></div>
    </aside>
    <div className="workspace">
      <main id="main-content" tabIndex={-1}><Suspense fallback={<div className="loading" role="status"><span className="spinner"/>正在加载页面…</div>}><Routes><Route path="/preview/*" element={<PreviewRedirect/>}/><Route path="/" element={<Papers/>}/><Route path="/practice/:sid" element={<Practice key={pathname}/>}/><Route path="/downloads" element={<Downloads/>}/><Route path="/coach" element={coachEnabled ? <Coach/> : <Navigate to="/" replace/>}/><Route path="/review" element={<Review/>}/><Route path="/report" element={<Report/>}/><Route path="/backup" element={mobile ? <Navigate to="/settings" replace/> : <Backup/>}/><Route path="/settings" element={<Settings/>}/><Route path="*" element={<div className="empty-state"><Icon name="book" size={36}/><h3>这个页面暂时找不到</h3><NavLink to="/" className="button primary">返回试卷库</NavLink></div>}/></Routes></Suspense></main>
      {!practicing && <footer className="workspace-footer"><span>{BRAND} · 本地离线练习</span>{!mobile && <a href="https://linux.do/" target="_blank" rel="noreferrer">Linux Do 社区 ↗</a>}</footer>}
    </div>
    <FloatingDict/>
    <div className="notice-stack">
      {!mobile && <AutoMergeNotice practicing={practicing}/>}
      {!mobile && <UpdateNotice practicing={practicing}/>}
    </div>
  </div></DictProvider>
}
