import React from 'react'
import ReactDOM from 'react-dom/client'
import { HashRouter } from 'react-router-dom'
import App from './App'
import './styles.css'
import './mobile.css'
import { mobile } from './mobile/platform'
if (mobile) {
  window.addEventListener('cet-back', () => {
    const back = document.querySelector<HTMLButtonElement>('.modal-backdrop [aria-label^="关闭"], .dict-popover [aria-label^="关闭"], .sheet-toggle[aria-expanded="true"], .back-btn')
    if (back) back.click()
    else if (location.hash && location.hash !== '#/') location.replace('#/')
  })
  window.addEventListener('cet-pause', () => {
    document.querySelectorAll('audio').forEach(el=>el.pause())
    window.dispatchEvent(new Event('pagehide'))
  })
}

ReactDOM.createRoot(document.getElementById('root')!).render(
  <React.StrictMode>
    <HashRouter>
      <App />
    </HashRouter>
  </React.StrictMode>,
)
