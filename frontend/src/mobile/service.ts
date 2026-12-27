import { grade } from './grades'
import { native } from './platform'
import { manage } from './downloads'

type Row = Record<string, any>
type Board = {papers: Row[], section_cn: Record<string,string>}
type Paper = {questions: Row[], extra: Record<string,Row>, sections:Row, solutions?:Row, note:string, paper:Row}
const uidKey = (uid:string) => uid.split(':')[0]
const entries = (rows:Row):Row[] => Object.values(rows)
const newest = (a:Row,b:Row) => b.id-a.id
const now = () => {
  const date = new Date()
  return new Date(date.getTime()-date.getTimezoneOffset()*60000).toISOString().slice(0,19).replace('T',' ')
}
async function asset(name:string) {
  if (!/^[a-z0-9-]+$/.test(name)) throw new Error('无效的题库资源')
  if (location.protocol === 'cet:') return native('asset', name)
  const res = await fetch('/bank/'+name+'.json')
  if (!res.ok) throw new Error('未能读取离线题库，请检查安装包')
  return res.json()
}
const bank = new Map<string,Promise<Paper>>()
function load(key:string) {
  if (!bank.has(key)) {
    if (bank.size >= 6) bank.delete(bank.keys().next().value!)
    bank.set(key,asset(key).catch(err => { bank.delete(key); throw err }))
  }
  return bank.get(key)!
}

let dictionary:Promise<Row> | undefined
async function lookup(path:string, query:URLSearchParams, data:Row) {
  const words:Row = await (dictionary ||= asset('dictionary'))
  const clean = (s:string) => s.trim().toLowerCase().replace(/^[^a-z]+|[^a-z]+$/g,'')
  const find = (word:string) => {
    const k = clean(word)
    const entry = Object.prototype.hasOwnProperty.call(words,k) && words[k]
    return entry ? {...entry,found:true,query:word} : {query:word,word:k,found:false,meanings:[],reason:'离线词典暂未收录该词'}
  }
  if (path === 'dict/batch') return {items:Object.fromEntries(data.words.map((w:string) => [clean(w),find(w)]))}
  const q = query.get('q') || ''
  const prefix = clean(q)
  const suggestions = prefix ? Object.keys(words).filter(k => k.startsWith(prefix)).slice(0,Number(query.get('limit')) || 8)
    .map(k=>({word:k,phonetic:words[k].phonetic,brief:words[k].meanings[0] || '',exams:words[k].exams})) : []
  return { ...find(q), suggestions }
}

const init = Promise.all([asset('index'), native('load')]).then(([index, saved]) => {
  const records:Row = {favorites:{},notes:{},wrong:{},marks:{},fixes:{}, ...saved}
  const boards: Record<string,Board> = index.exams
  const papers = new Map<string,Row>()
  for (const b of Object.values(boards)) for (const p of b.papers) papers.set(p.paper_key,p)
  return { index, records, boards, papers }
})

