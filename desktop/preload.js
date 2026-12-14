'use strict';

const { contextBridge, ipcRenderer } = require('electron');

contextBridge.exposeInMainWorld('cetDesktop', {
  isDesktop: true,
  platform: process.platform,
  setTheme(theme) {
    if (theme === 'light' || theme === 'dark') {
      ipcRenderer.send('cet:set-theme', theme);
    }
  },
  pickDirectory(title, defaultPath) {
    return ipcRenderer.invoke('cet:pick-directory', {
      title: typeof title === 'string' ? title : '选择文件夹',
      defaultPath: typeof defaultPath === 'string' ? defaultPath : '',
    });
  },
  openPath(dirPath) {
    return ipcRenderer.invoke('cet:open-path', typeof dirPath === 'string' ? dirPath : '');
  },
  openExternal(url) {
    return ipcRenderer.invoke('cet:open-external', typeof url === 'string' ? url : '');
  },
  navAction(action) {
    ipcRenderer.send('cet:nav-action', action);
  },
  getNavState() {
    return ipcRenderer.invoke('cet:get-nav-state');
  },
  onNavState(callback) {
    if (typeof callback !== 'function') return () => {};
    const handler = (_event, state) => callback(state);
    ipcRenderer.on('cet:nav-state', handler);
    return () => ipcRenderer.removeListener('cet:nav-state', handler);
  },
  onBeforeClose(callback) {
    const handler = async () => {
      try {
        if (typeof callback === 'function') {
          await Promise.race([
            Promise.resolve(callback()),
            new Promise((resolve) => setTimeout(resolve, 1200)),
          ]);
        }
      } catch (_) {
        // Never block window shutdown on a renderer flush error.
      } finally {
        ipcRenderer.send('cet:close-ready');
      }
    };
    ipcRenderer.on('cet:before-close', handler);
    return () => ipcRenderer.removeListener('cet:before-close', handler);
  },
  notifyCloseReady() {
    ipcRenderer.send('cet:close-ready');
  },
  getDesktopInfo() {
    return ipcRenderer.invoke('cet:get-info');
  },
});
