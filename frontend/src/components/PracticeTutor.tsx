import { useEffect, useRef, useState } from 'react'
import type { Exam } from '../exam'
import { CacheInfo, ModelNotice, callCoach, newThread, useModel, type Usage } from './CoachTools'
import Icon from './Icon'
import { useDict } from '../dictContext'

export type Scope = 'current' | 'wrong'
type Question = {uid: string; section_cn: string; q_no: number; paper_key: string; stem?: string}
type Detail = {kind: string; verdict?: string; answer?: string; choice?: string}
type Reply = {
  items: {uid: string; quote: string; why: string; origin: string}[]
  answer: string; practice: string; next_offset: number | null; usage?: Usage
}
type Message = {question: string; reply: Reply; offline: boolean}
type Props = {
  sid: number; exam: Exam; questions: Question[]; detail: Record<string,Detail>
  current?: Question; scope: Scope | null; change: (scope: Scope | null) => void
  jump: (q: Question) => void
}

export default function PracticeTutor({sid, exam, questions, detail, current, scope, change, jump}: Props) {
  const [history, save] = useState<Record<string,Message[]>>({})
  const [draft, write] = useState('')
  const [busy, wait] = useState(false)
  const [error, warn] = useState('')
  const [offset, page] = useState(0)
  const [thread, renew] = useState(newThread)
  const model = useModel()
  const {open: dictOpen, setOpen: dict} = useDict()
  const log = useRef<HTMLDivElement>(null)
  const input = useRef<HTMLTextAreaElement>(null)
  const objective = questions.filter(q => detail[q.uid]?.kind === 'objective')
  const wrong = objective.filter(q => detail[q.uid].verdict === 'wrong')
  const selected = current && detail[current.uid]?.kind === 'objective' ? current : wrong[0] || objective[0]
  const single = scope === 'current'
  const key = single ? selected?.uid || '' : 'wrong-' + offset
  const messages = history[key] || []
  const last = messages[messages.length - 1]?.reply
  const entry = selected && detail[selected.uid]
  const choice = (uid: string) => '我选 ' + (detail[uid]?.choice || '未答') + '　答案 ' + (detail[uid]?.answer || '缺失')
  const title = (q: Question) => q.section_cn + ' · 第 ' + q.q_no + ' 题'

  useEffect(() => {
    renew(newThread())
    save({})
  }, [model])
  useEffect(() => { if (dictOpen && scope) change(null) }, [dictOpen, scope, change])
  useEffect(() => {
    if (!scope) return
    const escape = (e: KeyboardEvent) => { if (e.key === 'Escape' && !error) change(null) }
    window.addEventListener('keydown', escape)
    return () => window.removeEventListener('keydown', escape)
  }, [scope, error, change])
  useEffect(() => {
    if (log.current) log.current.scrollTop = log.current.scrollHeight
  }, [scope, key, last, busy])
  useEffect(() => { write('') }, [key])
  if (!scope || !selected) return null

  async function send(goal: string, target: Scope, offline = false, clear = false) {
    if (busy || !goal.trim() || !selected) return
    const all = target === 'wrong'
    const channel = all ? 'wrong-' + offset : selected.uid
    const online = clear ? !!history[channel]?.some(m => !m.offline) : !offline
    wait(true)
    change(target)
    try {
      const reply = await callCoach<Reply>('tutor', {sid, exam, thread, scope:target, goal:goal.trim(),
        offset:all ? offset : 0, uid:all ? undefined : selected.uid, clear}, online)
      save(prev => ({...prev, [channel]: clear ? [] :
        [...(prev[channel] || []), {question:goal, reply, offline}].slice(-8)}))
      write('')
    } catch (e) { warn(e instanceof Error ? e.message : '请求失败，请重试。') }
    finally { wait(false) }
  }
  const more = !single && offset + 4 < wrong.length
  return <aside className="tutor-panel" role="complementary" aria-label="智能助手" data-mark-skip>
    <header className="tutor-head">
      <div className="tutor-logo"><Icon name="sparkle" size={21}/></div>
      <div><b>智能助手</b><small>{model.model || '交卷复盘'}</small></div>
      <button className="ghost sm" onClick={() => { change(null); dict(true) }}><Icon name="book" size={16}/>查词</button>
      <button className="ghost sm" aria-label="关闭智能助手" onClick={() => change(null)}><Icon name="close" size={18}/></button>
    </header>
    <div className="tutor-context">
      <div className="tutor-tabs" role="group" aria-label="答疑范围">
        <button aria-pressed={single} onClick={() => change('current')}>当前题</button>
        <button aria-pressed={!single} disabled={!wrong.length} onClick={() => change('wrong')}>本卷错题 · {wrong.length}</button>
      </div>
      {single ? <>
        <select aria-label="答疑题目" value={selected.uid} onChange={e => {
          const q = objective.find(q => q.uid === e.target.value)
          if (q) jump(q)
        }}>{objective.map(q => <option key={q.uid} value={q.uid}>{title(q)} · {q.paper_key}</option>)}</select>
        <div className="tutor-verdict"><span className={entry?.verdict === 'wrong' ? 'bad-text' : ''}>{choice(selected.uid)}</span>
          <button className="text-button" onClick={() => { jump(selected); change(null) }}>定位原题 <Icon name="arrow" size={13}/></button></div>
      </> : <div className="tutor-verdict">
        <span>全部统计 · 详析第 {offset+1}–{Math.min(offset+4,wrong.length)} 道</span>
        <div><button className="text-button" disabled={!offset || busy} onClick={() => page(offset - 4)}>上一组</button>
          <button className="text-button" disabled={!more || busy} onClick={() => page(offset + 4)}>下一组</button></div>
      </div>}
    </div>
    <div className="tutor-log" ref={log} aria-live="polite">
      {!messages.length && !busy && <div className="tutor-start">
        <h3>{single ? '从哪一步开始看？' : '一起复盘这份练习'}</h3>
        <p>{single ? selected.stem || '根据本题材料、选项和题库解析，定位作答依据。' :
          '只统计交卷时判错的客观题。分组看原文和干扰项，点击题号可回到原题。'}</p>
        {(single ? [entry?.verdict === 'wrong' ? '我这题为什么错了？' : '这道题应该怎么分析？', '原文哪一句是关键证据？', '怎么排除干扰项？'] :
          ['分析我做错的题目', '这组错题有哪些共同点？']).map(goal =>
          <button className="sm" key={goal} onClick={() => send(goal,scope)}><Icon name="sparkle" size={14}/>{goal}</button>)}
        <button className="sm" onClick={() => send('查看题库解析',scope,true)}>仅看本地解析</button>
      </div>}
      {messages.map(({question,reply,offline},i) => <article key={i}>
        <div className="tutor-me">{question}</div>
        <div className="tutor-label"><Icon name={offline ? 'book' : 'sparkle'} size={15}/>{offline ? '本地题库' : '智能助手'}</div>
        <p>{reply.answer}</p>
        {reply.items.map(item => {
          const q = objective.find(x => x.uid === item.uid)
          return q && <div key={q.uid} className="tutor-finding">
            <button className="text-button" onClick={() => { jump(q); change(null) }}>{title(q)} <Icon name="arrow" size={13}/></button>
            <small>{choice(q.uid)}</small>
            {item.quote && <blockquote><small>{item.origin}依据</small>{item.quote}</blockquote>}
            {!offline && !item.quote && <small>{item.origin}</small>}
            <p>{item.why}</p>
          </div>
        })}
        <div className="feedback-next"><b>试一试</b>　{reply.practice}</div>
        <CacheInfo usage={reply.usage}/>
      </article>)}
      {busy && <p role="status">正在核对交卷记录与题目依据…</p>}
    </div>
    <form onSubmit={e => {
      e.preventDefault()
      const all = wrong.length && /错题|错的题|错了哪些|做错的|本卷|整卷/.test(draft) && !/这(一)?[道个]?题/.test(draft)
      void send(draft,all ? 'wrong' : scope)
    }}>
      <div className="tutor-input">
        <textarea rows={2} maxLength={600} ref={input} aria-label="向智能助手提问" placeholder={last ? '继续追问…' : '输入问题，或点击上方问题…'}
          value={draft} disabled={busy} onChange={e => write(e.target.value)}
          onKeyDown={e => { if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) {
            e.preventDefault()
            if (draft.trim()) e.currentTarget.form?.requestSubmit()
          } }}/>
        <div><button type="button" className="ghost sm" disabled={busy} onClick={() => warn('在此配置或修改当前窗口使用的模型。')}>模型设置</button>
          {messages.length > 0 && <button type="button" className="ghost sm" disabled={busy} onClick={() => send('清除',scope,false,true)}>清空</button>}
          <button className="primary sm" disabled={busy || !draft.trim()}>发送 <Icon name="arrow" size={14}/></button></div>
      </div>
      <small>AI 提问会发送所选题目、材料、作答、解析与本组对话。复盘含错题统计，可能计费。</small>
    </form>
    {error && <ModelNotice editing={error.startsWith('在此配置')} message={error} close={() => { warn(''); input.current?.focus() }}/>}
  </aside>
}