// A single ordered stream prevents late writes (including background flushes)
// from overwriting a submission. Only changed records cross the native bridge.
let stream: Promise<any> = Promise.resolve()
export function offline(path:string, options:RequestInit = {}) {
  const request = stream.then(() => route(path,options))
  stream = request.catch(() => undefined)
  return request
}
async function route(raw:string, initOptions:RequestInit) {
  const method = initOptions.method || 'GET'
  const data = typeof initOptions.body === 'string' ? JSON.parse(initOptions.body) : {}
  const url = new URL(raw,'https://cet.local')
  const path = url.pathname.slice(5)
  const q = url.searchParams
  const [name, key, action] = path.split('/').map(decodeURIComponent)
  const {index,records,boards,papers} = await init
  const sessions = () => Object.keys(records).filter(k=>k.startsWith('s:')).map(k=>records[k]).sort(newest)
  async function commit(updates:Row) {
    await native('save',updates)
    Object.assign(records,updates)
  }
  async function put(id:string, k:string, value:any) {
    const list = {...records[id]}
    if (value == null) delete list[k]
    else list[k] = value
    await commit({[id]:list})
    return {ok:true}
  }
  const info = (k:string) => {
    const p = papers.get(k)
    if (!p) throw new Error('该试卷未包含在当前题库中')
    return p
  }
  const row = (b:Paper,uid:string, solved:boolean) => {
    const item = b.questions.find(x=>x.uid===uid)
    if (!item) throw new Error('题目不在这份试卷中')
    return solved ? {...item,...b.extra[uid], ...records.fixes[uid]} : item
  }
  async function create(k:string, mode='full', scope?:string[]) {
    const paper = info(k)
    const id = (sessions()[0]?.id || 0) + 1
    const s = {id, mode, exam:paper.exam_type, paper_key:k, scope:scope || (await load(k)).questions.map(x=>x.uid),
      started_at:now(), updated_at:now(), answers:{}, current_uid:null, state_revision:0,
      elapsed_sec:0, audio_pos:0, audio_paper_key:k, revealed:[], submitted_at:null, result:null}
    await commit({['s:'+id]:s})
    return {session_id:id,resumed:false}
  }
  const exam = q.get('exam') || 'cet6'
  if (name === 'listening') return manage(index.audio, method==='POST' ? data : undefined)
  if (name === 'dict') return lookup(path,q,data)
  if (name === 'report') return asset('report-'+exam)
  if (name === 'settings') return {app_version:index.version, count:index.count, papers:papers.size}
  if (name === 'papers') {
    if (key) return load(info(key).paper_key)
    const board = boards[exam]
    const all = sessions().filter(x=>x.mode==='full' && x.exam===exam)
    return {...board,papers:board.papers.map(p => {
      const s = all.find(x => x.paper_key === p.paper_key)
      const done = all.find(x=>x.paper_key === p.paper_key && x.submitted_at)
      const active = s && !s.submitted_at
      const filled = active ? Object.keys(s.answers).filter(k=>String(s.answers[k]).trim()) : []
      return {...p,active_session_id:active ? s.id : null,active_updated_at:active ? s.updated_at : null,
        active_answered:filled.filter(uid=>index.objective.includes(uid.split(':')[1])).length,
        last_submitted_session_id:done?.id, last_submitted_at:done?.submitted_at,
        status:active ? (filled.length ? 'in_progress' : 'not_started') : done ? 'done' : 'not_started'}
    })}
  }
  if (name === 'sessions' && !key) {
    const k = q.get('paper_key')!
    const existing = sessions().find(s=>s.mode==='full' && s.paper_key===k)
    if (existing && q.get('restart')!=='true') return {session_id:existing.id,resumed:!existing.submitted_at,reviewing:!!existing.submitted_at}
    return create(k)
  }
  if (path === 'sessions/redo') {
    const uids = [...new Set<string>(data.uids)]
    if (!uids.length || new Set(uids.map(u=>info(uidKey(u)).exam_type)).size!==1) throw new Error('请选择同一考试的题目')
    return create(uidKey(uids[0]),'redo',uids)
  }
  if (name === 'sessions') {
    const record = 's:'+key
    const prior = records[record]
    if (!prior) throw new Error('找不到这次练习')
    const s = {...prior}
    const scope:string[] = s.scope
    const save = () => commit({[record]:s})
    if (action === 'restart') return create(s.paper_key,s.mode,scope)
    if (action === 'reveal') {
      if (!scope.includes(data.uid)) throw new Error('题目不在本次练习中')
      s.revealed = [...new Set([...s.revealed,data.uid])]
      await save()
      return {ok:true}
    }
    if (method !== 'GET' && action !== 'submit') {
      if (s.client === data.client_id && data.client_revision <= s.revision) return {ignored:true,state_revision:s.state_revision}
      const drafts = action === 'drafts'
      if (drafts !== !!s.submitted_at) throw new Error('当前练习状态已经改变，请重新打开')
      const answers = drafts ? data.drafts : data.answers
      s.answers = {...s.answers}
      if (drafts) s.result = {...s.result,detail:{...s.result.detail}}
      for (const [uid,v] of Object.entries(answers || {})) {
        if (!scope.includes(uid)) throw new Error('作答超出练习范围')
        if (drafts) {
          const old = s.result.detail[uid]
          if (old.kind !== 'subjective') throw new Error('只能修改主观题草稿')
          s.result.detail[uid] = {...old,text:v || ''}
        }
        if (v) s.answers[uid] = v
        else delete s.answers[uid]
      }
      if (!drafts) for (const field of ['elapsed_sec','current_uid','audio_paper_key','audio_pos']) {
        if (field in data) s[field] = data[field]
      }
      s.client=data.client_id; s.revision=data.client_revision; s.updated_at=now()
      s.state_revision++
      await save()
      return {ok:true,state_revision:s.state_revision}
    }
    const keys = [...new Set(scope.map(uidKey))]
    const content:Record<string,Paper> = {}
    // Limit simultaneous parsing on small devices during cross-paper redo.
    for (const k of keys) content[k] = await load(k)
    const solved = action==='submit' || !!s.submitted_at
    const questions = scope.map(uid=>row(content[uidKey(uid)],uid,solved))
    if (action === 'submit') {
      if (!s.submitted_at) {
        s.submitted_at = now()
        s.result = grade(index,s,questions,content[s.paper_key].note,s.submitted_at)
        const wrong = {...records.wrong}
        for (const [uid,d] of Object.entries<any>(s.result.detail)) {
          if (d.verdict==='wrong') wrong[uid] = {uid,wrong_count:(wrong[uid]?.wrong_count || 0)+1,last_wrong_at:now(),resolved:false}
          else if (d.verdict==='correct' && !d.revealed && wrong[uid]) wrong[uid] = {...wrong[uid],resolved:true}
        }
        await commit({[record]:s,wrong})
      }
      return {ok:true,result:s.result}
    }
    const sections = Object.fromEntries(keys.map(k=>[k,solved ? content[k].solutions || content[k].sections : content[k].sections]))
    return {session:s, paper:info(s.paper_key),questions,sections:sections[s.paper_key],sections_by_paper:sections,
      papers_by_key:Object.fromEntries(keys.map(k=>[k,content[k].paper])),audio_by_paper:{},audio_edition:'NoAudio'}
  }
  if (name==='history') return {history:sessions().filter(s=>s.submitted_at).map(s=>({
    ...info(s.paper_key),id:s.id,mode:s.mode,started_at:s.started_at,submitted_at:s.submitted_at,
    correct:s.result.correct,wrong:s.result.wrong,accuracy:s.result.accuracy,score:s.result.score
  }))}
  if (name==='marks') {
    if (method==='DELETE') return put('marks',key,null)
    if (method==='POST') {
      const p = info(data.paper_key)
      const mark = {...data,exam_type:p.exam_type,year:p.year,month:p.month,set_no:p.set_no,section_cn:boards[p.exam_type].section_cn[data.section]}
      await put('marks',data.id,mark)
      return mark
    }
    return {marks:entries(records.marks).filter(m=>key==='all' ? (!q.has('exam')||m.exam_type===exam) :
      m.paper_key===q.get('paper_key') && m.section===q.get('section')).reverse()}
  }
  if (name==='questions') {
    const k = uidKey(key)
    const b = await load(info(k).paper_key)
    const question = row(b,key,true)
    if (action==='fix') {
      if (!['answer','stem','analysis_text'].includes(data.field)) throw new Error('暂不支持该校正字段')
      return put('fixes',key,{...records.fixes[key],[data.field]:data.value})
    }
    const refs = b.solutions || b.sections
    const materials = Object.entries<Row>(refs[question.section] || {}).map(([group,m])=>{
      if (!b.solutions || !q.has('session') || records['s:'+q.get('session')]?.submitted_at) return m
      const content = {...m.content}
      if (group !== (question.group_key || 'main')) {
        for (const prop of ['model_essay','model_essay_cn','reference_paragraphs','reference_notes','reference_sentences']) delete content[prop]
      } else if (content.reference_sentences) content.reference_sentences = content.reference_sentences.filter((r:any)=>r.q_no===question.q_no)
      return {...m,content,translation:{}}
    })
    return {...question,materials,note:records.notes[key]||'',favorite:!!records.favorites[key]}
  }
  if (name==='favorites') return put('favorites',key,method==='DELETE' ? null : {uid:key,created_at:now()})
  if (name==='notes') return put('notes',key,data.text || null)
  if (name==='review' && (key==='favorites'||key==='wrong')) {
    const result = []
    const groups = new Map<string,Row[]>()
    for (const entry of entries(records[key]).reverse()) {
      const k = uidKey(entry.uid)
      if (!groups.has(k)) groups.set(k,[])
      groups.get(k)!.push(entry)
    }
    for (const [k,items] of groups) {
      const b = await load(k)
      for (const item of items) result.push({...b.paper,...row(b,item.uid,false),...item})
    }
    return {[key]:result.sort((a,b)=> Number(!!a.resolved)-Number(!!b.resolved) ||
      String(b.last_wrong_at||b.created_at).localeCompare(a.last_wrong_at||a.created_at))}
  }
  throw new Error('该操作暂时仅在桌面端提供')
}
