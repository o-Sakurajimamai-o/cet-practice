import { createContext, useCallback, useContext, useMemo, useState, type ReactNode } from 'react'
import type { Mark } from './components/MarkableMaterial'

export interface PracticeDictState {
  inPractice: boolean
  locked: boolean
  lockReason?: string
  marks: Mark[]
}

interface DictContextValue {
  open: boolean
  setOpen: (v: boolean | ((prev: boolean) => boolean)) => void
  query: string
  setQuery: (q: string) => void
  lookupSeq: number
  lookupWord: (word: string) => void
  inPractice: boolean
  locked: boolean
  lockReason: string
  marks: Mark[]
  setPracticeState: (state: PracticeDictState) => void
}

const DEFAULT_LOCK_REASON = '交卷后开放离线查词'

const DictContext = createContext<DictContextValue | null>(null)

export function DictProvider({ children }: { children: ReactNode }) {
  const [open, setOpenState] = useState(false)
  const [query, setQuery] = useState('')
  const [lookupSeq, setLookupSeq] = useState(0)
  const [practiceState, setPracticeStateRaw] = useState<PracticeDictState>({
    inPractice: false,
    locked: false,
    lockReason: DEFAULT_LOCK_REASON,
    marks: [],
  })

  const setPracticeState = useCallback((next: PracticeDictState) => {
    setPracticeStateRaw(prev => {
      const reason = next.lockReason || DEFAULT_LOCK_REASON
      if (
        prev.inPractice === next.inPractice &&
        prev.locked === next.locked &&
        prev.lockReason === reason &&
        prev.marks === next.marks
      ) {
        return prev
      }
      return {
        inPractice: next.inPractice,
        locked: next.locked,
        lockReason: reason,
        marks: next.marks,
      }
    })
    if (next.locked) {
      setOpenState(false)
    }
  }, [])

  const setOpen = useCallback((v: boolean | ((prev: boolean) => boolean)) => {
    setOpenState(prev => {
      const next = typeof v === 'function' ? v(prev) : v
      if (next && practiceState.locked) return false
      return next
    })
  }, [practiceState.locked])

  const lookupWord = useCallback((word: string) => {
    if (practiceState.locked) return
    const clean = word.trim()
    if (!clean) return
    setQuery(clean)
    setLookupSeq(n => n + 1)
    setOpenState(true)
  }, [practiceState.locked])

  const value = useMemo<DictContextValue>(() => ({
    open: practiceState.locked ? false : open,
    setOpen,
    query,
    setQuery,
    lookupSeq,
    lookupWord,
    inPractice: practiceState.inPractice,
    locked: practiceState.locked,
    lockReason: practiceState.lockReason || DEFAULT_LOCK_REASON,
    marks: practiceState.marks,
    setPracticeState,
  }), [open, setOpen, query, lookupSeq, lookupWord, practiceState, setPracticeState])

  return <DictContext.Provider value={value}>{children}</DictContext.Provider>
}

export function useDict(): DictContextValue {
  const ctx = useContext(DictContext)
  if (!ctx) throw new Error('useDict must be used within DictProvider')
  return ctx
}
