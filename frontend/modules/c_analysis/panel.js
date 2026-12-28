// 仅渲染 B 交付的快照。跨模块写入交给调用方的 sendCommand。
const esc = value => String(value ?? '').replace(/[&<>"']/g,
  c => ({'&':'&amp;', '<':'&lt;', '>':'&gt;', '"':'&quot;', "'":'&#39;'}[c]))
const kinds = {ambiguity:'歧义', duplicate:'重复', missing:'遗漏', risk:'风险', dependency:'依赖', conflict:'冲突'}
const levels = {must:'必须做', should:'应该做', could:'可以做', wont:'本版暂缓'}
const css = `
:host{display:block;font:15px/1.65 system-ui,"Microsoft YaHei",sans-serif;color:#182e3a}
*{box-sizing:border-box} article,section{background:white;border:1px solid #d7e2e4;border-radius:12px;padding:18px;margin:12px 0}
h2{font-size:18px;margin:22px 0 8px} h3,p{margin:5px 0} h3{font-size:16px} small{color:#506877}
table{width:100%;border-collapse:collapse;font-size:14px} td,th{text-align:left;padding:12px;vertical-align:top;border-bottom:1px solid #e3eaee}
th{background:#edf3f5} td:first-child{min-width:100px} td{min-width:144px} summary{cursor:pointer;color:#096a69} blockquote{margin:8px 0;border-left:3px solid #179783;padding:6px 12px;background:#eff9f6}
b{color:#126d66} button,input{font:inherit;border:1px solid #b9cbd3;border-radius:7px;padding:8px 12px}
button{background:#096a69;color:white;cursor:pointer}button:disabled{opacity:.55}form{display:flex;gap:8px;margin-top:12px}input{flex:1;min-width:0}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(185px,1fr));gap:10px}.grid article{margin:0}
section{overflow-x:auto} [role=alert]{color:#a13f25} .note{color:#465f70;font-size:14px} .row{padding-top:10px;overflow-wrap:anywhere}`

export function renderPanel(host, task, sendCommand) {
  const root = host.shadowRoot || host.attachShadow({mode:'open'})
  const {state, draft, search, release} = task
  if (!draft) { root.textContent='等待 A 返回需求草稿'; return }
  const {requirements: rows, issues} = draft
  const open = issues.filter(i => i.status === 'open')
  const evidence = new Map((search?.evidence || []).map(e => [e.evidence_id,e]))
  const sources = ids => ids.map(id => {
    const e=evidence.get(id)
    return e ? `<blockquote><small>${esc([id,e.source_id,e.source_version,e.locator].join(' · '))}</small><br>${esc(e.quote)}</blockquote>` : esc(id)
  }).join(' ')
  const requirement = r => {
    const q=r.quality
    const traces=(release?.traces||[]).filter(x=>x.requirement_id===r.requirement_id)
    const tests=[...new Set([...(r.test_ids||[]),...traces.map(x=>x.test_id)])]
    return `<tr><td><b>${esc(r.requirement_id)}</b><br>${esc(r.role)}<br>${r.confirmed?'已确认':'候选'}</td>
    <td>${esc(r.description)}<details open><summary>原文与解释</summary>${sources(r.evidence_ids)}
    <p>${esc(r.interpretation)}</p><small>约束 · ${esc(r.constraints?.join(' / '))}<br>影响 · ${esc(r.impact?.join(' / '))}</small></details></td>
    <td>${esc(r.acceptance)}${q?`<p>条件 · ${esc(q.condition)}<br>指标 · ${esc(q.metric)}<br>阈值 · ${esc(q.threshold)}<br>测法 · ${esc(q.method)}<br>依据 · ${esc(q.basis)}</p>`:''}</td>
    <td>前置 · ${esc(r.dependencies?.join('、')||'无')}<br>测试 · ${esc(tests.join('、')||'待 D 登记')}<br>版本 · ${esc(traces.length?release.version:'草稿')}</td></tr>`
  }
  root.innerHTML=`<style>${css}</style>
  <small>${esc(state.task_id)}　/　修订 ${esc(state.revision)}　·　${rows.length} 条需求　·　${open.length} 项待澄清</small>
  <h2>需求与验收条件</h2><section>${rows.length?`<table><thead><tr><th>编号与角色</th><th>需求与来源</th><th>验收条件</th><th>追踪</th></tr></thead>
  <tbody>${rows.map(requirement).join('')}</tbody></table>`:'证据不足，请补充材料后重新检索。'}</section>
  <h2>问题与澄清</h2>${issues.map((i,index)=>`<article><small>${esc(i.issue_id)}　·　${kinds[i.kind]}　·　影响 ${esc(i.requirement_ids.join('、')||'整个任务')}</small>
  <h3>${esc(i.question)}</h3><p>${esc(i.reason)}</p><p class="note">可选处理方式　${esc(i.options?.join(' / '))}</p>
  <details><summary>引用证据</summary>${sources(i.evidence_ids)}</details>
  ${i.status==='resolved'?`<b>已答复　${esc(i.answer)}</b>`:
  state.status==='needs_answer' && sendCommand && i.requirement_ids.length &&
  (!state.issue_id || state.issue_id===i.issue_id)?
  `<form data-index="${index}"><input aria-label="人工答复" placeholder="输入人工答复，保留原文" required><button>记录答复</button></form>`:'<p>未解决，等待补充或修订</p>'}</article>`).join('')||'<p>当前未发现待澄清项。</p>'}
  <div role="alert"></div><h2>首版优先级</h2>
  <p class="note">${esc(draft.resource_limit||'未指定容量')}　·　建议范围须经 D 审核${open.length?'，未决项不得发布':''}</p>
  ${rows.some(r=>r.priority)?`<div class="grid">${Object.entries(levels).map(([k,v])=>`<article><b>${v} · ${k.toUpperCase()}</b>${rows.filter(r=>r.priority===k).map(r=>`<div class="row">${esc(r.requirement_id)}　${esc(r.description)}<br><small>${esc(r.rationale)}</small></div>`).join('')||'<p>暂无</p>'}</article>`).join('')}</div>`:'等待规划结果'}`
  root.querySelectorAll('form').forEach(form => {
    form.onsubmit=async event=>{
      event.preventDefault()
      const text=form.querySelector('input').value.trim()
      if (!text || form.querySelector('button').disabled) return
      const buttons=root.querySelectorAll('button')
      buttons.forEach(b=>b.disabled=true)
      try {
        const updated=await sendCommand({action:'answer',revision:state.revision,
          issue_id:issues[form.dataset.index].issue_id,text})
        if(updated && task===host.currentTask) renderPanel(host,updated,sendCommand)
      } catch(err) {
        root.querySelector('[role=alert]').textContent=err.message
      } finally { buttons.forEach(b=>b.disabled=false) }
    }
  })
  host.currentTask=task
}
