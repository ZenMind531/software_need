import test from 'node:test'
import assert from 'node:assert/strict'
import {readFileSync} from 'node:fs'
import {mountTask} from '../../frontend/modules/c_analysis/entry.js'

test('B 工作台重复挂载、旧修订拒绝、按动态问题号提交一次并刷新',async t=>{
  const draft=JSON.parse(readFileSync(new URL('../../contracts/examples/Draft.json',import.meta.url)))
  draft.issues[0].issue_id='I-dynamic'
  const task={state:{task_id:'T01',revision:9,issue_id:'I-dynamic',status:'needs_answer'},draft}
  const button={}, error={}
  const form={dataset:{index:'0'},querySelector:q=>q==='input'?{value:'侧面图'}:button}
  const shadow={querySelectorAll:q=>q==='form'?[form]:[button],querySelector:()=>error}
  const children=[]
  const root={append:h=>children.push(h),querySelector:()=>children[0]}
  let refreshes=0, requests=0
  const previous=globalThis.document
  t.after(()=>{globalThis.document=previous})
  globalThis.document={createElement:()=>({shadowRoot:shadow}),
    getElementById:id=>id==='extensions'?root:{click:()=>refreshes++}}
  t.mock.method(globalThis,'fetch',async (url,options)=>{
    requests++
    assert.equal(url,'/api/v1/tasks/T01/commands')
    assert.deepEqual(JSON.parse(options.body),{action:'answer',revision:9,issue_id:'I-dynamic',text:'侧面图'})
    return {ok:requests>1,status:requests===1?409:200,json:async()=>({...task,state:{...task.state,status:'ready',revision:10}})}
  })
  mountTask(task)
  mountTask(task)
  assert.equal(children.length,1)
  await form.onsubmit({preventDefault(){}})
  assert.match(error.textContent,/刷新/)
  assert.equal(refreshes,0)
  await form.onsubmit({preventDefault(){}})
  assert.equal(refreshes,1)
  assert.equal(requests,2)
  assert.doesNotMatch(shadow.innerHTML,/记录答复/)
})
