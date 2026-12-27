import { useEffect, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { createRedo, historyList } from '../api'
import { EXAMS, paperTitle, readExam, type Exam } from '../exam'
import Icon from '../components/Icon'
import { CacheInfo, callCoach, Grader, ModelSettings, useJob, type Usage } from '../components/CoachTools'

type Item = { uid: string; paper_key: string; title: string; q_no: number; label: string; errors: number; marks: number }
type Selection = { usage?: Usage; items: Item[]; minutes: number; trace: string[]; tip: string; source: string }
type Schedule = { usage?: Usage; blocks: { minutes: number; action: string }[] }
type Deck = { cards: { word: string; phonetic: string; meanings: string[]; due: boolean; marked: number }[]; pending: number }
const tabs = [
  ['recommend', '练习推荐', 'target'], ['words', '单词记忆', 'book'], ['plan', '学习规划', 'calendar'],
  ['essay', '作文批改', 'note'], ['translation', '翻译批改', 'text'],
] as const
type Mode = typeof tabs[number][0]
export default function Coach() {
  const nav = useNavigate()
  const [sampleId, sample] = useState<number>()
  useEffect(() => {
    if (window.cetPreview) historyList().then(({history}) => {
      const row = history.find((h: any) => h.paper_key === '2026-06-1' && h.id === 1 && h.practice_score)
      if (row) sample(row.id)
    }).catch(() => {})
  }, [])
  const [exam, setExam] = useState<Exam>(readExam)
  const [mode, choose] = useState<Mode>('recommend')
  return <div className="coach">
    <header className="page-heading coach-head">
      <div><span className="eyebrow"><Icon name="sparkle" size={15}/> Personal study coach</span>
        <h1>学习教练</h1><p>{window.cetPreview ? '本地预览 · 示例错题与标记均为模拟数据，不连接你的正式题库。' : '选一个目标，从今天能做的一小步开始。'}</p></div>
      <select aria-label="教练考试类型" value={exam} onChange={e => setExam(e.target.value as Exam)}>
        {EXAMS.map(x => <option key={x.value} value={x.value}>{x.name}</option>)}</select>
    </header>
    {sampleId && <div className="card tutor-demo">
      <div><b>体验交卷复盘</b><p>模拟答卷 · 第 46 题错因、整卷练习分和两份批注</p></div>
      <button className="primary" onClick={() => nav('/practice/' + sampleId)}>查看示例卷 <Icon name="arrow" size={16}/></button>
    </div>}
    <div className="coach-tabs" role="group" aria-label="学习任务">{tabs.map(([key, label, icon]) =>
      <button key={key} aria-pressed={key === mode} onClick={() => choose(key)}><Icon name={icon} size={18}/>{label}</button>)}</div>
    <div key={exam + mode} className="card coach-paper">
      {mode === 'words' ? <Words exam={exam}/> : mode === 'essay' || mode === 'translation' ?
        (exam === 'cet4' || exam === 'cet6' ? <Grader exam={exam} kind={mode}/> : <p>批改按四六级大纲定档，请先选择英语四级或六级。</p>) : <Session exam={exam} planning={mode === 'plan'}/>}
    </div>
    <p className="coach-note"><Icon name="shield" size={16}/>默认离线。推荐只向模型发送目标和汇总。交卷后，可在题卡旁打开智能助手逐题复盘。</p>
  </div>
}

function Session({ exam, planning }: { exam: Exam; planning: boolean }) {
  const [minutes, time] = useState(20), [count, limit] = useState(5)
  const [source, from] = useState('wrong'), [focus, filter] = useState('all')
  const [goal, type] = useState(''), [online, connect] = useState(false)
  const job = useJob<Selection | Schedule>()
  const kind = planning ? 'plan' : 'recommend'
  const [thread, changeThread] = useState(() => crypto.randomUUID())
  const [turns, update] = useState<{ question: string; answer: string; usage?: Usage }[]>([])
  const [follow, ask] = useState('')
  const [waiting, wait] = useState(false)
  const fresh = () => { update([]); changeThread(crypto.randomUUID()); ask(''); reset() }
  async function respond(clear = false) {
    wait(true); fail('')
    try {
      if (clear) {
        await callCoach('forget', { kind, exam, thread }, true)
        fresh()
      } else {
        const r = await callCoach<{ tip: string; usage: Usage }>('follow', { kind, exam, thread, goal: follow }, true)
        update(prev => [...prev.slice(-7), { question: follow, answer: r.tip, usage: r.usage }])
        ask('')
      }
    } catch(e) { fail(e instanceof Error ? e.message : '请求失败') }
    finally { wait(false) }
  }
  const [starting, start] = useState(false), [error, fail] = useState('')
  const nav = useNavigate()
  const reset = () => { job.reset(); fail('') }
  const choice = job.result && 'items' in job.result ? job.result : null
  const schedule = job.result && 'blocks' in job.result ? job.result : null
  async function practice() {
    if (starting || !choice?.items.length) return
    start(true); fail('')
    try {
      const r = await createRedo(choice.items.map(i => i.uid))
      nav('/practice/' + r.session_id)
    } catch (e) { fail(String(e)); start(false) }
  }
  return <>
    <fieldset className="coach-group" disabled={job.busy || waiting || starting}>
      <div className="coach-intro">
        <span className="coach-kicker"><Icon name={planning ? 'clock' : 'layers'} size={16}/>{planning ? '安排一次学习' : '按需组卷'}</span>
        <h2>{planning ? '今天想攻克什么？' : '今天想练什么？'}</h2>
        <p>{planning ? '告诉我目标和可用时间，我会分配每一步的分钟数。' : '先预览推荐和理由，确认后再创建练习。'}</p>
        <div className="coach-art" aria-hidden="true"><i/><i/><i><Icon name={planning ? 'calendar' : 'target'} size={46}/></i></div>
      </div>
      <textarea aria-label="学习目标" rows={2} value={goal} maxLength={280} placeholder={planning ? '例如，明天要考试，今天想集中练翻译。' : '例如，优先推荐 3 道反复做错的阅读题。'}
        onChange={e => { reset(); type(e.target.value) }}/>
      <div className="coach-row coach-examples">{(planning ? ['听力精听', '作文论证', '翻译查漏', '单词记忆'] :
        ['反复错的阅读题', '最近错的听力题', '优先有标记的材料']).map(x => <button key={x} className="sm" onClick={() => { reset(); type(x); filter('all'); from('wrong') }}>{x}</button>)}</div>
      <div className="coach-fields">
        {!planning && <label>选题范围<select value={source} onChange={e => { reset(); from(e.target.value); type('') }}>
          <option value="wrong">未掌握的错题</option><option value="bank">从题库抽题</option></select></label>}
        {!planning && <label>题型<select value={focus} onChange={e => { reset(); filter(e.target.value) }}>
          <option value="all">根据目标选择</option><option value="reading">仔细阅读</option><option value="listening">听力</option>
          <option value="cloze">选词 / 完形</option><option value="matching">长篇匹配</option></select></label>}
        <label>可用时间<select value={minutes} onChange={e => { reset(); time(Number(e.target.value)) }}>
          {[5, 10, 15, 20, 30, 45, 60, 90].map(x => <option key={x} value={x}>{x} 分钟</option>)}</select></label>
        {!planning && <label>数量上限<select value={count} onChange={e => { reset(); limit(Number(e.target.value)) }}>
          {[1, 3, 5, 8, 10, 15, 20].map(x => <option value={x} key={x}>{x} 道</option>)}</select></label>}
      </div>
      <label className="coach-switch"><input type="checkbox" checked={online} onChange={e => { reset(); connect(e.target.checked) }}/>使用 AI {planning ? '细化计划' : '理解目标并提供建议'}</label>
      {online ? <><ModelSettings onChange={fresh}/><p className="muted small">将向所填接口发送本会话上下文、目标、考试与时间{!planning && '，以及题型和反复做错数量的汇总（最多两次请求）'}，可能产生费用。</p></> :
        <p className="muted small">离线规则支持题型关键词{planning ? '，按目标分配时间。' : '、题数及排序偏好。阅读按每题 3 分钟估算，其余按 2 分钟。'}</p>}
      <div className="coach-row"><button className="primary big" onClick={() => {
        fail('')
        const params = { exam, minutes, goal, thread: online ? thread : undefined }
        job.run(async () => {
          const r = planning ? await callCoach<Schedule>('plan', params, online) :
            await callCoach<Selection>('recommend', { ...params, source, focus, count }, online)
          if (online) {
            const answer = 'items' in r ? r.tip || '无符合条件的题' :
              r.blocks.map(x => x.minutes + ' 分钟 · ' + x.action).join(' / ')
            update(prev => [...prev.slice(-7), { question: goal || (planning ? '生成计划' : '推荐练习'), answer, usage: r.usage }])
          }
          return r
        })
      }}>{job.busy ? '正在整理…' : planning ? '制定学习计划' : '推荐练习'}<Icon name="arrow" size={17}/></button>
      {job.result && <button className="ghost" onClick={reset}>清除结果</button>}</div>
    </fieldset>
    {online && turns.length > 0 && <section className="coach-result coach-dialog">
      <div className="coach-row"><h3>本次对话</h3>
        <button className="sm" disabled={waiting || job.busy} onClick={() => respond(true)}>清空会话</button></div>
      <p className="small muted">追问只参考上下文，不再查题。要换题或调整计划，请在上方输入新要求并重新生成。最多保留 8 轮，达到上限后保留最近 4 轮继续。闲置 30 分钟或切换任务后另开对话。</p>
      <div className="coach-history" aria-live="polite">{turns.map((turn,i) =>
        <div key={i}><b>我 · {turn.question}</b><div>{turn.answer}</div><CacheInfo usage={turn.usage}/></div>)}</div>
      <form className="coach-row" onSubmit={e => { e.preventDefault(); if (!waiting && !job.busy && follow.trim()) respond() }}>
        <input value={follow} aria-label="继续追问" maxLength={280} onChange={e => ask(e.target.value)}
          disabled={waiting || job.busy} placeholder={planning ? '为什么这样安排时间？' : '刚才这组题先做哪一步？'}/>
        <button className="primary" disabled={waiting || job.busy || !follow.trim()}>{waiting ? '回答中…' : '继续追问'}</button>
      </form>
    </section>}
    {(job.error || error) && <p role="alert">{job.error || error}</p>}
    {schedule && <section className="coach-result" aria-live="polite">
      <h3>{minutes} 分钟学习计划</h3>{schedule.blocks.map((b,i) =>
        <label className="coach-task" key={i}><input type="checkbox"/><b>{b.minutes} 分钟</b><span>{b.action}</span></label>)}</section>}
    {choice && <section className="coach-result" aria-live="polite">
      {choice.items.length === 0 ? <><h3>没有符合条件的{source === 'wrong' ? '未掌握错题' : '题目'}</h3>
        <p>试试放宽题型限制{source === 'wrong' && '，或切换到「从题库抽题」'}。没有为你创建练习。</p>
        <button onClick={() => { reset(); filter('all'); type(''); from('bank') }}>切换到完整题库</button></> :
        <><h3>推荐 {choice.items.length} 道 · 约 {choice.minutes} 分钟</h3><p>{choice.tip}</p>
        {choice.items.map(x => <div key={x.uid} className="coach-item"><span>{paperTitle(x)} · {x.label} · 第 {x.q_no} 题</span>
          <b>{source === 'wrong' ? '错 ' + x.errors + ' 次' + (x.marks ? ' · 同卷同题型 ' + x.marks + ' 处标记' : '') : '题库抽样'}</b></div>)}
        <button className="primary" onClick={practice} disabled={starting || waiting}>{starting ? '创建中…' : '确认并开始练习'}</button></>}
      <div className="small muted coach-trace">{choice.trace.join(' → ')}</div>
    </section>}
  </>
}

function Words({ exam }: { exam: Exam }) {
  const [words, input] = useState(''), [shown, flip] = useState(false)
  const [msg, notice] = useState(''), [busy, lock] = useState(false)
  const deck = useJob<Deck>(), card = deck.result?.cards[0]
  function load(s: string) {
    input(s); flip(false); notice('')
    deck.run(() => callCoach('deck', { exam, words: s }))
  }
  async function rate(known: boolean) {
    if (busy || !card || !deck.result) return
    lock(true)
    try {
      const { delay } = await callCoach<{ delay: number }>('rate', { exam, word: card.word, known })
      notice(card.word + ' · ' + (delay === 600 ? '10 分钟' : delay / 86400 + ' 天') + '后复习')
      flip(false)
      deck.set({ ...deck.result, cards: deck.result.cards.slice(1), pending: deck.result.pending + 1 })
    } catch (e) { notice(String(e)) } finally { lock(false) }
  }
  return <fieldset className="coach-group" disabled={busy || deck.busy}>
    <h2>从划过的词开始记</h2>
    <p className="muted">默认提取本考试最近的短标记和到期单词。也可以输入自己的词，每轮最多 12 张。</p>
    <textarea rows={2} maxLength={500} aria-label="自选单词" value={words}
      onChange={e => { deck.reset(); input(e.target.value); notice('') }} placeholder="留空使用划词记录，或输入 evidence, challenge…"/>
    <div className="coach-row"><button className="primary" onClick={() => load(words)}>{words.trim() ? '学习自选词' : '读取划词与到期词'}</button>
      <button onClick={() => load('evidence, challenge, achieve, effort, strategy')}>试用 5 个示例词</button></div>
    {deck.error && <p role="alert">{deck.error}</p>}
    {msg && <div className="small muted" role="status">{msg}</div>}
    {card ? <div className="coach-flash">
        <span>剩余 {deck.result?.cards.length} 张 · {card.due ? '到期复习' : card.marked ? '标记 ' + card.marked + ' 次' : '自选单词'}</span>
        <h2>{card.word}</h2>{card.phonetic && <p>/{card.phonetic}/</p>}
        {shown ? <>{card.meanings.map((m,i) => <p key={i}>{m}</p>)}<div className="coach-row">
          <button onClick={() => rate(false)}>再学一次</button><button className="primary" onClick={() => rate(true)}>记住了</button></div></> :
          <button onClick={() => flip(true)}>查看释义</button>}</div> :
      deck.result && <p>{msg ? '本轮结束。' : '没有匹配的到期词或词典释义。'}另有 {deck.result.pending} 个词等待到期。</p>}
    <p className="muted small">本地词典 · 忘记后 10 分钟再练，连续记住后间隔 1、3、7、14、30 天。点击反馈才会保存复习进度。</p>
  </fieldset>
}
