window.addEventListener('load', async () => {
  localStorage.setItem('cet.autoCheck', 'off')
  const wait = async selector => {
    for (let i = 0; i < 100; i++) {
      if (document.querySelector(selector)) return true
      await new Promise(resolve => setTimeout(resolve, 80))
    }
    return false
  }
  const health = await (await fetch('/api/health')).json()
  const dict = await (await fetch('/api/dict?q=evidence')).json()
  location.hash = '#/settings'
  const hasSettingsPage = await wait('.settings-grid')
  location.hash = '#/downloads'
  const downloads = await wait('.downloads-page')
  window.ipc.postMessage(JSON.stringify({op:'smoke',data:{
    isDesktop: Boolean(window.cetDesktop?.rust), healthOk: health.ok, version: health.version,
    hasSettingsPage, dictHitFound: dict.found, downloads
  }}))
})
