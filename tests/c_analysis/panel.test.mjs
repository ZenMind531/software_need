import {test} from 'node:test'
import assert from 'node:assert/strict'
import {readFileSync} from 'node:fs'
import {renderPanel} from '../../frontend/modules/c_analysis/panel.js'

const load = name => JSON.parse(readFileSync(new URL('../../contracts/examples/'+name+'.json',import.meta.url)))
function setup(){
  const button={disabled:false}, input={value:' 仿真假设，优先采用侧面图 '}
  const form={dataset:{index:'0'},querySelector:sel=>sel==='input'?input:button}
  const error={}
  const root={querySelectorAll:sel=>sel==='form'?[form]:[button],querySelector:()=>error}
  const host={shadowRoot:root}
  const task={state:{status:'needs_answer',revision:1,issue_id:'I01',task_id:'T01'},
    draft:load('Draft'),search:load('SearchResult')}
  return {host,task,form,button,root,error}
}

test('submit the current revision once, then refresh from A',async()=>{
  const {host,task,form,button,root}=setup()
  const sent=[]
  renderPanel(host,task,async cmd=>{
    sent.push(cmd)
    return {...task,state:{...task.state,status:'ready',revision:2}}
  })
  assert.match(root.innerHTML,/记录答复/)
  const submit=()=>form.onsubmit({preventDefault(){}})
  await Promise.all([submit(),submit()])
  assert.deepEqual(sent,[load('Command.answer')])
  assert.doesNotMatch(root.innerHTML,/记录答复/)
  assert.equal(button.disabled,false)
})

test('escape evidence, display stale revision and restore form',async()=>{
  const {host,task,form,button,root,error}=setup()
  task.search.evidence[0].quote='<img onerror="alert(1)">'
  renderPanel(host,task,async()=>{throw Error('请重读任务')})
  assert.doesNotMatch(root.innerHTML,/<img/)
  assert.match(root.innerHTML,/&lt;img/)
  await form.onsubmit({preventDefault(){}})
  assert.equal(error.textContent,'请重读任务')
  assert.equal(button.disabled,false)
})

test('render release traces and priorities without issuing review commands',()=>{
  const {host,task,root}=setup()
  task.release=load('Release')
  task.state.status='complete'
  Object.assign(task.draft.requirements[0],{priority:'must',rationale:'核心约束'})
  renderPanel(host,task)
  for(const label of ['TC01','核心约束','必须做','本版暂缓']) assert.ok(root.innerHTML.includes(label))
  assert.doesNotMatch(root.innerHTML,/<form/)
})
