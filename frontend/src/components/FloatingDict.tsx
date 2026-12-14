import { useCallback, useEffect, useRef, useState } from 'react'
import { useDict } from '../dictContext'
import DictPanel from './DictPanel'
import Icon from './Icon'

const STORAGE_KEY = 'dictFabPos.v1'
const FAB_SIZE = 48
const EDGE_MARGIN = 16
const DRAG_THRESHOLD = 5

interface StoredPos {
  side: 'left' | 'right'
  yRatio: number
}

function getTopMargin(): number {
  const isDesktop = document.documentElement.classList.contains('is-desktop')
  return (isDesktop ? 36 : 0) + 12
}

function clampY(y: number): number {
  const minY = getTopMargin()
  const maxY = Math.max(minY, window.innerHeight - FAB_SIZE - 16)
  return Math.min(maxY, Math.max(minY, y))
}

function clampX(x: number): number {
  const minX = EDGE_MARGIN
  const maxX = Math.max(minX, window.innerWidth - FAB_SIZE - EDGE_MARGIN)
  return Math.min(maxX, Math.max(minX, x))
}

function loadInitialPos(): StoredPos {
  try {
    const raw = localStorage.getItem(STORAGE_KEY)
    if (raw) {
      const parsed = JSON.parse(raw)
      if ((parsed.side === 'left' || parsed.side === 'right') && typeof parsed.yRatio === 'number' && Number.isFinite(parsed.yRatio)) {
        return { side: parsed.side, yRatio: Math.min(0.95, Math.max(0.05, parsed.yRatio)) }
      }
    }
  } catch { /* ignore storage errors */ }
  // Default on the right edge, below the 50% vertical center so it does not overlap the section next arrow.
  return { side: 'right', yRatio: 0.68 }
}

function resolveCoords(pos: StoredPos): { x: number; y: number } {
  const x = pos.side === 'left'
    ? EDGE_MARGIN
    : Math.max(EDGE_MARGIN, window.innerWidth - FAB_SIZE - EDGE_MARGIN)
  const y = clampY(pos.yRatio * window.innerHeight - FAB_SIZE / 2)
  return { x, y }
}

