// One implementation for Android and iOS. The export carries the desktop
// section names, point weights and the first year with an official score rule.
export function grade(index: any, session: any, questions: any[], note: string, now: string) {
  const board = index.exams[session.exam]
  const paper = board.papers.find((p:any) => p.paper_key === session.paper_key)
  const detail: Record<string, any> = {}
  const sections: Record<string, any> = {}
  const score = { earned:0, total:0, rule:index.rule, by_section: {} as Record<string,any> }
  const useScore = session.mode === 'full' && session.exam === 'kaoyan' && paper.year >= index.scoreFrom
  const counts = { correct:0, wrong:0, unanswered:0, no_key:0 }
  for (const q of questions) {
    const choice = session.answers[q.uid] || ''
    if (!index.objective.includes(q.section)) {
      detail[q.uid] = {kind:'subjective', text:choice}
      if (session.mode === 'full' && session.exam !== 'kaoyan') detail[q.uid].submitted_text = choice
      continue
    }
    const verdict = !q.answer ? 'no_key' : !choice ? 'unanswered'
      : String(choice).trim().toUpperCase() === String(q.answer).trim().toUpperCase() ? 'correct' : 'wrong'
    const revealed = session.revealed.includes(q.uid)
    const label = board.section_cn[q.section]
    const stats = sections[label] ||= {correct:0, wrong:0, unanswered:0, no_key:0, revealed:0}
    counts[verdict]++
    stats[verdict]++
    if (revealed) stats.revealed++
    detail[q.uid] = {kind:'objective', verdict, choice:choice || null, revealed, answer:q.answer || undefined}
    if (useScore && index.weights[q.section]) {
      const pts = index.weights[q.section] / 2
      const row = score.by_section[label] ||= {total:0, earned:0}
      row.total += pts
      score.total += pts
      if (verdict === 'correct') {row.earned += pts; score.earned += pts}
    }
  }
  const n = counts.correct + counts.wrong
  return { ...counts, detail, note, submitted_at:now, per_section:sections,
    accuracy: n ? Number((counts.correct/n).toFixed(4)) : null, score:useScore ? score : undefined }
}
