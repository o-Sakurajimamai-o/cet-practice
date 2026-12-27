import { useEffect, useRef, useState, useSyncExternalStore } from 'react'
import { api } from '../api'
import type { Exam } from '../exam'
import Icon from './Icon'
import '../coach.css'
import '../tutor.css'

export function newThread() {
  return Array.from(crypto.getRandomValues(new Uint8Array(16)), b => b.toString(16).padStart(2,'0')).join('')
}

const blank = { base: '', model: '', key: '' }
// In memory only, shared by the practice and coach routes. Never put keys in storage or the URL.
let connection = blank
const subscribers = new Set<() => void>()
function subscribe(listener: () => void) {
  subscribers.add(listener)
  return () => { subscribers.delete(listener) }
}
export function useModel() { return useSyncExternalStore(subscribe, () => connection) }

export function configIssue() {
  const { base, model, key } = connection
  if (!base.trim() || !model.trim()) return '请先填写接口地址和模型名称。'
  try {
    const url = new URL(base.trim())
    const loopback = ['localhost', '127.0.0.1', '[::1]'].includes(url.hostname)
    if ((url.protocol !== 'https:' && !(loopback && url.protocol === 'http:')) ||
        url.username || url.password || url.search || url.hash) throw Error()
    if (!loopback && !key.trim()) return '远程接口需要填写 API Key。'
    if (key.trim() && !/^[!-~]{1,1024}$/.test(key.trim())) return 'API Key 含有无效字符，请检查。'
    return ''
  } catch { return '请填写有效的 HTTPS 地址。本机模型可以使用 HTTP。' }
}
export type Usage = { local: number; calls: number; cached_tokens: number; prompt_tokens: number; unknown: number }
export function CacheInfo({ usage }: { usage?: Usage }) {
  if (!usage) return null
  const {local, calls, prompt_tokens: total, cached_tokens: hits, unknown} = usage
  const ratio = total ? (100 * hits / total).toFixed(1) + '% (' + hits + '/' + total + ' tokens)' : '未报告'
  return <p className="coach-cache small muted">本轮本地复用 {local} 次 · 接口调用 {calls} 次
    {calls > 0 && <> · {unknown && total ? '已报告部分的' : ''}前缀命中率 {ratio}{unknown && total ? '，另有 ' + unknown + ' 次未知' : ''}</>}
  </p>
}
export function ModelSettings({ onChange, expand }: { onChange?: () => void; expand?: boolean }) {
  const config = useModel()
  function change(next: typeof blank) {
    connection = next
    subscribers.forEach(notify => notify())
    onChange?.()
  }
  return <details className="coach-connect" open={expand}>
    <summary><Icon name="settings" size={16}/> 模型设置 <span>{!configIssue() ? '已填写 · 仅本次运行' : '可选 · 兼容 API'}</span></summary>
    <div className="coach-fields">
      <label>接口地址（含 /v1）<input type="url" autoComplete="off" placeholder="https://…/v1" value={config.base}
        onChange={e => change({ ...config, base: e.target.value, key: '' })}/></label>
      <label>模型名称<input placeholder="服务商提供的模型 ID" autoComplete="off" value={config.model}
        onChange={e => change({ ...config, model: e.target.value })}/></label>
      <label>API Key<input type="password" autoComplete="new-password" placeholder="本机免密模型可留空" value={config.key}
        onChange={e => change({ ...config, key: e.target.value })}/></label>
    </div>
    <p className="small muted">密钥仅在窗口内存中保留，改地址会清空密钥。需支持 Chat Completions 和 JSON 模式。相同请求可在本机复用 10 分钟。</p>
    <button className="sm" onClick={() => change(blank)}>清空配置</button>
  </details>
}

export function callCoach<T>(tool: string, body: object, online = false) {
  if (online && configIssue()) throw Error(configIssue())
  const provider = online ? { base: connection.base.trim(), model: connection.model.trim() } : undefined
  return api<T>('/api/coach/' + tool, {
    method: 'POST', body: JSON.stringify({ ...body, provider }),
    headers: online && connection.key ? { 'X-Study-Key': connection.key.trim() } : {},
  })
}