export default function FloatingDict() {
  const { open, setOpen, query, setQuery, lookupSeq, locked, lockReason, inPractice, marks } = useDict()
  const [storedPos, setStoredPos] = useState<StoredPos>(() => loadInitialPos())
  const [coords, setCoords] = useState<{ x: number; y: number }>(() => resolveCoords(loadInitialPos()))
  const [dragging, setDragging] = useState(false)
  const [lockTip, setLockTip] = useState('')

  const dragRef = useRef<{
    pointerId: number
    startX: number
    startY: number
    origX: number
    origY: number
    moved: boolean
  } | null>(null)
  const tipTimerRef = useRef<number | null>(null)

  useEffect(() => {
    const onResize = () => {
      setCoords(resolveCoords(storedPos))
    }
    window.addEventListener('resize', onResize)
    return () => window.removeEventListener('resize', onResize)
  }, [storedPos])

  useEffect(() => {
    if (!open) return
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setOpen(false)
    }
    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [open, setOpen])

  useEffect(() => {
    if (!locked) setLockTip('')
  }, [locked])

  useEffect(() => () => {
    if (tipTimerRef.current != null) window.clearTimeout(tipTimerRef.current)
  }, [])

  const showLockTip = useCallback(() => {
    setLockTip(lockReason || '交卷后开放离线查词')
    if (tipTimerRef.current != null) window.clearTimeout(tipTimerRef.current)
    tipTimerRef.current = window.setTimeout(() => {
      tipTimerRef.current = null
      setLockTip('')
    }, 2200)
  }, [lockReason])

  const onPointerDown = (e: React.PointerEvent<HTMLButtonElement>) => {
    if (e.button !== 0) return
    e.currentTarget.setPointerCapture(e.pointerId)
    dragRef.current = {
      pointerId: e.pointerId,
      startX: e.clientX,
      startY: e.clientY,
      origX: coords.x,
      origY: coords.y,
      moved: false,
    }
  }

  const onPointerMove = (e: React.PointerEvent<HTMLButtonElement>) => {
    const d = dragRef.current
    if (!d || d.pointerId !== e.pointerId) return
    const dx = e.clientX - d.startX
    const dy = e.clientY - d.startY
    if (!d.moved && Math.hypot(dx, dy) >= DRAG_THRESHOLD) {
      d.moved = true
      setDragging(true)
    }
    if (d.moved) {
      setCoords({
        x: clampX(d.origX + dx),
        y: clampY(d.origY + dy),
      })
    }
  }

  const finishDrag = (e: React.PointerEvent<HTMLButtonElement>, cancelled = false) => {
    const d = dragRef.current
    if (!d || d.pointerId !== e.pointerId) return
    dragRef.current = null
    try {
      if (e.currentTarget.hasPointerCapture(e.pointerId)) {
        e.currentTarget.releasePointerCapture(e.pointerId)
      }
    } catch { /* ignore */ }

    if (d.moved) {
      setDragging(false)
      const finalX = clampX(d.origX + (e.clientX - d.startX))
      const finalY = clampY(d.origY + (e.clientY - d.startY))
      const side: 'left' | 'right' = finalX + FAB_SIZE / 2 < window.innerWidth / 2 ? 'left' : 'right'
      const yRatio = Math.min(0.95, Math.max(0.05, (finalY + FAB_SIZE / 2) / Math.max(1, window.innerHeight)))
      const next: StoredPos = { side, yRatio }
      setStoredPos(next)
      setCoords(resolveCoords(next))
      try { localStorage.setItem(STORAGE_KEY, JSON.stringify(next)) } catch { /* ignore */ }
      return
    }

    if (cancelled) return
    if (locked) {
      showLockTip()
      return
    }
    setOpen(prev => !prev)
  }

  const isRight = coords.x + FAB_SIZE / 2 >= window.innerWidth / 2
  const panelWidth = Math.min(356, Math.max(260, window.innerWidth - 24))
  const topMargin = getTopMargin()
  const gap = 8

  // Place popover snug beside the FAB, keeping it completely inside the viewport.
  let panelLeft = isRight
    ? coords.x - panelWidth - gap
    : coords.x + FAB_SIZE + gap
  if (panelLeft < 12) panelLeft = 12
  if (panelLeft + panelWidth > window.innerWidth - 12) {
    panelLeft = Math.max(12, window.innerWidth - panelWidth - 12)
  }

  // Anchor bottom-flush when FAB is in the lower half so short popovers stay right beside the FAB
  // instead of floating high above it; anchor top-flush when FAB is in the upper half.
  const anchorBottom = coords.y + FAB_SIZE / 2 > window.innerHeight / 2
  const panelBottom = Math.max(16, window.innerHeight - (coords.y + FAB_SIZE))
  const panelTop = Math.max(topMargin, coords.y)
  const maxPanelH = anchorBottom
    ? Math.min(540, Math.max(240, window.innerHeight - panelBottom - topMargin))
    : Math.min(540, Math.max(240, window.innerHeight - panelTop - 16))

  return (
    <>
      <div
        className={`dict-fab-wrap${dragging ? ' is-dragging' : ''}${isRight ? ' side-right' : ' side-left'}`}
        style={{ left: coords.x, top: coords.y }}
        data-mark-skip
      >
        <button
          type="button"
          className={`dict-fab${open ? ' is-open' : ''}${locked ? ' is-locked' : ''}`}
          aria-label={locked ? `离线查词（${lockReason}）` : open ? '关闭离线查词' : '打开离线查词'}
          aria-expanded={!locked && open}
          aria-disabled={locked}
          title={locked ? `${lockReason}（可拖动图标位置）` : '离线查词（点击打开，按住可拖动）'}
          onPointerDown={onPointerDown}
          onPointerMove={onPointerMove}
          onPointerUp={e => finishDrag(e, false)}
          onPointerCancel={e => finishDrag(e, true)}
          onKeyDown={e => {
            if (e.key === 'Enter' || e.key === ' ') {
              e.preventDefault()
              if (locked) showLockTip()
              else setOpen(prev => !prev)
            }
          }}
        >
          <Icon name={open ? 'close' : 'book'} size={20} />
          {locked && (
            <span className="dict-fab-lock" aria-hidden="true">
              <Icon name="lock" size={11} />
            </span>
          )}
        </button>

        {lockTip && (
          <div className="dict-fab-tip" role="status" aria-live="polite">
            <Icon name="lock" size={13} />
            <span>{lockTip}</span>
          </div>
        )}
      </div>

      {open && !locked && (
        <div
          className="dict-popover"
          role="dialog"
          aria-label="离线查词"
          data-mark-skip
          style={{
            left: panelLeft,
            ...(anchorBottom ? { bottom: panelBottom } : { top: panelTop }),
            width: panelWidth,
            maxHeight: maxPanelH,
          }}
        >
          <DictPanel
            query={query}
            onQueryChange={setQuery}
            marks={marks}
            showMarkedSection={inPractice}
            lookupSeq={lookupSeq}
            autoFocus={!query}
            onClose={() => setOpen(false)}
          />
        </div>
      )}
    </>
  )
}
