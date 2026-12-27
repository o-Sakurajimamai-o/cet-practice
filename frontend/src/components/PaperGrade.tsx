import { useEffect, useRef, useState } from 'react'
import { getSettings } from '../api'
import type { Exam } from '../exam'
import { CacheInfo, FeedbackCard, ModelNotice, callCoach, configIssue, newThread, type Feedback, type Kind, type Usage } from './CoachTools'
import Icon from './Icon'

type Grade = (Feedback & {blank?: false}) | {score: 0; blank: true}
type Report = {
  earned: number; covered: number; grades: Record<string, Grade>
  parts: {listening: [number,number]; reading: [number,number]}
}
type Question = {uid: string; qtype: Kind; section: string}
type Evaluation = {report: Report; errors: string[]; usage: Usage[]}

export function usePaperGrade(sid: number, exam: Exam, enabled: boolean) {
  const [checked, toggle] = useState(false)
  const [thread] = useState(newThread)
  const [busy, wait] = useState(false)
  const [notice, warn] = useState('')
  const [evaluation, set] = useState<Evaluation>()
  const [failed, fail] = useState(false)
  const touched = useRef(false)
  const running = useRef(false)
  useEffect(() => {
    if (!enabled) return
    let active = true
    getSettings().then(s => {
      if (active && !touched.current && s.ai_grading) toggle(true)
    }).catch(() => { /* Never opt into sending data when preferences are unavailable. */ })
    return () => { active = false }
  }, [enabled])

  function change(next: boolean) {
    touched.current = true
    toggle(next)
    if (next && configIssue()) warn(configIssue() + ' 也可以取消勾选，只交客观题。')
  }
  function valid() {
    if (!configIssue()) return true
    warn(configIssue() + ' 请补全后重试。还未交卷时也可以取消本卷 AI 批改。')
    return false
  }
  async function run(review_uid?: string) {
    if (running.current || !enabled || !valid()) return
    running.current = true
    wait(true)
    fail(false)
    try {
      const out = await callCoach<Evaluation>('paper-grade', {sid, exam, thread, review_uid}, true)
      set(out)
      if (out.errors.length) {
        fail(true)
        warn(out.errors.join(' ') + ' 已保留客观题和成功的批改。可单独重试未完成项。')
      }
    } catch (e) {
      fail(true)
      warn('交卷已保存。' + (e instanceof Error ? e.message : '批改请求失败，请稍后重试。'))
    } finally { running.current = false; wait(false) }
  }
  const popup = notice ? <ModelNotice message={notice} close={() => warn('')}/> : null
  return {checked, change, busy, valid, run, evaluation, failed, popup}
}

export function GradeToggle({grade}: {grade: ReturnType<typeof usePaperGrade>}) {
  return <div className="grade-toggle" data-mark-skip>
    <label className="coach-switch"><input type="checkbox" checked={grade.checked}
      onChange={e => grade.change(e.target.checked)}/>交卷时 AI 批改作文和翻译</label>
    <p>发送两题题目和原稿，最多调用两次模型。各占 15 分，空白记 0 分，失败项暂不计。可在应用设置更改默认值。</p>
  </div>
}

export function PaperGrade({grade, questions, saved, jump}: {
  grade: ReturnType<typeof usePaperGrade>; questions: Question[]; saved?: Report; jump: (section:string) => void
}) {
  const report = grade.evaluation?.report || saved
  const pending = questions.filter(q => !report?.grades[q.uid])
  const [active, choose] = useState('')
  const current = questions.find(q => q.uid === active)
  const item = current && report?.grades[current.uid]
  const complete = report?.covered === 100
  return <section className="card grade-paper" aria-label="整卷练习分">
    <div className="grade-strip" aria-live="polite">
      <div><span className="coach-kicker"><Icon name="sparkle" size={16}/>{report && !complete ? '已计分部分' : '整卷练习分'}</span>
        {report ? <div className="grade-total"><b>{report.earned}</b> / {report.covered}</div> :
          <p>{grade.busy ? '正在批改交卷原稿…' : '加入作文和翻译，查看综合练习分。'}</p>}</div>
      {report && (['listening','reading'] as const).map((part,i) =>
        <div key={part}><span>{i ? '阅读' : '听力'}</span><b>{report.parts[part][0]} / {report.parts[part][1]}</b></div>)}
      {report && questions.map(q => {
        const g = report.grades[q.uid]
        return <button className="grade-section" key={q.uid} disabled={!g} aria-expanded={q.uid === active}
          onClick={() => choose(active === q.uid ? '' : q.uid)}>
          <span>{q.qtype === 'essay' ? '作文' : '翻译'} <Icon name="chevron" size={13}/></span>
          <b>{g ? g.score + ' / 15' : '待批改'}</b>
        </button>
      })}
      {!!pending.length && <button className="primary" disabled={grade.busy} onClick={() => grade.run()}>
        <Icon name="sparkle" size={16}/>{grade.busy ? '正在批改…' : grade.failed || report ? '重试未完成项' : '发送交卷原稿并批改'}</button>}
    </div>
    <p className="muted small">{report ? '点作文或翻译看详评。按题型权重计分，空白记 0 分，缺题、缺答案和批改失败项不纳入分母。仅供练习，无法换算官方报道分。' :
      '只发送题目与交卷原稿到所填模型，可能计费。交卷后的草稿编辑不影响本次得分。'}</p>
    {item && current && <div className="grade-expanded">
      <button className="sm" onClick={() => jump(current.section)}>返回这道题 <Icon name="arrow" size={14}/></button>
      {item.blank ? <p>交卷时未作答，记 0 分，未调用模型。</p> : <>
        <FeedbackCard kind={current.qtype} result={item}/>
        {!item.review && <div className="coach-row">
          <button disabled={grade.busy} className="sm" onClick={() => grade.run(current.uid)}>
            {grade.busy ? '正在处理…' : '独立复核一次'}</button>
          <span className="muted small">另发一次题目和原稿，不附初评，可能计费。保留原分。</span>
        </div>}
      </>}
    </div>}
    {!!grade.evaluation?.usage.length && <details className="grade-usage"><summary>本次模型用量</summary>
      {grade.evaluation.usage.map((usage,i) => <CacheInfo key={i} usage={usage}/>)}</details>}
  </section>
}
