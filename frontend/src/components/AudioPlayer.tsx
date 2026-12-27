import React, { forwardRef, useEffect, useImperativeHandle, useLayoutEffect, useRef, useState } from 'react'
import Icon from './Icon'
import { mobile, native } from '../mobile/platform'

// WebView media decoders may bypass custom URL handlers for byte-range reads.
// Open one verified local track as a seekable blob and release it on navigation.
async function readLocalTrack(src: string) {
  if (location.protocol !== 'cet:') {
    const response = await fetch(src)
    if (!response.ok) throw new Error('无法读取听力')
    return response.blob()
  }
  const id = src.split('/').pop()!.split('.')[0]
  const chunks: BlobPart[] = []
  let offset = 0
  while (true) {
    const chunk = await native('audioChunk', {id,offset})
    if (!chunk) break
    const bytes = Uint8Array.from(atob(chunk), c => c.charCodeAt(0))
    chunks.push(bytes)
    offset += bytes.length
  }
  return new Blob(chunks, {type:'audio/mp4'})
}

export type ListeningCue = { number: number; from: number; to: number; start: number; estimated?: boolean }
export type ListeningCueSet = { duration: number; cues: ListeningCue[] }
export type ListeningLineCueSet = { duration: number; groups: (([number, number] | null)[])[] }
export type AudioSegmentRequest = { key: string; start: number; end: number; loop?: boolean }
export type ActiveAudioSegment = { key: string; start: number; end: number; playing: boolean; loop: boolean }
export type AudioPlayerHandle = {
  playSegment: (seg: AudioSegmentRequest) => void
  toggleSegmentLoop: (key: string) => void
  stopSegment: () => void
}

