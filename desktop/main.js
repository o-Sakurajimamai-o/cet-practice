'use strict';

const {
  app,
  BrowserWindow,
  Menu,
  dialog,
  ipcMain,
  nativeTheme,
  screen,
  shell,
} = require('electron');
const { spawn } = require('child_process');
const fs = require('fs');
const http = require('http');
const path = require('path');

const APP_TITLE = '英语研习室';

function resolveProjectRoot() {
  // Packaged portable layout: <root>/desktop/resources/app/main.js next to <root>/CET-Practice.exe
  const packagedRoot = path.resolve(__dirname, '..', '..', '..');
  if (fs.existsSync(path.join(packagedRoot, 'CET-Practice.exe'))) {
    return packagedRoot;
  }
  return path.resolve(__dirname, '..');
}

const PROJECT_ROOT = resolveProjectRoot();
const IS_PACKAGED_LAYOUT = fs.existsSync(path.join(PROJECT_ROOT, 'CET-Practice.exe'));
const USER_ROOT = process.env.CET_PRACTICE_USER_DIR
  ? path.resolve(process.env.CET_PRACTICE_USER_DIR)
  : PROJECT_ROOT;
const DATA_DIR = path.join(USER_ROOT, 'data');
const SERVER_JSON = path.join(DATA_DIR, 'server.json');
const ICON_PATH = path.join(__dirname, 'assets', process.platform === 'win32' ? 'icon.ico' : 'icon.png');
const STATE_FILE = () => path.join(app.getPath('userData'), 'desktop-state.json');
const IS_SMOKE_TEST = process.argv.includes('--smoke-test');

const THEME_OVERLAY = {
  light: { color: '#f5f4ef', symbolColor: '#191c25', height: 36 },
  dark: { color: '#0d0f14', symbolColor: '#e9ebf1', height: 36 },
};

if (process.platform === 'win32') {
  app.setAppUserModelId('com.cetpractice.desktop');
}

// Prevent duplicate desktop instances; focus existing window instead.
if (!app.requestSingleInstanceLock()) {
  app.quit();
  process.exit(0);
}

let mainWindow = null;
let backendProcess = null;
let backendManaged = false;
let activeRecord = null;
let appOrigin = null;
let closeConfirmed = false;
let quitting = false;
let desktopState = {
  width: 1360,
  height: 860,
  isMaximized: false,
  theme: 'light',
  lastDownloadDir: '',
};

function loadDesktopState() {
  try {
    const raw = JSON.parse(fs.readFileSync(STATE_FILE(), 'utf8'));
    if (raw && typeof raw === 'object') {
      desktopState = { ...desktopState, ...raw };
    }
  } catch (_) {
    // Use defaults on first launch.
  }
}

function saveDesktopState() {
  try {
    fs.mkdirSync(path.dirname(STATE_FILE()), { recursive: true });
    fs.writeFileSync(STATE_FILE(), JSON.stringify(desktopState, null, 2), 'utf8');
  } catch (_) {
    // Ignore persistence errors on restricted filesystems.
  }
}

function boundsOnVisibleDisplay(bounds) {
  if (typeof bounds.x !== 'number' || typeof bounds.y !== 'number') return false;
  const cx = bounds.x + Math.floor((bounds.width || 1000) / 2);
  const cy = bounds.y + Math.floor((bounds.height || 700) / 2);
  return screen.getAllDisplays().some((d) => {
    const a = d.workArea;
    return cx >= a.x && cx <= a.x + a.width && cy >= a.y && cy <= a.y + a.height;
  });
}

function readServerRecord() {
  try {
    const raw = JSON.parse(fs.readFileSync(SERVER_JSON, 'utf8'));
    if (raw && typeof raw.port === 'number' && typeof raw.instance_id === 'string') {
      return raw;
    }
  } catch (_) {
    return null;
  }
  return null;
}

