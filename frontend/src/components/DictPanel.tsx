import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { dictLookup, type DictResult } from '../api'
import Icon from './Icon'
import type { Mark } from './MarkableMaterial'

export interface DictPanelProps {
  query: string
  onQueryChange: (q: string) => void
  marks: Mark[]
  showMarkedSection?: boolean
  lookupSeq?: number
  autoFocus?: boolean
  onClose?: () => void
}

const SINGLE_WORD_RE = /^[A-Za-z][A-Za-z'-]{1,40}$/

const EXAM_LABELS: Record<string, string> = {
  cet4: '四级',
  cet6: '六级',
  kaoyan: '考研',
  'cet-4': '四级',
  'cet-6': '六级',
  四级: '四级',
  六级: '六级',
  考研: '考研',
}

function examBadgeLabel(raw: string): string {
  return EXAM_LABELS[raw.trim().toLowerCase()] || raw
}

function formatPhonetic(phonetic?: string): string {
  if (!phonetic) return ''
  const p = phonetic.trim()
  if (!p) return ''
  if ((p.startsWith('/') && p.endsWith('/')) || (p.startsWith('[') && p.endsWith(']'))) return p
  return `/${p}/`
}

function extractMarkedWords(marks: Mark[]): string[] {
  const seen = new Set<string>()
  const words: string[] = []
  for (const m of marks) {
    const cleaned = m.text
      .replace(/[’‘]/g, "'")
      .trim()
      .replace(/^[^A-Za-z]+|[^A-Za-z]+$/g, '')
    if (!SINGLE_WORD_RE.test(cleaned)) continue
    const key = cleaned.toLowerCase()
    if (seen.has(key)) continue
    seen.add(key)
    words.push(cleaned)
  }
  return words
}

export function DictPanel({
  query,
  onQueryChange,
  marks,
  showMarkedSection = false,
  lookupSeq = 0,
  autoFocus = false,
  onClose,
}: DictPanelProps) {
  const [loading, setLoading] = useState(false)
  const [result, setResult] = useState<DictResult | null>(null)
  const [error, setError] = useState('')
  const inputRef = useRef<HTMLInputElement>(null)
  const typedQueryRef = useRef<string | null>(null)
  const timerRef = useRef<number | null>(null)
  const reqIdRef = useRef(0)
  const mountedRef = useRef(true)

  useEffect(() => {
    mountedRef.current = true
    return () => {
      mountedRef.current = false
      if (timerRef.current != null) window.clearTimeout(timerRef.current)
    }
  }, [])

  useEffect(() => {
    if (autoFocus) {
      requestAnimationFrame(() => inputRef.current?.focus())
    }
  }, [autoFocus])

  const runLookup = useCallback((word: string) => {
    const trimmed = word.trim()
    if (timerRef.current != null) {
      window.clearTimeout(timerRef.current)
      timerRef.current = null
    }
    const id = ++reqIdRef.current
    if (!trimmed) {
      setLoading(false)
      setResult(null)
      setError('')
      return
    }
    setLoading(true)
    setError('')
    dictLookup(trimmed)
      .then(data => {
        if (!mountedRef.current || id !== reqIdRef.current) return
        setResult(data)
        setLoading(false)
      })
      .catch(() => {
        if (!mountedRef.current || id !== reqIdRef.current) return
        setResult(null)
        setError('词典查询失败，请稍后重试。')
        setLoading(false)
      })
  }, [])

  useEffect(() => {
    const trimmed = query.trim()
    const isTyped = typedQueryRef.current === query
    typedQueryRef.current = null

    if (timerRef.current != null) {
      window.clearTimeout(timerRef.current)
      timerRef.current = null
    }

    if (!trimmed) {
      reqIdRef.current += 1
      setLoading(false)
      setResult(null)
      setError('')
      return
    }

    if (!isTyped) {
      runLookup(trimmed)
      return
    }

    timerRef.current = window.setTimeout(() => {
      timerRef.current = null
      runLookup(trimmed)
    }, 180)

    return () => {
      if (timerRef.current != null) {
        window.clearTimeout(timerRef.current)
        timerRef.current = null
      }
    }
  }, [query, lookupSeq, runLookup])

  const selectWord = useCallback((word: string) => {
    const clean = word.trim()
    if (!clean) return
    typedQueryRef.current = null
    if (clean === query.trim()) {
      runLookup(clean)
    } else {
      onQueryChange(clean)
    }
  }, [onQueryChange, query, runLookup])

  const handleClear = useCallback(() => {
    typedQueryRef.current = ''
    onQueryChange('')
    reqIdRef.current += 1
    setLoading(false)
    setResult(null)
    setError('')
    inputRef.current?.focus()
  }, [onQueryChange])

  const markedWords = useMemo(() => extractMarkedWords(marks), [marks])
  const trimmedQuery = query.trim()
  const activeKey = trimmedQuery.toLowerCase()

  const displayWord = result?.word || result?.query || trimmedQuery
  const phonetic = formatPhonetic(result?.phonetic)
  const examBadges = useMemo(() => {
    if (!result?.exams?.length) return []
    const seen = new Set<string>()
    const list: string[] = []
    for (const ex of result.exams) {
      const label = examBadgeLabel(ex)
      if (!label || seen.has(label)) continue
      seen.add(label)
      list.push(label)
    }
    return list
  }, [result?.exams])
  const showLemmaBtn = !!(result?.found && result.lemma && result.lemma.toLowerCase() !== displayWord.toLowerCase())

  return (
    <section className="dict-panel" aria-label="离线查词" data-mark-skip>
      <div className="dict-head">
        <div className="dict-head-main">
          <Icon name="book" size={16} />
          <span className="dict-title">离线查词</span>
          <span className="dict-corpus-tag">四六级 · 考研</span>
        </div>
        {onClose && (
          <button
            type="button"
            className="dict-close"
            aria-label="关闭离线查词"
            title="关闭 (Esc)"
            onClick={onClose}
          >
            <Icon name="close" size={15} />
          </button>
        )}
      </div>

      <div className="dict-content">
        <div className="dict-search">
          <Icon name="search" size={15} className="dict-search-icon" />
          <input
            ref={inputRef}
            type="search"
            className="dict-input"
            value={query}
            placeholder="输入英文单词，或在交卷后双击文章词…"
            aria-label="输入英文单词查词"
            onChange={e => {
              typedQueryRef.current = e.target.value
              onQueryChange(e.target.value)
            }}
            onKeyDown={e => {
              if (e.key === 'Enter') {
                e.preventDefault()
                runLookup(query)
              }
            }}
          />
          {query && (
            <button
              type="button"
              className="dict-clear"
              aria-label="清空查词"
              onClick={handleClear}
            >
              <Icon name="close" size={14} />
            </button>
          )}
        </div>

        <div className="dict-body">
          {loading && <div className="dict-status muted small" role="status">查询中…</div>}

          {!loading && error && <div className="dict-error small" role="alert">{error}</div>}

          {!loading && !error && result && result.found && (
            <div className="dict-entry">
              <div className="dict-word-row">
                <strong className="dict-word">{displayWord}</strong>
                {phonetic && <span className="dict-phonetic muted">{phonetic}</span>}
                {examBadges.length > 0 && (
                  <span className="dict-exams chip-row">
                    {examBadges.map(badge => (
                      <span key={badge} className="tag info dict-exam-tag">{badge}</span>
                    ))}
                  </span>
                )}
              </div>

              {showLemmaBtn && (
                <div className="dict-lemma-row">
                  <button
                    type="button"
                    className="dict-lemma-btn"
                    onClick={() => selectWord(result.lemma!)}
                  >
                    原型：{result.lemma}
                  </button>
                </div>
              )}

              {result.meanings && result.meanings.length > 0 && (
                <ul className="dict-meanings">
                  {result.meanings.map((meaning, idx) => (
                    <li key={idx}>{meaning}</li>
                  ))}
                </ul>
              )}

              {result.lemma_meanings && result.lemma_meanings.length > 0 && (
                <div className="dict-lemma-section">
                  <div className="dict-subhead muted small">原型释义</div>
                  <ul className="dict-meanings dict-lemma-meanings">
                    {result.lemma_meanings.map((meaning, idx) => (
                      <li key={idx}>{meaning}</li>
                    ))}
                  </ul>
                </div>
              )}
            </div>
          )}

          {!loading && !error && result && !result.found && (
            <div className="dict-not-found">
              <p className="dict-reason muted small">
                {result.reason || '该词未出现在四六级/考研真题词库中'}
              </p>
              {result.suggestions && result.suggestions.length > 0 && (
                <div className="dict-suggestions">
                  <div className="dict-subhead muted small">相近词条</div>
                  <div className="chip-row">
                    {result.suggestions.map(s => (
                      <button
                        key={s.word}
                        type="button"
                        className="dict-suggest-chip"
                        title={s.brief ? `${s.word} · ${s.brief}` : s.word}
                        onClick={() => selectWord(s.word)}
                      >
                        {s.word}
                      </button>
                    ))}
                  </div>
                </div>
              )}
            </div>
          )}

          {!loading && !error && !result && !trimmedQuery && (
            <p className="dict-idle muted small">
              {showMarkedSection
                ? '输入英文单词，或双击文章/题干中的单词即可离线查义。'
                : '输入四六级 / 考研真题英文单词即可离线查询音标与释义。'}
            </p>
          )}
        </div>

        {(showMarkedSection || markedWords.length > 0) && (
          <div className="dict-marked">
            <div className="dict-marked-head">
              <span>本篇已划单词（去重）</span>
              <span className="tab-count">{markedWords.length}</span>
            </div>
            {markedWords.length > 0 ? (
              <div className="dict-word-pills chip-row">
                {markedWords.map(word => (
                  <button
                    key={word.toLowerCase()}
                    type="button"
                    className={`dict-word-pill${word.toLowerCase() === activeKey ? ' active' : ''}`}
                    onClick={() => selectWord(word)}
                  >
                    {word}
                  </button>
                ))}
              </div>
            ) : (
              <p className="dict-marked-empty muted small">暂无已划单词，双击文章或题干中的英文单词即可自动标记并收录。</p>
            )}
          </div>
        )}
      </div>
    </section>
  )
}

export default DictPanel
