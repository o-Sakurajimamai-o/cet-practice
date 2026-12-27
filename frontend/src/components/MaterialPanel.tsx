import { useEffect, useState } from 'react'
import { SubjectivePrompt } from './PdfProse'
import PdfProse from './PdfProse'
import type { ReadingTranslationParagraph } from '../readingTranslation'
import Icon from './Icon'
import KaoyanMaterial, { type KaoyanMaterialProps } from './KaoyanMaterial'
import WordTokens from './WordTokens'
import type { ActiveAudioSegment, AudioSegmentRequest, ListeningLineCueSet } from './AudioPlayer'
import readingParagraphs from '../readingParagraphs.json'

/** 左侧材料面板：按题型渲染共享材料（文章/词库/段落/写作翻译题面）。考研材料交给 KaoyanMaterial。 */
export default function MaterialPanel({
  section, mat, selectedBlank, onBlankClick, paperKey,
  wordAnswer, showTranscript, disabled = false, availableBlanks, showReadingTranslation = false, readingTranslation = [], onCollapseListening,
  lineCueSet, hasAudio = false, activeLineSegment, onPlayLineSegment, onToggleLineLoop, kaoyan,
}: {
  section: string
  paperKey?: string
  mat: any
  selectedBlank: number | null
  onBlankClick: (qNo: number) => void
  wordAnswer: Record<number, string>
  showTranscript: boolean
  disabled?: boolean
  availableBlanks?: number[]
  showReadingTranslation?: boolean
  readingTranslation?: ReadingTranslationParagraph[]
  onCollapseListening?: () => void
  lineCueSet?: ListeningLineCueSet
  hasAudio?: boolean
  activeLineSegment?: ActiveAudioSegment | null
  onPlayLineSegment?: (seg: AudioSegmentRequest) => void
  onToggleLineLoop?: (key: string) => void
  // Set only for kaoyan papers: the exam decides the renderer, never the material's shape.
  kaoyan?: Omit<KaoyanMaterialProps, 'section' | 'mat' | 'disabled'>
}) {
  const [collapsedGroups, setCollapsedGroups] = useState<Record<number, boolean>>({})
  const [dictationMode, setDictationMode] = useState(false)
  const [dictationInputs, setDictationInputs] = useState<Record<string, string>>({})
  const [dictationChecked, setDictationChecked] = useState(false)

  useEffect(() => {
    setCollapsedGroups({})
    setDictationMode(false)
    setDictationInputs({})
    setDictationChecked(false)
  }, [paperKey, section])

  if (kaoyan) return <KaoyanMaterial section={section} mat={mat} disabled={disabled} {...kaoyan}/>
  if (!mat) return <div className="card material-card muted">该题型无共享材料。</div>
  const c = mat.content || {}

  const safeDiagramUrl = typeof c.diagram_url === 'string' && c.diagram_url.startsWith('/api/pack-media/') ? c.diagram_url : ''
  const safeDiagramSvgSrc = typeof c.diagram_svg === 'string' && c.diagram_svg.trim()
    ? `data:image/svg+xml;charset=utf-8,${encodeURIComponent(c.diagram_svg)}`
    : ''
  const diagramBlock = (safeDiagramUrl || safeDiagramSvgSrc) ? (
    <div className="diagram-box" data-mark-skip>
      <div className="diagram-title"><Icon name="layers" size={14}/>{c.diagram_title || '地图 / 图表参考'}</div>
      <img className="diagram-img" src={safeDiagramUrl || safeDiagramSvgSrc} alt={c.diagram_title || '地图或图表'} />
    </div>
  ) : null

  if (section === 'listening') {
    const groups = c.groups || []
    const getLines = (g: any) => (Array.isArray(g.lines) && g.lines.length > 0 ? g.lines : Array.isArray(g.transcript) ? g.transcript : [])
    const collapsibleIndices = showTranscript
      ? groups.map((g: any, i: number) => (getLines(g).length > 0 ? i : -1)).filter((i: number) => i >= 0)
      : []
    const allCollapsed = collapsibleIndices.length > 0 && collapsibleIndices.every((i: number) => !!collapsedGroups[i])
    const toggleGroup = (idx: number) => setCollapsedGroups(prev => ({ ...prev, [idx]: !prev[idx] }))
    const toggleAllGroups = () => {
      if (allCollapsed) {
        setCollapsedGroups({})
      } else {
        const next: Record<number, boolean> = {}
        for (const i of collapsibleIndices) next[i] = true
        setCollapsedGroups(next)
      }
    }

    const DICTATION_STOP = new Set(['that', 'this', 'with', 'from', 'have', 'were', 'they', 'them', 'their', 'what', 'when', 'where', 'which', 'will', 'would', 'into', 'about', 'been', 'also', 'some', 'more', 'very', 'just', 'then', 'than'])
    const renderDictationLine = (en: string, groupIdx: number, lineIdx: number) => {
      const parts = en.split(/([A-Za-z]{4,})/g)
      let wordOrder = 0
      return parts.map((part, pIdx) => {
        if (pIdx % 2 === 1) {
          const lower = part.toLowerCase()
          const isTarget = !DICTATION_STOP.has(lower) && (wordOrder++ % 4 === 1)
          if (isTarget) {
            const key = `${groupIdx}:${lineIdx}:${pIdx}`
            const val = dictationInputs[key] || ''
            const ok = dictationChecked && val.trim().toLowerCase() === lower
            const bad = dictationChecked && val.trim().toLowerCase() !== lower
            return (
              <span key={pIdx} className="dictation-slot" data-mark-skip>
                <input
                  type="text"
                  className={`dictation-blank${ok ? ' ok' : bad ? ' bad' : ''}`}
                  style={{ width: `${Math.max(5, part.length + 1)}ch` }}
                  value={val}
                  placeholder={`${part[0]}${'·'.repeat(Math.max(1, part.length - 1))}`}
                  aria-label="听写填空"
                  onChange={e => setDictationInputs(prev => ({ ...prev, [key]: e.target.value }))}
                />
                {bad && <span className="dictation-ans">{part}</span>}
              </span>
            )
          }
        }
        return <span key={pIdx}>{part}</span>
      })
    }

    return (
      <div className="card material-card">
        <div className="material-head">
          <span className="material-head-title"><Icon name="headphones" size={16}/>听力篇目</span>
          {(collapsibleIndices.length > 0 || onCollapseListening) && (
            <span className="material-head-actions" data-mark-skip>
              {collapsibleIndices.length > 0 && (
                <button
                  type="button"
                  className={`ghost sm${dictationMode ? ' active-pill' : ''}`}
                  onClick={() => { setDictationMode(v => !v); setDictationChecked(false) }}
                  title="将录音原文关键词挖空，配合音频 A-B 循环精听听写"
                >
                  {dictationMode ? '退出听写' : '听写挖空'}
                </button>
              )}
              {collapsibleIndices.length > 1 && (
                <button type="button" className="ghost sm" onClick={toggleAllGroups}>
                  {allCollapsed ? '全部展开' : '全部收起'}
                </button>
              )}
              {onCollapseListening && (
                <button type="button" className="ghost sm" onClick={onCollapseListening} title="折叠左侧听力篇目栏">折叠</button>
              )}
            </span>
          )}
        </div>
        {diagramBlock}
        {dictationMode && showTranscript && (
          <div className="dictation-bar" data-mark-skip>
            <span>精听听写模式：边听边填入缺失实词（支持顶部 A-B 循环复读）</span>
            <span className="dictation-bar-actions">
              <button type="button" className="sm primary" onClick={() => setDictationChecked(true)}>核对听写</button>
              <button type="button" className="sm ghost" onClick={() => { setDictationInputs({}); setDictationChecked(false) }}>清空重听</button>
            </span>
          </div>
        )}
        <p className="hint">{showTranscript ? '交卷后可查看每篇录音原文与中文翻译，点击每段发言旁的 ▶ 可单独播放该段，支持听写挖空与单篇收起；原文框右下角可拖动调节高度。' : '录音原文与逐段精听在交卷后提供。'}</p>
        <div className="listen-groups">
          {groups.map((g: any, i: number) => {
            const lines = getLines(g)
            const hasTranscript = showTranscript && lines.length > 0
            const isCollapsed = !!collapsedGroups[i]
            const groupSpans = lineCueSet?.groups?.[i]
            return (
              <div key={i} className="listen-group">
                <div className="listen-group-head">
                  <span className="listen-group-head-main">
                    <span className="tag info">篇目 {i + 1}</span>
                    <b>{g.title ? g.title : `第 ${g.from}–${g.to} 题`}</b>
                  </span>
                  {hasTranscript && (
                    <button
                      type="button"
                      className="ghost sm listen-group-toggle"
                      data-mark-skip
                      aria-expanded={!isCollapsed}
                      aria-label={isCollapsed ? `展开篇目 ${i + 1} 原文` : `收起篇目 ${i + 1} 原文`}
                      onClick={() => toggleGroup(i)}
                    >
                      <span>{isCollapsed ? '展开' : '收起'}</span>
                      <Icon name="chevron" size={14}/>
                    </button>
                  )}
                </div>
                {hasTranscript && !isCollapsed && (
                  <div className="transcript resizable-transcript" data-mark-index={10 + i}>
                    {lines.map((l: any, j: number) => {
                      const inlineSpan = (typeof l.start === 'number' && typeof l.end === 'number' && l.end > l.start)
                        ? [l.start, l.end] as [number, number]
                        : null
                      const cueSpan = groupSpans?.[j] || null
                      const span = inlineSpan || cueSpan
                      const segKey = `${paperKey || ''}:${i}:${j}`
                      const isActiveSeg = activeLineSegment?.key === segKey
                      const isPlayingLine = isActiveSeg && !!activeLineSegment?.playing
                      const canPlayLine = hasAudio && !!onPlayLineSegment && !!span
                      return (
                        <div key={j} className={`transcript-line${canPlayLine ? ' has-line-play' : ''}${isActiveSeg ? ' is-playing-line' : ''}`}>
                          {canPlayLine && (
                            <span className="line-play-col" data-mark-skip>
                              <button
                                type="button"
                                className={`line-play-btn${isPlayingLine ? ' playing' : ''}`}
                                disabled={disabled}
                                aria-label={isPlayingLine ? '暂停本段' : '只听这一段'}
                                title={isPlayingLine ? '暂停本段' : `只听这一段（${Math.floor(span[0] / 60)}:${String(Math.floor(span[0] % 60)).padStart(2, '0')}–${Math.floor(span[1] / 60)}:${String(Math.floor(span[1] % 60)).padStart(2, '0')}）`}
                                onClick={() => onPlayLineSegment!({ key: segKey, start: span[0], end: span[1], loop: isActiveSeg ? activeLineSegment?.loop : false })}
                              >
                                <Icon name={isPlayingLine ? 'pause' : 'play'} size={12}/>
                              </button>
                              {isActiveSeg && onToggleLineLoop && (
                                <button
                                  type="button"
                                  className={`line-loop-btn${activeLineSegment?.loop ? ' active' : ''}`}
                                  aria-label={activeLineSegment?.loop ? '关闭单段循环' : '循环本段'}
                                  title={activeLineSegment?.loop ? '正在循环本段（点击关闭）' : '循环播放本段'}
                                  onClick={() => onToggleLineLoop(segKey)}
                                >
                                  <Icon name="restart" size={11}/>
                                </button>
                              )}
                            </span>
                          )}
                          <div className="transcript-line-body">
                            <div className="en">
                              {l.speaker && <b>{l.speaker}: </b>}
                              {dictationMode ? renderDictationLine(String(l.en || ''), i, j) : <WordTokens text={l.en}/>}
                            </div>
                            {l.cn && !dictationMode && <div className="cn">{l.cn}</div>}
                          </div>
                        </div>
                      )
                    })}
                  </div>
                )}
              </div>
            )
          })}
        </div>
        {mat.directions && <div className="directions">{mat.directions}</div>}
      </div>
    )
  }

  if (section === 'cloze') {
    const passage: string = c.passage || ''
    const bank = c.word_bank || []
    const parts = passage.split(/(__\(\d+\)__)/)
    return (
      <div className="card material-card">
        <div className="material-head"><Icon name="book" size={16}/>选词填空 · 原文</div>
        {mat.directions && <div className="directions">{mat.directions}</div>}
        <div className="passage">
          {parts.map((p, i) => {
            const m = p.match(/^__\((\d+)\)__$/)
            if (m) {
              const no = Number(m[1])
              const val = wordAnswer[no]
              return (
                <button
                  key={i}
                  className={`blank-slot${selectedBlank === no ? ' active' : ''}${val ? ' has-val' : ''}`}
                  disabled={disabled || (availableBlanks !== undefined && !availableBlanks.includes(no))}
                  onClick={() => onBlankClick(no)}
                  title={`第 ${no} 空${availableBlanks !== undefined && !availableBlanks.includes(no) ? '（未加入本次练习）' : ''}`}
                >
                  {val ? <><small>{no}</small>{val}</> : no}
                </button>
              )
            }
            return <WordTokens key={i} text={p}/>
          })}
        </div>
        <div className="material-head sub">词库 Word Bank</div>
        <div className="word-bank">
          {bank.map((w: any) => (
            <span key={w.key} className={`word${Object.values(wordAnswer).includes(w.key) ? ' used' : ''}`}>
              <span className="k">{w.key}</span><WordTokens text={w.text}/>
            </span>
          ))}
        </div>
        <div className="hint">点击原文空位选中题目，再在右侧点击词库字母作答。已用单词会淡化显示。</div>
      </div>
    )
  }

  if (section === 'matching') {
    const paras = c.paragraphs || []
    return (
      <div className="card material-card">
        <div className="material-head"><Icon name="book" size={16}/>长篇阅读</div>
        {c.title && <h3 className="passage-title">{c.title}</h3>}
        {mat.directions && <div className="directions">{mat.directions}</div>}
        <div className="passage">
          {paras.map((p: any) => (
            <div key={p.label} className="para">
              <span className="p-label">{p.label}</span><WordTokens text={p.text}/>
            </div>
          ))}
        </div>
      </div>
    )
  }

  if (section === 'reading1' || section === 'reading2' || section === 'reading3') {
    const passage: string = c.passage || ''
    const cuts: number[] = (readingParagraphs as Record<string, number[]>)[`${paperKey}:${section}`] || []
    const instructionPattern = /\bQuestions\s+\d+\s+(?:to|and)\s+\d+\s+are\s+based\s+on\s+the\s+following\s+passage\.?/gi
    const instruction = passage.match(instructionPattern)?.[0]
    // Cut on source offsets first; custom packs without offsets split naturally on blank lines.
    const paragraphs = cuts.length > 0
      ? [0, ...cuts, passage.length].slice(0, -1).map((start, i) => passage.slice(start, [...cuts, passage.length][i]).replace(instructionPattern, ' ').trim()).filter(Boolean)
      : passage.replace(instructionPattern, ' ').split(/\n\s*\n/).map(s => s.trim()).filter(Boolean)
    const passageLabel = section === 'reading1' ? 'Passage 1' : section === 'reading2' ? 'Passage 2' : 'Passage 3'
    return (
      <div className="card material-card">
        <div className="material-head"><Icon name="book" size={16}/>阅读 · {passageLabel}</div>
        {c.title && <h3 className="passage-title">{c.title}</h3>}
        {diagramBlock}
        {mat.directions && <div className="directions">{mat.directions}</div>}
        {instruction && <div className="reading-instruction">{instruction}</div>}
        <div className={`passage${showReadingTranslation ? ' bilingual-passage' : ''}`} id="reading-passage">
          {paragraphs.map((p: string, i: number) => <div className="reading-paragraph-pair" key={i}>
            <p className="reading-paragraph"><WordTokens text={p}/></p>
            {showReadingTranslation && readingTranslation[i] && <div className="reading-paragraph-cn" lang="zh-CN" data-mark-skip data-mark-index={600 + readingTranslation[i].number}>
              <PdfProse text={readingTranslation[i].text}/>
            </div>}
          </div>)}
        </div>
        {c.passage2 && (
          <>
            <div className="sec-divider">Passage Two</div>
            <div className="passage"><WordTokens text={c.passage2}/></div>
          </>
        )}
      </div>
    )
  }

  if (section === 'writing' || section === 'translation') {
    return (
      <div className="card material-card">
        <div className="material-head"><Icon name={section === 'writing' ? 'note' : 'text'} size={16}/>{section === 'writing' ? '写作题目' : '翻译题目'}</div>
        <div data-mark-index={50}><SubjectivePrompt section={section} text={c.prompt}/></div>
      </div>
    )
  }

  return <div className="card material-card muted">未知题型材料。</div>
}
