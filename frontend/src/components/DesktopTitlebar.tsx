import { useEffect, useLayoutEffect, useState } from 'react'
import { useLocation, useNavigate } from 'react-router-dom'
import Icon from './Icon'
import { getDesktopApi, type DesktopNavState } from '../desktop'

/** Windows/Desktop 顶部一体化应用标题栏：Electron 使用 titleBarOverlay，Rust 客户端内嵌原生风格窗口控制按钮。 */
export default function DesktopTitlebar({ title, practicing }: { title: string; practicing: boolean }) {
  const api = getDesktopApi()
  const navigate = useNavigate()
  const { pathname } = useLocation()
  const [navState, setNavState] = useState<DesktopNavState>({ canGoBack: false, canGoForward: false })
  const [maximized, setMaximized] = useState(false)

  useLayoutEffect(() => {
    if (!api) return
    document.documentElement.classList.add('is-desktop')
    return () => {
      document.documentElement.classList.remove('is-desktop')
    }
  }, [api])

  useEffect(() => {
    if (!api) return
    let active = true
    api.getNavState().then(s => { if (active && s) setNavState(s) }).catch(() => {})
    const offNav = api.onNavState(s => { if (active && s) setNavState(s) })
    api.getWindowState?.().then(s => { if (active && s) setMaximized(Boolean(s.maximized)) }).catch(() => {})
    const offWin = api.onWindowState?.(s => { if (active && s) setMaximized(Boolean(s.maximized)) })
    return () => {
      active = false
      offNav()
      offWin?.()
    }
  }, [api])

  if (!api) return null

  const isRust = Boolean(api.rust)
  const onSettings = pathname === '/settings'
  return (
    <header className={`desktop-titlebar${practicing ? ' is-practicing' : ''}${isRust ? ' is-rust' : ''}`} role="banner">
      <div className="desktop-titlebar-left">
        <button
          type="button"
          className="desktop-brand-btn"
          onClick={() => navigate('/')}
          title="返回试卷库"
        >
          <span className="desktop-brand-badge" aria-hidden="true">研</span>
          <span className="desktop-brand-name">英语研习室</span>
        </button>
        <span className="desktop-tb-divider" aria-hidden="true"/>
        <div className="desktop-nav-arrows" role="group" aria-label="历史导航">
          <button
            type="button"
            className="desktop-tb-btn"
            disabled={!navState.canGoBack}
            onClick={() => api.navAction('back')}
            title="后退 (Alt+←)"
            aria-label="后退"
          >
            <Icon name="back" size={14}/>
          </button>
          <button
            type="button"
            className="desktop-tb-btn"
            disabled={!navState.canGoForward}
            onClick={() => api.navAction('forward')}
            title="前进 (Alt+→)"
            aria-label="前进"
          >
            <Icon name="arrow" size={14}/>
          </button>
        </div>
        <span className="desktop-title-sep" aria-hidden="true">/</span>
        <span className="desktop-page-title">{title}</span>
      </div>
      <div className="desktop-titlebar-right">
        <button
          type="button"
          className={`desktop-tb-btn desktop-tb-pill${onSettings ? ' active' : ''}`}
          onClick={() => navigate(onSettings ? '/' : '/settings')}
          title="应用设置与资源目录"
        >
          <Icon name="settings" size={14}/>
          <span>设置</span>
        </button>
        {isRust && (
          <>
            <span className="desktop-tb-divider" aria-hidden="true"/>
            <div className="desktop-win-controls" role="group" aria-label="窗口控制">
              <button
                type="button"
                className="desktop-win-btn"
                onClick={() => api.windowAction?.('minimize')}
                title="最小化"
                aria-label="最小化"
              >
                <svg width="10" height="10" viewBox="0 0 10 10" fill="none" aria-hidden="true">
                  <path d="M1 5h8" stroke="currentColor" strokeWidth="1.1"/>
                </svg>
              </button>
              <button
                type="button"
                className="desktop-win-btn"
                onClick={() => api.windowAction?.('maximize')}
                title={maximized ? '向下还原' : '最大化'}
                aria-label={maximized ? '向下还原' : '最大化'}
              >
                {maximized ? (
                  <svg width="10" height="10" viewBox="0 0 10 10" fill="none" aria-hidden="true">
                    <path d="M3 3V1.5h5.5V7H7" stroke="currentColor" strokeWidth="1.05"/>
                    <rect x="1.5" y="3" width="5.5" height="5.5" rx="0.5" stroke="currentColor" strokeWidth="1.05"/>
                  </svg>
                ) : (
                  <svg width="10" height="10" viewBox="0 0 10 10" fill="none" aria-hidden="true">
                    <rect x="1.5" y="1.5" width="7" height="7" rx="0.6" stroke="currentColor" strokeWidth="1.05"/>
                  </svg>
                )}
              </button>
              <button
                type="button"
                className="desktop-win-btn desktop-win-close"
                onClick={() => api.windowAction?.('close')}
                title="关闭"
                aria-label="关闭"
              >
                <svg width="10" height="10" viewBox="0 0 10 10" fill="none" aria-hidden="true">
                  <path d="M1.5 1.5l7 7M8.5 1.5l-7 7" stroke="currentColor" strokeWidth="1.15" strokeLinecap="round"/>
                </svg>
              </button>
            </div>
          </>
        )}
      </div>
    </header>
  )
}