function localHttpRequest(record, reqPath = '/api/health', method = 'GET', timeoutMs = 2000) {
  return new Promise((resolve, reject) => {
    const req = http.request(
      {
        hostname: '127.0.0.1',
        port: record.port,
        path: reqPath,
        method,
        headers: { 'X-CET6-Instance': record.token || '' },
        timeout: timeoutMs,
      },
      (res) => {
        let body = '';
        res.setEncoding('utf8');
        res.on('data', (chunk) => { body += chunk; });
        res.on('end', () => {
          if (res.statusCode >= 200 && res.statusCode < 300) {
            try {
              resolve(JSON.parse(body));
            } catch (err) {
              reject(err);
            }
          } else {
            reject(new Error(`HTTP ${res.statusCode}: ${body.slice(0, 200)}`));
          }
        });
      }
    );
    req.on('timeout', () => req.destroy(new Error('Request timed out')));
    req.on('error', reject);
    req.end();
  });
}

async function checkHealthyRecord(record, requireSettings = false) {
  if (!record) return null;
  try {
    const health = await localHttpRequest(record, '/api/health', 'GET', 1500);
    if (!health || !health.ok || health.instance_id !== record.instance_id) {
      return null;
    }
    if (requireSettings) {
      try {
        await localHttpRequest(record, '/api/settings', 'GET', 1500);
        await localHttpRequest(record, '/api/dict?q=a', 'GET', 1500);
      } catch (_) {
        return { ...record, _stale: true };
      }
    }
    return record;
  } catch (_) {
    return null;
  }
}

function resolveBackendCommand() {
  const exeCandidate = path.join(PROJECT_ROOT, 'CET-Practice.exe');
  const venvPy = process.platform === 'win32'
    ? path.join(PROJECT_ROOT, 'backend', 'venv', 'Scripts', 'python.exe')
    : path.join(PROJECT_ROOT, 'backend', 'venv', 'bin', 'python');
  const launcherPy = path.join(PROJECT_ROOT, 'packaging', 'launcher.py');

  // In a packaged portable release, always prefer the bundled standalone CET-Practice.exe.
  if (IS_PACKAGED_LAYOUT && process.platform === 'win32' && fs.existsSync(exeCandidate)) {
    return { cmd: exeCandidate, args: ['--no-browser', '--port', IS_SMOKE_TEST ? '0' : '8765'] };
  }
  if (fs.existsSync(venvPy) && fs.existsSync(launcherPy)) {
    return { cmd: venvPy, args: [launcherPy, '--no-browser', '--port', IS_SMOKE_TEST ? '0' : '8765'] };
  }
  if (process.platform === 'win32' && fs.existsSync(exeCandidate)) {
    return { cmd: exeCandidate, args: ['--no-browser', '--port', IS_SMOKE_TEST ? '0' : '8765'] };
  }
  throw new Error(
    `未找到后端运行环境。\n请确认存在：\n- ${exeCandidate}\n或源码环境：\n- ${venvPy}\n- ${launcherPy}`
  );
}

