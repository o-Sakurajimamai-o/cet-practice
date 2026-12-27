(() => {
  if (location.origin !== '__ORIGIN__') return
  const send = (op, data) => window.ipc.postMessage(JSON.stringify({op, data}))
  const callbacks = new Set()
  const winStateListeners = new Set()
  const pending = new Map()
  let nonce = 0
  const request = (op, value) => new Promise(resolve => {
    const id = ++nonce
    pending.set(id, resolve)
    send(op, {id, value})
  })
  window.__cetReply = (id, result) => {
    pending.get(id)?.(result)
    pending.delete(id)
  }
  window.__cetWinState = state => {
    winStateListeners.forEach(cb => {
      try { cb(state) } catch {}
    })
  }
  window.__cetFlush = async () => {
    await Promise.allSettled([...callbacks].map(cb => Promise.resolve().then(cb)))
    send('flushed')
  }
  try {
    const saved = localStorage.getItem('cet6-theme')
    const initialTheme = saved === 'light' || saved === 'dark'
      ? saved
      : (matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light')
    send('theme', initialTheme)
  } catch {}
  const signalReady = () => requestAnimationFrame(() => send('ready'))
  if (document.readyState === 'loading') {
    addEventListener('DOMContentLoaded', signalReady, {once: true})
  } else {
    signalReady()
  }
  window.close = () => send('close')
  window.cetDesktop = Object.freeze({
    isDesktop: true, rust: true, platform: 'win32',
    setTheme: theme => send('theme', theme),
    windowAction: action => {
      if (action === 'minimize') send('minimize')
      else if (action === 'maximize') send('toggle_maximize')
      else if (action === 'close') send('close')
    },
    getWindowState: () => request('window_state'),
    onWindowState: cb => {
      winStateListeners.add(cb)
      return () => winStateListeners.delete(cb)
    },
    pickDirectory: title => request('pick', title),
    openPath: dir => request('open', dir),
    openExternal: url => request('external', url),
    navAction: action => {
      if (action === 'back') history.back()
      if (action === 'forward') history.forward()
      if (action === 'reload') location.reload()
    },
    getNavState: async () => ({canGoBack: !!window.navigation?.canGoBack, canGoForward: !!window.navigation?.canGoForward}),
    onNavState: cb => {
      const update = () => window.cetDesktop.getNavState().then(cb)
      addEventListener('hashchange', update)
      addEventListener('popstate', update)
      window.navigation?.addEventListener?.('currententrychange', update)
      return () => {
        removeEventListener('hashchange', update)
        removeEventListener('popstate', update)
        window.navigation?.removeEventListener?.('currententrychange', update)
      }
    },
    onBeforeClose: cb => { callbacks.add(cb); return () => callbacks.delete(cb) },
    notifyCloseReady: () => send('flushed'),
    getDesktopInfo: async () => ({
      electronVersion: '', platform: 'win32', backendManaged: true,
      chromeVersion: navigator.userAgent.match(/Edg\/([0-9.]+)/)?.[1] || '', port: Number(location.port)
    })
  })
})()
