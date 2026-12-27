import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import { api } from '../api'

export type Mark = { id: string; paper_key: string; section: string; passage_index: number; start_offset: number; end_offset: number; text: string; created_at: string }

const DBLCLICK_IGNORE_SELECTOR = 'button, input, textarea, select, a, .mark-tools, [data-mark-control], [data-save-mark], [data-mark-skip]'

// Ignore interactive blank slots: their labels change as answers are selected.
function textNodes(root: HTMLElement): Text[] {
  const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT)
  const nodes: Text[] = []
  let node: Node | null
  while ((node = walker.nextNode())) {
    const button = node.parentElement?.closest('button')
    const skipped = node.parentElement?.closest('[data-mark-skip]')
    // Inline translations have their own anchors; legacy English offsets stay unchanged.
    if (skipped && root !== skipped && root.contains(skipped)) continue
    if (!button || !root.contains(button)) nodes.push(node as Text)
  }
  return nodes
}
function textOffset(root: HTMLElement, target: Node, offset: number): number | null {
  if (!root.contains(target)) return null
  const prefix = new Range()
  prefix.selectNodeContents(root)
  prefix.setEnd(target, offset)
  let total = 0
  for (const node of textNodes(root)) {
    if (node === target) return total + offset
    if (prefix.comparePoint(node, node.data.length) === 0) total += node.data.length
  }
  return total
}

function resolveMarkTarget(root: HTMLElement, range: Range): { target: HTMLElement; index: number } | null {
  const passages = Array.from(root.querySelectorAll<HTMLElement>('.passage'))
  const explicitTargets = Array.from(root.querySelectorAll<HTMLElement>('[data-mark-index]'))
  // Mouse drags may start on the edge of an option and include only surrounding whitespace.
  const matches = explicitTargets.filter(el => range.intersectsNode(el))
  // Kaoyan nests targets (a reading text 100+n holds its Chinese paragraphs), so the innermost one wins;
  // document order puts it last. CET has no nested targets, so its choice is unchanged.
  const explicit = [...matches].reverse().find(el => el.contains(range.startContainer) && el.contains(range.endContainer))
    || (matches.length === 1 ? matches[0] : undefined)
  const passageIndex = passages.findIndex(el => el.contains(range.startContainer) && el.contains(range.endContainer))
  const target = explicit || passages[passageIndex]
  const index = explicit ? Number(explicit.dataset.markIndex) : passageIndex
  if (!target || index < 0 || Number.isNaN(index)) return null
  return { target, index }
}

function trimEdgeNonWord(raw: string): { lead: number; trail: number; text: string } {
  const leadMatch = raw.match(/^[^A-Za-z]+/)
  const trailMatch = raw.match(/[^A-Za-z]+$/)
  const lead = leadMatch ? leadMatch[0].length : 0
  const trail = trailMatch ? trailMatch[0].length : 0
  const endIdx = Math.max(lead, raw.length - trail)
  return { lead, trail, text: raw.slice(lead, endIdx) }
}

// Use the same ranges for painting and hit testing, including legacy offsets and nested translations.
function rangesForMark(root: HTMLElement, mark: Mark): Range[] {
  const passages = root.querySelectorAll<HTMLElement>('.passage')
  const el = mark.passage_index < 10 ? passages[mark.passage_index]
    : root.querySelector<HTMLElement>(`[data-mark-index="${mark.passage_index}"]`)
  if (!el) return []
  const nodes = textNodes(el), text = nodes.map(node => node.data).join('')
  let start = mark.start_offset
  if (text.slice(start, mark.end_offset) !== mark.text) {
    const first = text.indexOf(mark.text)
    if (first < 0 || text.indexOf(mark.text, first + 1) >= 0) return []
    start = first
  }
  const ranges: Range[] = []
  let offset = 0
  for (const node of nodes) {
    const from = Math.max(0, start - offset)
    const to = Math.min(node.length, start + mark.text.length - offset)
    if (to > from) {
      const range = new Range(); range.setStart(node, from); range.setEnd(node, to); ranges.push(range)
    }
    offset += node.length
    if (offset >= start + mark.text.length) break
  }
  return ranges
}