export function useJob<T>() {
  const [result, set] = useState<T>()
  const [error, fail] = useState('')
  const [busy, lock] = useState(false)
  function reset() { set(undefined); fail('') }
  async function run(action: () => Promise<T>) {
    if (busy) return
    lock(true); reset()
    try { set(await action()) }
    catch (e) { fail(e instanceof Error ? e.message : '请求失败，请稍后重试。') }
    finally { lock(false) }
  }
  return { result, set, busy, reset, run, error }
}

export type Kind = 'essay' | 'translation'
export type Feedback = {
  score: number
  rationale: string
  evidence: string
  model?: string
  review?: {score: number; model: string; evidence: string; rationale: string}
  usage?: Usage
  criteria: { score: number; reason: string }[]
  edits: { quote: string; replacement: string; why: string }[]
  next_step: string
}
const examples = {
  essay: {
    score: 10, evidence: 'Reading help me relax.', rationale: '题意明确，举例与阅读习惯相关。例子缺少展开，且首句有主谓一致问题。',
    task: 'Write a short paragraph on the value of reading every day.',
    draft: 'Reading help me relax. I read for ten minutes after lunch, and the stories give me new ideas.',
    criteria: [{ score: 4, reason: '以午饭后的阅读为例，仍可具体说明获得了什么想法。' }, { score: 4, reason: '先提出好处，再用习惯举例，顺序清楚。' }, { score: 3, reason: '首句的动名词主语和谓语不一致。' }],
    edits: [{ quote: 'Reading help', replacement: 'Reading helps', why: '动名词短语作主语时，谓语通常用单数。' }],
    next_step: '补写一句，举例说明某个故事带来的新想法。',
  },
  translation: {
    score: 8, evidence: 'a history of 100 years', rationale: '保留了主要时间线，但改变了年数的范围，还遗漏免费开放的条件。',
    task: '这座图书馆已有一百多年的历史，至今仍向公众免费开放。',
    draft: 'The library has a history of 100 years and is still open to the public.',
    criteria: [{ score: 3, reason: '“一百多”被译成精确的 100，且漏掉“免费”。' }, { score: 4, reason: 'still 保留了“至今仍”的持续含义。' }, { score: 4, reason: '句子通顺，可用更简练的方式表达馆龄。' }],
    edits: [{ quote: '100 years', replacement: 'over 100 years', why: '补回概数。' }, { quote: 'open to the public', replacement: 'open to the public free of charge', why: '补回原文中的免费条件。' }],
    next_step: '不看批注重新翻译，再核对数字和限定词。',
  },
}
export function Grader({ exam, kind, prompt = '', answer = '', embedded = false }: {
  exam: Exam; kind: Kind; prompt?: string; answer?: string; embedded?: boolean
}) {
  const [topic, setTopic] = useState(prompt), [draft, setDraft] = useState(answer)
  const [sample, show] = useState(false)
  const job = useJob<Feedback>()
  const [thread] = useState(newThread)
  const result = sample ? examples[kind] : job.result
  useEffect(() => { if (job.error) warn(job.error) }, [job.error])
  const translation = kind === 'translation'
  const [notice, warn] = useState('')
  const reset = () => { show(false); job.reset() }
  return <div className="coach-grade">
    <fieldset disabled={job.busy} className="coach-group">
      <label>{translation ? '待翻译的原文' : '写作题目与要求'}
        <textarea maxLength={6000} rows={3} value={topic} placeholder={translation ? '在这里粘贴原文…' : '粘贴题目、写作要求或字数限制…'}
          onChange={e => { reset(); setTopic(e.target.value) }}/></label>
      <label>{translation ? '我的译文' : '我的作文'}{embedded && ' · 仅批改副本'}
        <textarea maxLength={8000} rows={embedded ? 4 : 7} value={draft} placeholder="在这里输入草稿，不会自动上传。"
          onChange={e => { reset(); setDraft(e.target.value) }}/></label>
      {embedded && <button className="sm" onClick={() => { reset(); setDraft(answer) }}>重新读取当前草稿</button>}
      <ModelSettings/>
      <p className="muted small">点击批改只发送考试类型、题目和这份草稿到所填接口，可能产生费用。反馈不计入卷面成绩。</p>
      <div className="coach-row">
        <button className="primary" disabled={!topic.trim() || !draft.trim()} onClick={() => {
          show(false); job.run(() => callCoach('grade', { exam, kind, task: topic, draft, thread }, true))
        }}><Icon name="sparkle" size={16}/>{job.busy ? '正在批改…' : '发送并批改'}</button>
        <button onClick={() => show(!sample)}>{sample ? '收起示例' : '查看离线示例'}</button>
      </div>
    </fieldset>
    {job.error && <p role="alert">{job.error}</p>}
    {result && <section className="coach-result" aria-live="polite">
      <h3>{sample ? '示例批注 · 固定样例，未发送你的草稿' : 'AI 反馈 · 仅供练习'}</h3>
      {sample && <blockquote>{examples[kind].task}<br/>{examples[kind].draft}</blockquote>}
      <FeedbackCard result={result} kind={kind}/>
    </section>}
    {notice && <ModelNotice message={notice} close={() => warn('')}/>}
  </div>
}

