import { useEffect, useState } from 'react'
import { useLocation, useNavigate } from 'react-router-dom'
import Icon from './Icon'
import { getDesktopApi, type DesktopNavState } from '../desktop'

/** Windows/Desktop 顶部应用标题栏：仅在 Electron 客户端模式下渲染，与原生窗口按钮无缝衔接。 */
export default function DesktopTitlebar({ title, practicing }: { title: string; practicing: boolean }) {
  const api = getDesktopApi()
  const navigate = useNavigate()
  const { pathname } = useLocation()
  const [navState, setNavState] = useState<DesktopNavState>({ canGoBack: false, canGoForward: false })

  useEffect(() => {
    if (!api) return
    document.documentElement.classList.add('is-desktop')
    let active = true
    api.getNavState().then(s => { if (active && s) setNavState(s) }).catch(() => {})
    const off = api.onNavState(s => { if (active && s) setNavState(s) })
    return () => {
      active = false
      off()
      document.documentElement.classList.remove('is-desktop')
    }
  }, [api])

  if (!api) return null

  const onSettings = pathname === '/settings'
  return (
    <header className={`desktop-titlebar${practicing ? ' is-practicing' : ''}`} role="banner">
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
      </div>
    </header>
  )
}
