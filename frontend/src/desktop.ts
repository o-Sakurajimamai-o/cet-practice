/** Electron 桌面端桥接层（在普通浏览器中自动降级为空实现）。 */
import type { Theme } from './theme'

export interface DesktopNavState {
  canGoBack: boolean
  canGoForward: boolean
}

export interface DesktopWindowState {
  maximized: boolean
}

export interface DesktopInfo {
  electronVersion: string
  chromeVersion: string
  platform: string
  backendManaged: boolean
  port: number | null
}

export interface CetDesktopAPI {
  rust?: boolean
  isDesktop: boolean
  platform: string
  setTheme(theme: Theme): void
  windowAction?(action: 'minimize' | 'maximize' | 'close'): void
  getWindowState?(): Promise<DesktopWindowState>
  onWindowState?(cb: (state: DesktopWindowState) => void): () => void
  pickDirectory(title?: string, defaultPath?: string): Promise<string | null>
  openPath(dirPath: string): Promise<{ ok: boolean; error?: string }>
  openExternal(url: string): Promise<boolean>
  navAction(action: 'back' | 'forward' | 'reload' | 'devtools'): void
  getNavState(): Promise<DesktopNavState>
  onNavState(cb: (state: DesktopNavState) => void): () => void
  onBeforeClose(cb: () => void | Promise<void>): () => void
  notifyCloseReady(): void
  getDesktopInfo(): Promise<DesktopInfo>
}

declare global {
  interface Window {
    cetPreview?: boolean
    cetDesktop?: CetDesktopAPI
  }
}

export function getDesktopApi(): CetDesktopAPI | null {
  return typeof window !== 'undefined' && window.cetDesktop?.isDesktop ? window.cetDesktop : null
}

export function isDesktopApp(): boolean {
  return getDesktopApi() !== null
}

export function syncDesktopTheme(theme: Theme): void {
  getDesktopApi()?.setTheme(theme)
}

type FlushHandler = () => void | Promise<void>
const flushHandlers = new Set<FlushHandler>()

/** Register an async cleanup callback invoked right before the desktop window closes. */
export function registerDesktopFlushHandler(handler: FlushHandler): () => void {
  flushHandlers.add(handler)
  return () => { flushHandlers.delete(handler) }
}

export async function runDesktopFlushHandlers(): Promise<void> {
  const tasks = Array.from(flushHandlers).map(fn => Promise.resolve().then(() => fn()).catch(() => {}))
  await Promise.all(tasks)
}