export default function MarkableMaterial({
  paper,
  section,
  onLookupWord,
  onMarksChange,
  children,
}: {
  paper: string
  section: string
  onLookupWord?: (word: string) => void
  onMarksChange?: (marks: Mark[]) => void
  children: React.ReactNode
}) {
  const ref = useRef<HTMLDivElement>(null)
  const [marks, setMarks] = useState<Mark[]>([])
  const [pending, setPending] = useState<Mark | null>(null)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [busy, setBusy] = useState(false)
  const [deletingId, setDeletingId] = useState<string | null>(null)
  const [popup, setPopup] = useState<{x: number; y: number} | null>(null)
  const [markPopup, setMarkPopup] = useState<{ ids: string[]; x: number; y: number } | null>(null)
  const lastDblClickAt = useRef(0)
  const noticeTimer = useRef<number | null>(null)
  const savingKeysRef = useRef<Set<string>>(new Set())
  const scopeRef = useRef(`${paper}::${section}`)
  const onMarksChangeRef = useRef(onMarksChange)
  onMarksChangeRef.current = onMarksChange
  const supported = typeof CSS !== 'undefined' && 'highlights' in CSS && 'Highlight' in window

  function showNotice(msg: string) {
    setNotice(msg)
    if (noticeTimer.current != null) window.clearTimeout(noticeTimer.current)
    noticeTimer.current = window.setTimeout(() => {
      setNotice('')
      noticeTimer.current = null
    }, 2600)
  }

  useEffect(() => {
    onMarksChangeRef.current?.(marks)
  }, [marks])

  useEffect(() => {
    return () => {
      if (noticeTimer.current != null) window.clearTimeout(noticeTimer.current)
    }
  }, [])

  useEffect(() => {
    const dismissSelection = () => { setPending(null); setPopup(null) }
    const dismiss = () => { dismissSelection(); setMarkPopup(null) }
    let captureTimer: number | undefined
    const onSelectionChange = () => {
      window.clearTimeout(captureTimer)
      const selection = window.getSelection()
      if (!selection || selection.isCollapsed || !selection.rangeCount
        || !ref.current?.contains(selection.getRangeAt(0).commonAncestorContainer)) dismissSelection()
      else if (window.matchMedia('(pointer: coarse)').matches) captureTimer = window.setTimeout(() => capture(), 180)
    }
    const onPointerDown = (event: PointerEvent) => {
      const target = event.target
      if (target instanceof Element && target.closest('[data-save-mark], [data-mark-control]')) return
      dismiss()
    }
    const onKeyDown = (event: KeyboardEvent) => { if (event.key === 'Escape') dismiss() }
    document.addEventListener('selectionchange', onSelectionChange)
    document.addEventListener('pointerdown', onPointerDown, true)
    document.addEventListener('keydown', onKeyDown)
    return () => {
      window.clearTimeout(captureTimer)
      document.removeEventListener('selectionchange', onSelectionChange)
      document.removeEventListener('pointerdown', onPointerDown, true)
      document.removeEventListener('keydown', onKeyDown)
    }
  }, [])
  useEffect(() => {
    let alive = true
    scopeRef.current = `${paper}::${section}`
    savingKeysRef.current.clear()
    setMarks([]); setPending(null); setPopup(null); setMarkPopup(null); setError(''); setNotice('')
    api(`/api/marks?paper_key=${encodeURIComponent(paper)}&section=${encodeURIComponent(section)}`)
      .then(d => { if (alive) setMarks(d.marks) })
      .catch(() => { if (alive) setError('标记加载失败，请刷新页面重试。') })
    return () => { alive = false }
  }, [paper, section])
  useLayoutEffect(() => {
    if (!supported || !ref.current) return
    const root = ref.current
    const registry = (CSS as any).highlights
    const refresh = () => {
      const ranges = marks.flatMap(mark => rangesForMark(root, mark))
      registry.set('practice-marks', new (window as any).Highlight(...ranges))
    }
    refresh()
    // Explanations and their selectable text mount only when the user opens them.
    const observer = new MutationObserver(refresh)
    observer.observe(root, { childList: true, subtree: true, characterData: true })
    return () => { observer.disconnect(); registry.delete('practice-marks') }
  }, [marks, supported])
  function capture(event?: React.MouseEvent<HTMLDivElement>) {
    if (event?.detail === 2 || Date.now() - lastDblClickAt.current < 250) {
      setPending(null); setPopup(null); return
    }
    const selection = window.getSelection(), root = ref.current
    if (!selection || selection.isCollapsed || !root || !selection.rangeCount) { setPending(null); setPopup(null); return }
    const originalRange = selection.getRangeAt(0)
    const resolved = resolveMarkTarget(root, originalRange)
    if (!resolved) { setPending(null); setPopup(null); return }
    const { target, index } = resolved
    const range = originalRange.cloneRange()
    if (!target.contains(range.startContainer)) range.setStart(target, 0)
    if (!target.contains(range.endContainer)) range.setEnd(target, target.childNodes.length)
    if (range.toString().trim() !== originalRange.toString().trim()) { setPending(null); setPopup(null); return }
    // Do not persist a selection that spans a changing fill-in blank.
    if (Array.from(target.querySelectorAll('button')).some(button => range.intersectsNode(button))) {
      setPending(null); setPopup(null); setError('请避开空位按钮，选择单词或短句。'); return
    }
    const rawStart = textOffset(target, range.startContainer, range.startOffset)
    const rawEnd = textOffset(target, range.endContainer, range.endOffset)
    const raw = range.toString()
    const text = raw.trim()
    if (rawStart === null || rawEnd === null || !text || text.length > 500) { setPending(null); setPopup(null); return }
    const lead = raw.length - raw.trimStart().length
    const trail = raw.length - raw.trimEnd().length
    const start = rawStart + lead
    const end = rawEnd - trail
    if (start >= end) { setPending(null); setPopup(null); return }
    setError('')
    setPending({ id: crypto.randomUUID(), paper_key: paper, section, passage_index: index, start_offset: start, end_offset: end, text, created_at: new Date().toISOString() })
    const rect = range.getBoundingClientRect()
    const touch = window.matchMedia('(pointer: coarse)').matches
    const y = touch && rect.bottom + 64 < window.innerHeight ? rect.bottom + 12 : rect.top - 44
    setPopup({ x: Math.max(66, Math.min(window.innerWidth - 66, (rect.left + rect.right) / 2)), y: Math.max(8, y) })
  }
  async function handleDoubleClick(event: React.MouseEvent<HTMLDivElement>) {
    const root = ref.current
    if (!root) return
    const targetEl = event.target instanceof Element
      ? event.target
      : event.target instanceof Node
        ? event.target.parentElement
        : null
    if (!targetEl || targetEl.closest(DBLCLICK_IGNORE_SELECTOR)) return

    let baseRange: Range
    let cleanText: string
    const tokEl = targetEl.closest<HTMLElement>('.w-tok')
    if (tokEl && root.contains(tokEl)) {
      baseRange = document.createRange()
      if (tokEl.firstChild instanceof Text && tokEl.childNodes.length === 1) {
        baseRange.setStart(tokEl.firstChild, 0)
        baseRange.setEnd(tokEl.firstChild, tokEl.firstChild.data.length)
      } else {
        baseRange.selectNodeContents(tokEl)
      }
      cleanText = baseRange.toString().trim()
    } else {
      const selection = window.getSelection()
      if (!selection || selection.isCollapsed || !selection.rangeCount) return
      const selRange = selection.getRangeAt(0)
      if (!root.contains(selRange.commonAncestorContainer)) return
      baseRange = selRange.cloneRange()
      cleanText = trimEdgeNonWord(baseRange.toString()).text
    }

    if (!/[A-Za-z]/.test(cleanText) || cleanText.length > 80) return

    lastDblClickAt.current = Date.now()
    setPending(null); setPopup(null); setMarkPopup(null); setError('')
    onLookupWord?.(cleanText)

    const resolved = resolveMarkTarget(root, baseRange)
    if (!resolved) return
    const { target, index } = resolved
    const range = baseRange.cloneRange()
    if (!target.contains(range.startContainer)) range.setStart(target, 0)
    if (!target.contains(range.endContainer)) range.setEnd(target, target.childNodes.length)
    if (range.toString().trim() !== baseRange.toString().trim()) return
    if (Array.from(target.querySelectorAll('button')).some(button => range.intersectsNode(button))) return

    const rawStart = textOffset(target, range.startContainer, range.startOffset)
    const rawEnd = textOffset(target, range.endContainer, range.endOffset)
    if (rawStart === null || rawEnd === null) return

    const trimmed = tokEl && root.contains(tokEl)
      ? { lead: 0, trail: 0, text: range.toString() }
      : trimEdgeNonWord(range.toString())
    const start = rawStart + trimmed.lead
    const end = rawEnd - trimmed.trail
    const markText = trimmed.text
    if (start >= end || !/[A-Za-z]/.test(markText) || markText.length > 80) return

    const alreadyMarked = marks.some(m => m.passage_index === index && m.start_offset === start && m.end_offset === end)
    if (alreadyMarked) {
      showNotice(`“${markText}” 已在标记中`)
      return
    }

    const dedupKey = `${index}:${start}:${end}`
    if (savingKeysRef.current.has(dedupKey)) return
    savingKeysRef.current.add(dedupKey)
    const activeScope = scopeRef.current
    const newMark: Mark = {
      id: crypto.randomUUID(),
      paper_key: paper,
      section,
      passage_index: index,
      start_offset: start,
      end_offset: end,
      text: markText,
      created_at: new Date().toISOString(),
    }
    try {
      const added: Mark = await api('/api/marks', { method: 'POST', body: JSON.stringify(newMark) })
      if (scopeRef.current !== activeScope) return
      setMarks(prev => prev.some(m => m.passage_index === added.passage_index && m.start_offset === added.start_offset && m.end_offset === added.end_offset)
        ? prev
        : [...prev, added])
      setPending(null); setPopup(null)
      window.getSelection()?.removeAllRanges()
      showNotice(`已自动标记 “${markText}”`)
    } catch {
      if (scopeRef.current === activeScope) setError('标记保存失败，请重试。')
    } finally {
      savingKeysRef.current.delete(dedupKey)
    }
  }
  async function save() {
    if (!pending || busy) return
    setBusy(true); setError('')
    try { const added = await api('/api/marks', { method: 'POST', body: JSON.stringify(pending) }); setMarks(m => [...m, added]); setPending(null); setPopup(null); window.getSelection()?.removeAllRanges() }
    catch { setError('标记保存失败，请重试。') }
    finally { setBusy(false) }
  }
  async function remove(id: string) {
    if (deletingId) return
    setDeletingId(id); setError('')
    try {
      await api(`/api/marks/${encodeURIComponent(id)}`, { method: 'DELETE' })
      setMarks(m => m.filter(x => x.id !== id))
      setMarkPopup(current => {
        if (!current) return null
        const ids = current.ids.filter(value => value !== id)
        return ids.length ? { ...current, ids } : null
      })
    }
    catch { setError('删除失败，请重试。') }
    finally { setDeletingId(null) }
  }
  function openMarkedText(event: React.MouseEvent<HTMLDivElement>) {
    const root = ref.current, target = event.target
    if (!supported || !root || event.button !== 0 || !window.getSelection()?.isCollapsed
      || (target instanceof Element && target.closest('[data-mark-control], [data-save-mark], .mark-tools'))) return
    const ids = marks.filter(mark => rangesForMark(root, mark).some(range =>
      Array.from(range.getClientRects()).some(rect => event.clientX >= rect.left && event.clientX <= rect.right
        && event.clientY >= rect.top && event.clientY <= rect.bottom))).map(mark => mark.id)
    if (!ids.length) return
    // An option may itself be a button: opening its mark must not change the answer.
    event.preventDefault(); event.stopPropagation()
    setPending(null); setPopup(null); setError('')
    const halfWidth = Math.min(180, Math.max(0, window.innerWidth / 2 - 12))
    setMarkPopup({ ids, x: Math.min(window.innerWidth - halfWidth - 12, Math.max(halfWidth + 12, event.clientX)), y: Math.max(12, Math.min(window.innerHeight - 120, event.clientY + 10)) })
  }
  return <div ref={ref} onMouseUp={capture} onDoubleClick={handleDoubleClick} onClickCapture={openMarkedText}>
    <div className="mark-tools"><span className="mark-help">{onLookupWord ? '双击英文单词自动标记并查词 · 拖选可标记短句 · 点击高亮可查词或取消' : '双击英文单词自动标记 · 拖选可标记短句 · 交卷后开放离线查词'}</span><button data-save-mark disabled={!pending || busy} onMouseDown={e => e.preventDefault()} onClick={save}>标记选中内容</button>
      {notice && <span className="mark-notice" role="status" aria-live="polite">{notice}</span>}
      {marks.length > 0 && <details><summary>已标记 {marks.length}</summary><ul>{marks.map(m => <li key={m.id}><span>{m.text}</span><button disabled={!!deletingId} aria-label={`删除标记 ${m.text}`} onClick={() => remove(m.id)}>取消标记</button></li>)}</ul></details>}
      {!supported && <span>当前浏览器不支持文章内高亮，已保存内容可在标记列表中查看。</span>}
      {error && <span role="alert">{error}</span>}
    </div>
    {pending && popup && <button onPointerDown={e => e.preventDefault()} className="mark-popup" data-save-mark style={{ left: popup.x, top: popup.y }} disabled={busy} onMouseDown={e => e.preventDefault()} onClick={save}>标记选中内容</button>}
    {markPopup && <div className="mark-remove-popup" data-mark-control role="group" aria-label="已标记内容操作" style={{ left: markPopup.x, top: markPopup.y }}>
      {marks.filter(m => markPopup.ids.includes(m.id)).map(m => <div className="mark-remove-row" key={m.id}>
        <span title={m.text}>{m.text}</span>
        {onLookupWord && /[A-Za-z]/.test(m.text) && <button type="button" className="mark-lookup-btn" aria-label={`查词 ${m.text}`} onClick={() => { onLookupWord?.(m.text); setMarkPopup(null) }}>查词</button>}
        <button type="button" disabled={!!deletingId} aria-label={`取消标记 ${m.text}`} onClick={() => remove(m.id)}>{deletingId === m.id ? '取消中…' : '取消标记'}</button>
      </div>)}
      {error && <span role="alert">{error}</span>}
    </div>}
    {children}
  </div>
}