async function ensureBackend() {
  // 1. Reuse an already-running healthy local instance if one exists and supports desktop endpoints.
  const existing = await checkHealthyRecord(readServerRecord(), true);
  if (existing && !existing._stale) {
    backendManaged = false;
    activeRecord = existing;
    return existing;
  }
  if (existing && existing._stale) {
    // An older backend process (missing /api/settings) is running; stop it gracefully so we start fresh.
    try {
      await localHttpRequest(existing, '/api/local/shutdown', 'POST', 2000);
    } catch (_) {
      // Ignore shutdown error and wait briefly.
    }
    const waitUntil = Date.now() + 5000;
    while (Date.now() < waitUntil) {
      if (!(await checkHealthyRecord(existing, false))) break;
      await new Promise((r) => setTimeout(r, 150));
    }
  }

  // 2. Spawn local FastAPI + Uvicorn launcher silently with no console window.
  const { cmd, args } = resolveBackendCommand();
  const logs = [];
  const pushLog = (chunk) => {
    const text = chunk.toString('utf8').trim();
    if (!text) return;
    logs.push(text);
    if (logs.length > 30) logs.shift();
  };

  let exitedEarly = null;
  backendProcess = spawn(cmd, args, {
    cwd: PROJECT_ROOT,
    windowsHide: true,
    stdio: ['ignore', 'pipe', 'pipe'],
    env: {
      ...process.env,
      PYTHONUTF8: '1',
      PYTHONUNBUFFERED: '1',
      ...(IS_SMOKE_TEST ? { CET_AUTO_MERGE: '0' } : {}),
    },
  });
  backendManaged = true;
  backendProcess.stdout.on('data', pushLog);
  backendProcess.stderr.on('data', pushLog);
  backendProcess.on('exit', (code, signal) => {
    exitedEarly = { code, signal };
  });

  const deadline = Date.now() + 25000;
  while (Date.now() < deadline) {
    const record = await checkHealthyRecord(readServerRecord());
    if (record) {
      activeRecord = record;
      // If launcher attached to another instance and exited 0, don't shut it down on close.
      if (exitedEarly && exitedEarly.code === 0) {
        backendManaged = false;
      }
      return record;
    }
    if (exitedEarly) {
      // One final check in case launcher exited after attaching.
      const attached = await checkHealthyRecord(readServerRecord());
      if (attached) {
        backendManaged = false;
        activeRecord = attached;
        return attached;
      }
      throw new Error(
        `后端进程意外退出 (code=${exitedEarly.code}, signal=${exitedEarly.signal})\n${logs.join('\n')}`
      );
    }
    await new Promise((r) => setTimeout(r, 150));
  }

  throw new Error(`等待本地后端启动超时 (25s)。\n${logs.join('\n')}`);
}

async function stopManagedBackend() {
  if (!backendManaged || !backendProcess) return;
  const proc = backendProcess;
  const record = activeRecord;
  backendManaged = false;
  backendProcess = null;

  if (proc.exitCode !== null || proc.killed) return;

  const waitExit = new Promise((resolve) => {
    const timer = setTimeout(() => resolve(false), 5000);
    proc.once('exit', () => {
      clearTimeout(timer);
      resolve(true);
    });
  });

  if (record) {
    try {
      await localHttpRequest(record, '/api/local/shutdown', 'POST', 2000);
    } catch (_) {
      // Fall through to wait / terminate.
    }
  }

  const exitedCleanly = await waitExit;
  if (!exitedCleanly && proc.exitCode === null) {
    try {
      proc.kill();
    } catch (_) {
      // Process already gone.
    }
  }
}

function applyThemeToWindow(theme) {
  const valid = theme === 'dark' ? 'dark' : 'light';
  desktopState.theme = valid;
  nativeTheme.themeSource = valid;
  if (!mainWindow || mainWindow.isDestroyed()) return;
  const cfg = THEME_OVERLAY[valid];
  mainWindow.setBackgroundColor(cfg.color);
  if (process.platform === 'win32' && typeof mainWindow.setTitleBarOverlay === 'function') {
    mainWindow.setTitleBarOverlay(cfg);
  }
  saveDesktopState();
}

function sendNavState() {
  if (!mainWindow || mainWindow.isDestroyed()) return;
  const wc = mainWindow.webContents;
  wc.send('cet:nav-state', {
    canGoBack: wc.navigationHistory ? wc.navigationHistory.canGoBack() : wc.canGoBack(),
    canGoForward: wc.navigationHistory ? wc.navigationHistory.canGoForward() : wc.canGoForward(),
  });
}