export function ModelNotice({message, close, editing = false}: {message: string; close: () => void; editing?: boolean}) {
  const ref = useRef<HTMLDialogElement>(null)
  useEffect(() => {
    const node = ref.current!
    node.showModal()
    return () => node.close()
  }, [])
  return <dialog ref={ref} className="model-notice" aria-label="模型提示" onCancel={close}>
    <div className="coach-group">
      <h2><Icon name={editing ? 'settings' : 'alert'} size={20}/> {editing ? '模型设置' : '请检查模型设置'}</h2>
      <p role="alert">{message}</p>
      <ModelSettings expand/>
      <button className="primary" onClick={close}>完成设置</button>
    </div>
  </dialog>
}

export function FeedbackCard({kind, result}: {kind: Kind; result: Feedback}) {
  const labels = kind === 'translation' ? ['信息忠实度', '语义与逻辑', '表达与语法'] : ['切题与论证', '结构与衔接', '词汇与语法']
  const band = Math.floor((result.score - 1) / 3) * 3 + 2
  return <div className="feedback-card">
    <div className="feedback-lead">
      <div><strong>{result.score}</strong> / 15</div>
      <div><b>{kind === 'essay' ? '作文' : '翻译'} · {result.score ? band + ' 分档' : '未得分'}</b>
        <span>整体估分{result.model ? ' · ' + result.model : ''}</span></div>
    </div>
    {result.review && <div className="review-verdict">
      <b>独立复核 {result.review.score} / 15 · {Math.abs(result.score-result.review.score) === 0 ? '两次同分' :
        '相差 ' + Math.abs(result.score-result.review.score) + ' 分'}</b>
      <p>{result.review.rationale}</p><blockquote>{result.review.evidence}</blockquote>
      <small>{result.review.model} · 保留初评分{Math.abs(result.score-result.review.score) >= 3 && '，分歧较大，建议请老师核对。'}</small>
    </div>}
    <p>{result.rationale}</p>
    <blockquote>{result.evidence}</blockquote>
    <h4>分项诊断 <small>单独观察，不相加</small></h4>
    {result.criteria.map(({ score, reason }, i) => <div key={i} className="feedback-dim">
      <div><b>{labels[i]}</b><span aria-hidden="true">{[1,2,3,4,5].map(x => <i key={x} className={x <= score ? 'on' : ''}/>)}</span>{score}/5</div>
      <p>{reason}</p>
    </div>)}
    {result.edits.length > 0 && <h4>逐处修改</h4>}
    {result.edits.map((e, i) => <div className="coach-edit" key={i}><del>{e.quote}</del> → <ins>{e.replacement}</ins><div>{e.why}</div></div>)}
    <p className="feedback-next"><b>下一步</b>　{result.next_step}</p>
    <CacheInfo usage={result.usage}/>
  </div>
}