/** 听力播放器：播放/暂停/继续、拖动进度、音量、倍速、A-B 循环与单段精听播放；位置由外部恢复与保存。 */
const AudioPlayer = forwardRef<AudioPlayerHandle, {
  src: string | null
  startPos: number
  onPos: (pos: number, updateUi?: boolean) => void
  hasAudio: boolean
  paused?: boolean
  cueSet?: ListeningCueSet
  noAudioEdition?: boolean
  onSegmentChange?: (seg: ActiveAudioSegment | null) => void
}>(function AudioPlayer({
  src, startPos, onPos, hasAudio, paused = false, cueSet, noAudioEdition = false, onSegmentChange,
}, fwdRef) {
  const ref = useRef<HTMLAudioElement | null>(null)
  const [playing, setPlaying] = useState(false)
  const [cur, setCur] = useState(0)
  const [dur, setDur] = useState(0)
  const [vol, setVol] = useState(1)
  const [rate, setRate] = useState(1)
  const [loopA, setLoopA] = useState<number | null>(null)
  const [loopB, setLoopB] = useState<number | null>(null)
  const [segment, setSegment] = useState<AudioSegmentRequest | null>(null)
  const segmentRef = useRef<AudioSegmentRequest | null>(null)
  segmentRef.current = segment
  const onSegmentChangeRef = useRef(onSegmentChange)
  onSegmentChangeRef.current = onSegmentChange
  const restored = useRef(false)
  const restorePosition = useRef(startPos)
  const onPosRef = useRef(onPos)
  onPosRef.current = onPos
  const [error, setError] = useState('')
  const [local, setLocal] = useState<{src:string; url:string}>()
  const source = mobile ? (local && local.src === src ? local.url : undefined) : src
  useEffect(() => {
    if (!mobile || !src) return
    let live = true
    let url = ''
    readLocalTrack(src).then(blob => {
      if (!live) return
      url = URL.createObjectURL(blob)
      setLocal({src,url})
    }).catch(() => { if (live) setError('无法读取本地音频，请在听力下载中重新下载。') })
    return () => { live = false; if (url) URL.revokeObjectURL(url) }
  }, [src])

  useLayoutEffect(() => {
    const a = ref.current
    if (!a) return
    restored.current = false
    restorePosition.current = startPos
    setCur(0)
    setDur(0)
    setPlaying(false)
    setLoopA(null)
    setLoopB(null)
    setSegment(null)
    setError('')
    const report = () => {
      if (restored.current && Number.isFinite(a.currentTime)) onPosRef.current(a.currentTime, false)
    }
    // Publish before the parent's leave-page beacon, including when metadata is
    // loaded and the user changes sections between the five-second saves.
    window.addEventListener('beforeunload', report, true)
    window.addEventListener('pagehide', report, true)
    document.addEventListener('visibilitychange', report, true)
    return () => {
      report()
      a.pause()
      window.removeEventListener('beforeunload', report, true)
      window.removeEventListener('pagehide', report, true)
      document.removeEventListener('visibilitychange', report, true)
    }
  }, [src])

  useEffect(() => {
    onSegmentChangeRef.current?.(segment ? {
      key: segment.key,
      start: segment.start,
      end: segment.end,
      playing,
      loop: !!segment.loop,
    } : null)
  }, [segment, playing])

  useEffect(() => { if (paused) ref.current?.pause() }, [paused])

  useImperativeHandle(fwdRef, () => ({
    playSegment(next: AudioSegmentRequest) {
      const a = ref.current
      if (!a || paused) return
      const curSeg = segmentRef.current
      if (curSeg && curSeg.key === next.key && !a.paused) {
        a.pause()
        setSegment(null)
        return
      }
      setLoopA(null)
      setLoopB(null)
      const clampedStart = Math.max(0, next.start)
      const clampedEnd = Math.max(clampedStart + 0.2, next.end)
      const seg: AudioSegmentRequest = { ...next, start: clampedStart, end: clampedEnd, loop: !!next.loop }
      segmentRef.current = seg
      setSegment(seg)
      const startPlay = () => {
        try {
          a.currentTime = clampedStart
          setCur(clampedStart)
          restored.current = true
          a.play().then(() => setError('')).catch(() => setError('音频暂时无法播放，请检查文件是否存在，或重试播放。'))
        } catch {
          setError('音频暂时无法播放，请检查文件是否存在，或重试播放。')
        }
      }
      if (a.readyState >= 1) {
        startPlay()
      } else {
        a.addEventListener('loadedmetadata', startPlay, { once: true })
        a.load()
      }
    },
    toggleSegmentLoop(key: string) {
      setSegment(prev => (prev && prev.key === key ? { ...prev, loop: !prev.loop } : prev))
    },
    stopSegment() {
      const a = ref.current
      if (a && !a.paused) a.pause()
      segmentRef.current = null
      setSegment(null)
    },
  }), [paused])

  useEffect(() => {
    const id = setInterval(() => {
      const a = ref.current
      if (a && !a.paused) onPosRef.current(a.currentTime)
    }, 5000)
    return () => clearInterval(id)
  }, [])

  if (!hasAudio || !src) {
    return (
      <div className="audio-bar no-audio-bar">
        <span className="no-audio"><Icon name="alert" size={17}/>{noAudioEdition ? '当前为无听力音频版，题目、录音原文和解析仍可使用。可在听力下载页管理音频。' : '本套次缺少听力音频文件，无法播放（听力题仍可练习）'}</span>
      </div>
    )
  }

  async function toggle() {
    const a = ref.current
    if (!a || paused) return
    setSegment(null)
    try {
      if (a.paused) {
        if (a.error) { restorePosition.current = cur || startPos; restored.current = false; a.load() }
        await a.play()
        setError('')
      } else { a.pause(); onPos(a.currentTime) }
    } catch { setError('音频暂时无法播放，请检查文件是否存在，或重试播放。') }
  }

  function fmt(s: number) {
    if (!isFinite(s)) return '--:--'
    const m = Math.floor(s / 60), ss = Math.floor(s % 60)
    return `${m}:${String(ss).padStart(2, '0')}`
  }
  const visibleCues = cueSet && dur > 0 && Math.abs(cueSet.duration - dur) < 1
    ? cueSet.cues.filter(cue => Number.isFinite(cue.start) && cue.start >= 0 && cue.start < dur)
    : []

  const loopActive = loopA !== null && loopB !== null && loopB > loopA + 0.3

  function seekDelta(delta: number) {
    const a = ref.current
    if (!a || !dur || paused) return
    setSegment(null)
    const next = Math.max(0, Math.min(dur, a.currentTime + delta))
    a.currentTime = next
    setCur(next)
    onPos(next)
  }

  function toggleAbLoop() {
    if (!dur || paused) return
    if (loopA === null) {
      setLoopA(cur)
      setLoopB(null)
    } else if (loopB === null) {
      if (cur > loopA + 0.3) {
        setLoopB(cur)
        if (ref.current) {
          ref.current.currentTime = loopA
          setCur(loopA)
        }
      } else {
        // User clicked before moving past A; reset A to current point.
        setLoopA(cur)
      }
    } else {
      setLoopA(null)
      setLoopB(null)
    }
  }

  return (
    <div className="audio-bar">
      <audio
        ref={ref}
        src={source || undefined}
        preload="metadata"
        onError={() => setError('音频加载失败，请检查本地音频文件。')}
        onPlay={() => setPlaying(true)}
        onPause={e => { setPlaying(false); if (restored.current) onPosRef.current(e.currentTarget.currentTime) }}
        onTimeUpdate={e => {
          const a = e.currentTarget
          const seg = segmentRef.current
          if (seg && a.currentTime >= seg.end) {
            if (seg.loop) {
              a.currentTime = seg.start
              setCur(seg.start)
              return
            }
            a.pause()
            a.currentTime = seg.end
            setCur(seg.end)
            segmentRef.current = null
            setSegment(null)
            return
          }
          if (loopA !== null && loopB !== null && loopB > loopA + 0.3 && a.currentTime >= loopB) {
            a.currentTime = loopA
            setCur(loopA)
            return
          }
          setCur(a.currentTime)
          if (restored.current) onPosRef.current(a.currentTime, false)
        }}
        onLoadedMetadata={() => {
          const a = ref.current!
          setDur(Number.isFinite(a.duration) ? a.duration : 0)
          a.volume = vol
          a.playbackRate = rate
          if (!restored.current && Number.isFinite(a.duration)) {
            a.currentTime = Math.max(0, Math.min(restorePosition.current, a.duration))
            restored.current = true
            setCur(a.currentTime)
            onPosRef.current(a.currentTime)
          }
        }}
        onEnded={e => { setPlaying(false); setSegment(null); onPosRef.current(e.currentTarget.currentTime) }}
      />
      <button className={`play${playing ? ' playing' : ''}`} disabled={paused || !source} onClick={toggle} aria-label={playing ? '暂停' : '播放'}><Icon name={playing ? 'pause' : 'play'} size={18}/></button>
      <div className="audio-main">
        <div className="audio-caption">
          <span>
            <Icon name="headphones" size={15}/>听力音频
            {visibleCues.length > 0 && !segment && <small className="audio-cue-hint">点击水滴跳转篇目</small>}
            {segment && <small className="audio-ab-badge">{segment.loop ? '单段循环' : '单段播放'} {fmt(segment.start)}–{fmt(segment.end)}</small>}
            {!segment && loopActive && <small className="audio-ab-badge">A-B 循环 {fmt(loopA!)}–{fmt(loopB!)}</small>}
          </span>
          <span className="audio-time">{fmt(cur)} <i>/</i> {fmt(dur)}</span>
        </div>
        <div className={`audio-progress-track${visibleCues.length ? ' has-cues' : ''}`}>
          {(segment || loopActive) && dur > 0 && (
            <span
              className="audio-ab-range"
              aria-hidden="true"
              style={{
                left: `${((segment ? segment.start : loopA!) / dur) * 100}%`,
                width: `${Math.max(0.8, (((segment ? segment.end : loopB!) - (segment ? segment.start : loopA!)) / dur) * 100)}%`,
              }}
            />
          )}
          <input
            className="audio-progress"
            aria-label="听力播放进度"
            type="range" min={0} max={dur || 0} step={0.5} value={cur}
            disabled={paused || !dur}
            style={{ '--fill': `${dur ? (cur / dur) * 100 : 0}%` } as React.CSSProperties}
            onChange={(e) => {
              const v = Number(e.target.value)
              setSegment(null)
              setCur(v)
              if (ref.current) ref.current.currentTime = v
              onPos(v)
            }}
          />
          {visibleCues.map((cue, index) => {
            const label = `篇目 ${cue.number} · 第 ${cue.from}–${cue.to} 题 · ${cue.estimated ? '约 ' : ''}${fmt(cue.start)}${cue.estimated ? '（语音识别估计，可能有少量偏差）' : ''}`
            // Keep neighboring hit areas disjoint even when markers are close together on a phone.
            const gap = Math.min(cue.start - (visibleCues[index - 1]?.start ?? cue.start - dur),
              (visibleCues[index + 1]?.start ?? cue.start + dur) - cue.start)
            return <button key={`${cue.from}-${cue.to}`} type="button" className="audio-cue"
              style={{ left: `calc(${100 * cue.start / dur}% + ${8 - 16 * cue.start / dur}px)`,
                width: `min(30px, calc(${100 * gap / dur}% - ${16 * gap / dur}px))` }}
              title={label} aria-label={`跳转到${label}`} disabled={paused}
              onClick={() => {
                if (!ref.current) return
                setSegment(null)
                ref.current.currentTime = cue.start
                setCur(cue.start)
                onPos(cue.start)
              }}><svg viewBox="0 0 18 20" aria-hidden="true" focusable="false"><path d="M9 1.5C7.7 4.6 3 7.6 3 12a6 6 0 0 0 12 0c0-4.4-4.7-7.4-6-10.5Z"/></svg></button>
          })}
        </div>
      </div>
      <div className="audio-intensive-controls" role="group" aria-label="精听控制">
        <button type="button" className="ghost sm audio-step-btn" disabled={paused || !dur} title="后退 5 秒" onClick={() => seekDelta(-5)}>-5s</button>
        <button type="button" className="ghost sm audio-step-btn" disabled={paused || !dur} title="前进 5 秒" onClick={() => seekDelta(5)}>+5s</button>
        <button
          type="button"
          className={`ghost sm audio-ab-btn${loopA !== null ? ' active' : ''}`}
          disabled={paused || !dur}
          title={loopA === null ? '点击设定 A 点，再点设定 B 点开启单句循环复读' : loopB === null ? '已设 A 点，点击设定 B 点开始循环' : '点击取消 A-B 循环'}
          onClick={() => { setSegment(null); toggleAbLoop() }}
        >
          {loopA === null ? 'A-B 循环' : loopB === null ? `A:${fmt(loopA)} → 设B` : '取消循环'}
        </button>
      </div>
      <label className="audio-volume" title="音量"><Icon name="volume" size={17}/><span className="visually-hidden">音量</span><input type="range" min={0} max={1} step={0.05} value={vol}
        style={{ '--fill': `${vol * 100}%` } as React.CSSProperties}
        onChange={(e) => { const v = Number(e.target.value); setVol(v); if (ref.current) ref.current.volume = v }} /></label>
      <label className="audio-rate" title="倍速"><span className="visually-hidden">倍速</span>
        <select value={rate} onChange={(e) => {
          const v = Number(e.target.value); setRate(v)
          if (ref.current) ref.current.playbackRate = v
        }}>
          {[0.5, 0.75, 1, 1.25, 1.5, 2].map((r) => <option key={r} value={r}>{r}×</option>)}
        </select>
      </label>
      {error && <div className="audio-error" role="alert">{error}</div>}
    </div>
  )
})

export default AudioPlayer