function openAuxWindow(targetUrl, title = '英语研习室 · 预览') {
  const aux = new BrowserWindow({
    width: 1120,
    height: 820,
    minWidth: 720,
    minHeight: 520,
    title,
    icon: ICON_PATH,
    autoHideMenuBar: true,
    backgroundColor: THEME_OVERLAY[desktopState.theme || 'light'].color,
    webPreferences: {
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true,
    },
  });
  aux.setMenuBarVisibility(false);
  aux.webContents.setWindowOpenHandler(({ url }) => {
    if (/^https?:\/\//i.test(url)) shell.openExternal(url);
    return { action: 'deny' };
  });
  aux.loadURL(targetUrl);
}

function wireContextMenu(win) {
  win.webContents.on('context-menu', (_event, params) => {
    const items = [];
    if (params.isEditable) {
      items.push(
        { label: '撤销', role: 'undo', enabled: params.editFlags.canUndo },
        { label: '重做', role: 'redo', enabled: params.editFlags.canRedo },
        { type: 'separator' },
        { label: '剪切', role: 'cut', enabled: params.editFlags.canCut },
        { label: '复制', role: 'copy', enabled: params.editFlags.canCopy },
        { label: '粘贴', role: 'paste', enabled: params.editFlags.canPaste },
        { label: '全选', role: 'selectAll', enabled: params.editFlags.canSelectAll },
      );
    } else if (params.selectionText && params.selectionText.trim()) {
      items.push(
        { label: '复制', role: 'copy' },
        { label: '全选', role: 'selectAll' },
      );
    }
    if (items.length === 0) return;
    Menu.buildFromTemplate(items).popup({ window: win });
  });
}

function createMainWindow() {
  const theme = desktopState.theme === 'dark' ? 'dark' : 'light';
  nativeTheme.themeSource = theme;

  const opts = {
    width: Math.max(980, desktopState.width || 1360),
    height: Math.max(640, desktopState.height || 860),
    minWidth: 980,
    minHeight: 640,
    title: APP_TITLE,
    icon: ICON_PATH,
    show: false,
    backgroundColor: THEME_OVERLAY[theme].color,
    webPreferences: {
      preload: path.join(__dirname, 'preload.js'),
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true,
      spellcheck: false,
    },
  };

  if (process.platform === 'win32') {
    opts.titleBarStyle = 'hidden';
    opts.titleBarOverlay = THEME_OVERLAY[theme];
  }

  if (boundsOnVisibleDisplay(desktopState)) {
    opts.x = desktopState.x;
    opts.y = desktopState.y;
  }

  mainWindow = new BrowserWindow(opts);
  if (process.platform === 'win32') {
    Menu.setApplicationMenu(null);
  }

  mainWindow.once('ready-to-show', () => {
    if (!IS_SMOKE_TEST) {
      if (desktopState.isMaximized) mainWindow.maximize();
      mainWindow.show();
    }
  });

  // Track window size & position cleanly.
  const captureBounds = () => {
    if (!mainWindow || mainWindow.isDestroyed()) return;
    const isMax = mainWindow.isMaximized();
    desktopState.isMaximized = isMax;
    if (!isMax && !mainWindow.isMinimized()) {
      const b = mainWindow.getBounds();
      desktopState.x = b.x;
      desktopState.y = b.y;
      desktopState.width = b.width;
      desktopState.height = b.height;
    }
    saveDesktopState();
  };
  mainWindow.on('resize', captureBounds);
  mainWindow.on('move', captureBounds);
  mainWindow.on('maximize', captureBounds);
  mainWindow.on('unmaximize', captureBounds);

  // Navigation state updates for custom titlebar buttons.
  mainWindow.webContents.on('did-navigate', sendNavState);
  mainWindow.webContents.on('did-navigate-in-page', sendNavState);

  // Keyboard shortcuts without showing a Win32 menu bar.
  mainWindow.webContents.on('before-input-event', (event, input) => {
    if (input.type !== 'keyDown') return;
    const ctrl = input.control || input.meta;
    if (input.alt && input.key === 'ArrowLeft') {
      event.preventDefault();
      if (mainWindow.webContents.navigationHistory.canGoBack()) mainWindow.webContents.navigationHistory.goBack();
    } else if (input.alt && input.key === 'ArrowRight') {
      event.preventDefault();
      if (mainWindow.webContents.navigationHistory.canGoForward()) mainWindow.webContents.navigationHistory.goForward();
    } else if (input.key === 'F5' || (ctrl && !input.shift && input.key.toLowerCase() === 'r')) {
      event.preventDefault();
      mainWindow.webContents.reload();
    } else if (input.key === 'F12' || (ctrl && input.shift && input.key.toLowerCase() === 'i')) {
      event.preventDefault();
      mainWindow.webContents.toggleDevTools();
    } else if (input.key === 'F11') {
      event.preventDefault();
      mainWindow.setFullScreen(!mainWindow.isFullScreen());
    } else if (ctrl && (input.key === '=' || input.key === '+')) {
      event.preventDefault();
      const z = mainWindow.webContents.getZoomLevel();
      mainWindow.webContents.setZoomLevel(Math.min(3, z + 0.5));
    } else if (ctrl && input.key === '-') {
      event.preventDefault();
      const z = mainWindow.webContents.getZoomLevel();
      mainWindow.webContents.setZoomLevel(Math.max(-3, z - 0.5));
    } else if (ctrl && input.key === '0') {
      event.preventDefault();
      mainWindow.webContents.setZoomLevel(0);
    }
  });

  // Handle target="_blank": local PDFs & images open in a clean preview window; external links open in system browser.
  mainWindow.webContents.setWindowOpenHandler(({ url }) => {
    if (appOrigin && url.startsWith(appOrigin)) {
      const title = url.includes('/api/pdf') ? '英语研习室 · 原卷 PDF' : '英语研习室 · 预览';
      openAuxWindow(url, title);
      return { action: 'deny' };
    }
    if (/^https?:\/\//i.test(url)) {
      shell.openExternal(url);
    }
    return { action: 'deny' };
  });

  // Prevent accidental full-window navigation to external sites.
  mainWindow.webContents.on('will-navigate', (event, url) => {
    if (appOrigin && url.startsWith(appOrigin)) return;
    if (url.startsWith('file://')) return;
    event.preventDefault();
    if (/^https?:\/\//i.test(url)) {
      shell.openExternal(url);
    }
  });

  // Native Save As dialog for JSON backup, vocab TXT/CSV, and local answer exports.
  mainWindow.webContents.session.on('will-download', (_event, item) => {
    const baseDir = desktopState.lastDownloadDir && fs.existsSync(desktopState.lastDownloadDir)
      ? desktopState.lastDownloadDir
      : app.getPath('downloads');
    const suggested = path.join(baseDir, item.getFilename());
    item.setSaveDialogOptions({
      title: '保存导出文件',
      defaultPath: suggested,
    });
    item.once('done', (_e, state) => {
      if (state === 'completed') {
        const savedPath = item.getSavePath();
        if (savedPath) {
          desktopState.lastDownloadDir = path.dirname(savedPath);
          saveDesktopState();
        }
      }
    });
  });

  wireContextMenu(mainWindow);

  // Graceful flush before closing so mid-practice answers and post-submit drafts are never lost.
  mainWindow.on('close', (event) => {
    captureBounds();
    if (closeConfirmed || !appOrigin || !mainWindow.webContents.getURL().startsWith(appOrigin)) {
      return;
    }
    event.preventDefault();
    let finished = false;
    const finishClose = () => {
      if (finished) return;
      finished = true;
      closeConfirmed = true;
      if (mainWindow && !mainWindow.isDestroyed()) {
        mainWindow.close();
      }
    };
    const timer = setTimeout(finishClose, 1600);
    ipcMain.once('cet:close-ready', () => {
      clearTimeout(timer);
      finishClose();
    });
    try {
      mainWindow.webContents.send('cet:before-close');
    } catch (_) {
      clearTimeout(timer);
      finishClose();
    }
  });

  mainWindow.on('closed', () => {
    mainWindow = null;
  });

  mainWindow.loadFile(path.join(__dirname, 'splash.html'), {
    query: { theme },
  });
}

// IPC Handlers
ipcMain.on('cet:set-theme', (_event, theme) => {
  applyThemeToWindow(theme);
});

ipcMain.on('cet:nav-action', (_event, action) => {
  if (!mainWindow || mainWindow.isDestroyed()) return;
  const wc = mainWindow.webContents;
  if (action === 'back' && wc.navigationHistory.canGoBack()) wc.navigationHistory.goBack();
  else if (action === 'forward' && wc.navigationHistory.canGoForward()) wc.navigationHistory.goForward();
  else if (action === 'reload') wc.reload();
  else if (action === 'devtools') wc.toggleDevTools();
});

ipcMain.handle('cet:get-nav-state', () => {
  if (!mainWindow || mainWindow.isDestroyed()) return { canGoBack: false, canGoForward: false };
  const wc = mainWindow.webContents;
  return {
    canGoBack: wc.navigationHistory.canGoBack(),
    canGoForward: wc.navigationHistory.canGoForward(),
  };
});

ipcMain.handle('cet:pick-directory', async (_event, opts = {}) => {
  if (!mainWindow || mainWindow.isDestroyed()) return null;
  const res = await dialog.showOpenDialog(mainWindow, {
    title: opts.title || '选择文件夹',
    defaultPath: opts.defaultPath && fs.existsSync(opts.defaultPath) ? opts.defaultPath : undefined,
    properties: ['openDirectory'],
  });
  if (res.canceled || !res.filePaths || !res.filePaths.length) return null;
  return res.filePaths[0];
});

ipcMain.handle('cet:open-path', async (_event, dirPath) => {
  if (typeof dirPath !== 'string' || !dirPath.trim()) return { ok: false, error: '路径为空' };
  const resolved = path.resolve(dirPath);
  try {
    if (!fs.existsSync(resolved) || !fs.statSync(resolved).isDirectory()) {
      return { ok: false, error: '目录不存在' };
    }
    const err = await shell.openPath(resolved);
    return err ? { ok: false, error: err } : { ok: true };
  } catch (e) {
    return { ok: false, error: String(e) };
  }
});

ipcMain.handle('cet:open-external', async (_event, url) => {
  if (typeof url === 'string' && /^https?:\/\//i.test(url)) {
    await shell.openExternal(url);
    return true;
  }
  return false;
});

ipcMain.handle('cet:get-info', () => ({
  electronVersion: process.versions.electron,
  chromeVersion: process.versions.chrome,
  platform: process.platform,
  backendManaged,
  port: activeRecord ? activeRecord.port : null,
}));

app.on('second-instance', () => {
  if (!mainWindow) return;
  if (mainWindow.isMinimized()) mainWindow.restore();
  mainWindow.focus();
});

app.whenReady().then(async () => {
  loadDesktopState();
  createMainWindow();

  try {
    const record = await ensureBackend();
    appOrigin = `http://127.0.0.1:${record.port}`;
    if (mainWindow && !mainWindow.isDestroyed()) {
      await mainWindow.loadURL(`${appOrigin}/`);
      if (mainWindow.webContents.navigationHistory && typeof mainWindow.webContents.navigationHistory.clear === 'function') {
        mainWindow.webContents.navigationHistory.clear();
      }
      sendNavState();
      if (process.argv.includes('--dev')) {
        mainWindow.webContents.openDevTools({ mode: 'detach' });
      }
      if (IS_SMOKE_TEST) {
        const result = await mainWindow.webContents.executeJavaScript(`
          (async () => {
            await new Promise(r => setTimeout(r, 600));
            const health = await fetch('/api/health').then(r => r.json());
            const settings = await fetch('/api/settings').then(r => r.json());
            const papers = await fetch('/api/papers?exam=cet6').then(r => r.json());
            const audioRes = await fetch('/api/audio/2023-06-1', { headers: { Range: 'bytes=0-1023' } });
            const dictHit = await fetch('/api/dict?q=substantial').then(r => r.json());
            const dictMiss = await fetch('/api/dict?q=xyznotincorpusword').then(r => r.json());
            const desktopInfo = await window.cetDesktop.getDesktopInfo();
            location.hash = '#/settings';
            await new Promise(r => setTimeout(r, 400));
            const hasSettingsPage = Boolean(document.querySelector('.settings-page'));
            const hasSettingsError = Boolean(document.querySelector('.settings-page .notice.error'));
            const sess = await fetch('/api/sessions?paper_key=2023-06-1', { method: 'POST' }).then(r => r.json());
            location.hash = '#/practice/' + sess.session_id;
            await new Promise(r => setTimeout(r, 700));
            const hasDictPanel = Boolean(document.querySelector('.dict-panel'));
            const hasSplitResizer = Boolean(document.querySelector('.split-resizer'));
            const readTab = Array.from(document.querySelectorAll('.section-tabs button')).find(b => b.textContent && b.textContent.includes('仔细阅读'));
            if (readTab) readTab.click();
            await new Promise(r => setTimeout(r, 350));
            const tokens = Array.from(document.querySelectorAll('.w-tok'));
            const wordTokenCount = tokens.length;
            const sampleTok = tokens.find(el => /^[A-Za-z]{6,}$/.test((el.textContent || '').trim()));
            let dblClickDictWord = null;
            let dblClickMarkedCount = 0;
            if (sampleTok) {
              sampleTok.dispatchEvent(new MouseEvent('dblclick', { bubbles: true, cancelable: true, detail: 2 }));
              await new Promise(r => setTimeout(r, 600));
              const wEl = document.querySelector('.dict-panel .dict-word');
              dblClickDictWord = wEl ? wEl.textContent : null;
              dblClickMarkedCount = document.querySelectorAll('.dict-panel .dict-word-pill').length;
            }
            return {
              isDesktop: Boolean(window.cetDesktop && window.cetDesktop.isDesktop),
              hasTitlebar: Boolean(document.querySelector('.desktop-titlebar')),
              hasSidebar: Boolean(document.querySelector('.sidebar')),
              htmlIsDesktop: document.documentElement.classList.contains('is-desktop'),
              titlebarHeight: getComputedStyle(document.documentElement).getPropertyValue('--titlebar-h').trim(),
              healthOk: Boolean(health && health.ok),
              version: health && health.version,
              settingsDbPath: settings && settings.db_path,
              audioEdition: settings && settings.audio_edition,
              audioAvailableCount: settings && settings.audio_available_count,
              audioTotalCount: settings && settings.audio_total_count,
              audioRangeStatus: audioRes.status,
              dictHitFound: Boolean(dictHit && dictHit.found && dictHit.meanings && dictHit.meanings.length > 0),
              dictMissFound: Boolean(dictMiss && dictMiss.found),
              cet6PapersCount: Array.isArray(papers && papers.papers) ? papers.papers.length : -1,
              hasSettingsPage,
              hasSettingsError,
              hasDictPanel,
              hasSplitResizer,
              wordTokenCount,
              dblClickDictWord,
              dblClickMarkedCount,
              desktopPort: desktopInfo && desktopInfo.port,
              backendManaged: desktopInfo && desktopInfo.backendManaged,
            };
          })()
        `);
        const serialized = JSON.stringify(result);
        process.stdout.write('SMOKE_RESULT=' + serialized + '\n');
        if (process.env.CET_SMOKE_OUT) {
          fs.writeFileSync(process.env.CET_SMOKE_OUT, serialized, 'utf8');
        }
        mainWindow.close();
      }
    }
  } catch (err) {
    const detail = err instanceof Error ? err.message : String(err);
    if (mainWindow && !mainWindow.isDestroyed()) {
      mainWindow.webContents.executeJavaScript(
        `window.__setSplashError && window.__setSplashError(${JSON.stringify(detail)})`
      ).catch(() => {});
    } else {
      dialog.showErrorBox(`${APP_TITLE} 启动失败`, detail);
    }
  }
});

app.on('window-all-closed', () => {
  if (process.platform !== 'darwin') {
    app.quit();
  }
});

app.on('before-quit', (event) => {
  if (quitting) return;
  quitting = true;
  if (backendManaged && backendProcess) {
    event.preventDefault();
    stopManagedBackend().finally(() => app.exit(0));
  }
});
