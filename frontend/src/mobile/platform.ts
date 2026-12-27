/// <reference types="vite/client" />
// Only the separate mobile build includes the offline data service.
export const mobile = import.meta.env.MODE === 'mobile'
type Host = {
  cetAndroid?: { postMessage: (message: string) => void }
  webkit?: {messageHandlers?: {cet?: { postMessage: (message: string) => void }}}
  cetReply?: (id: number, error: string | null, value: any) => void
}
const host = window as Host
const bridge = host.cetAndroid || host.webkit?.messageHandlers?.cet
const waiting = new Map<number, {resolve: (v: any) => void; reject: (e: Error) => void}>()
let sequence = 0

if (mobile) {
  document.documentElement.classList.add('mobile-app')
  if (!crypto.randomUUID) Object.defineProperty(crypto, 'randomUUID', {value: () => {
    const bytes = crypto.getRandomValues(new Uint8Array(16))
    bytes[6] = bytes[6] & 15 | 64
    bytes[8] = bytes[8] & 63 | 128
    return [...bytes].map((b,i)=>([4,6,8,10].includes(i) ? '-' : '') + b.toString(16).padStart(2,'0')).join('')
  }})
  host.cetReply = (id,error,value) => {
    const pending = waiting.get(id)
    if (!pending) return
    waiting.delete(id)
    if (error) pending.reject(new Error(error))
    else pending.resolve(value)
  }
}
export function native(op: string, payload?: any): Promise<any> {
  return new Promise((resolve, reject) => {
    if (!bridge) return reject(new Error('请在英语研习室移动端打开'))
    const id = ++sequence
    waiting.set(id, {resolve, reject})
    try { bridge.postMessage(JSON.stringify({id,op,payload})) }
    catch (e) { waiting.delete(id); reject(e) }
  })
}
