import { createApp, computed, nextTick, onMounted, onUnmounted, reactive, ref, shallowRef } from './vue.esm-browser.prod.js'

const steps = {ingest:'导入',index:'治理建库',retrieve:'检索',extract:'抽取',analyze:'澄清',plan:'排序',review:'审核',verify:'验证'}
const labels = {ready:'待执行',running:'运行中',needs_answer:'等待澄清',needs_review:'等待审核',needs_evidence:'补充证据',failed:'执行失败',complete:'已完成'}
const pretty = x => JSON.stringify(x,null,2)
async function api(path, data) {
  const form = data instanceof FormData
  const response = await fetch('/api/v1/'+path, data===undefined ? {} : {
    method:'POST', headers:form?{}:{'Content-Type':'application/json'}, body:form?data:JSON.stringify(data)
  })
  const out = await response.json()
  if(!response.ok) throw Error([out.message,out.field,out.request_id].filter(Boolean).join(' · '))
  return out
}

const EventList = {
  template: '#events-template',
  props: { logs: { type: Array, required: true } },
  setup(props) {
    return { steps, pretty, newest: computed(() => [...props.logs].reverse()) }
  }
}

const options = {
  ready: [['run','一键运行'], ['fail_demo','模拟一次失败']],
  failed: [['retry','重试']],
  needs_evidence: [['supplement','补充材料']],
  needs_answer: [['answer','提交澄清']],
  needs_review: [['approve','批准'], ['reject','退回']]
}

createApp({
  components: { EventList },
  setup() {
    const task = shallowRef(null)
    const logs = shallowRef([])
    const recent = shallowRef([])
    const config = shallowRef({})
    const busy = ref(false)
    const error = ref('')
    const feedback = ref('')
    const create = ref(null)
    const sheet = ref(null)
    const file = ref(null)
    const draft = reactive({ title:'', question:'', sources:'' })
    const copy = reactive({ batch_id:'', row:2, copy_text:'', authorized:false })
    const state = computed(() => task.value?.state || {})
    const grouped = computed(() => Object.fromEntries(
      Object.keys(steps).map(key => [key,logs.value.filter(evt => evt.step === key)])
    ))
    const pending = computed(() => {
      if (!task.value) return '等待创建任务'
      const s = state.value
      return s.pending || (s.next_step ? '下一步 · '+steps[s.next_step] : '流程结束，请核对测试结果')
    })
    const actions = computed(() => (options[state.value.status] || [])
      .filter(([key]) => key !== 'fail_demo' || config.value.demo)
      .map(([action,name],i) => ({ action, name, primary:i===0 })))

    let timer
    async function guard(fn, modal=false) {
      if (busy.value) return
      busy.value = true
      const message = modal ? feedback : error
      message.value = ''
      try {
        await fn()
      } catch (e) {
        message.value = e.message
      } finally {
        busy.value = false
        clearTimeout(timer)
        if (state.value.status === 'running') {
          timer = setTimeout(() => guard(() => refresh(state.value.task_id)),2000)
        }
      }
    }

    async function refresh(id) {
      const list = await api('tasks')
      recent.value = list
      if (!list.length) {
        task.value = null
        logs.value = []
        return
      }
      if (!list.some(item => item.task_id === id)) id = list[0].task_id
      const [snapshot, events] = await Promise.all([api('tasks/'+id), api('tasks/'+id+'/events')])
      task.value = snapshot
      logs.value = events
      localStorage.setItem('reqmind',id)
      await nextTick()
      window.dispatchEvent(new CustomEvent('reqmind:task',{detail:structuredClone(snapshot)}))
    }

    function command(action, extra={}) {
      const {task_id,revision} = state.value
      return guard(async () => {
        await api('tasks/'+task_id+'/commands',{revision,action,...extra})
        await refresh(task_id)
      })
    }

    function act(action) {
      const s = state.value
      if (action === 'supplement') {
        const example = {...config.value.sample.sources[0],source_id:'S-'+Date.now()}
        const raw = prompt('填写 Source JSON',pretty(example))
        if (!raw) return
        try { return command(action,{source:JSON.parse(raw)}) }
        catch { error.value = '请检查来源 JSON 格式' }
        return
      }
      if (action === 'answer') {
        const text = prompt(s.pending)?.trim()
        if (text) return command(action,{issue_id:s.issue_id,text})
        return
      }
      if (action === 'approve' || action === 'reject') {
        const reviewer = prompt('审核人')?.trim()
        if (!reviewer) return
        if (action === 'approve') return command(action,{reviewer})
        const text = prompt('退回原因')?.trim()
        if (text) return command(action,{reviewer,text})
        return
      }
      return command(action)
    }

    function openDialog(dialog) {
      feedback.value = ''
      dialog.showModal()
    }

    async function createTask() {
      const sources = JSON.parse(draft.sources)
      if (!Array.isArray(sources) || !sources[0]) throw Error('请至少填写一条来源')
      const attachment = file.value.files[0]
      if (attachment) {
        const upload = new FormData()
        upload.append('file',attachment)
        sources[0].file_id = (await api('files',upload)).file_id
      }
      const created = await api('tasks',{...draft,sources})
      file.value.value = ''
      create.value.close()
      try { await refresh(created.state.task_id) }
      catch (e) { error.value = '任务已创建，请刷新。'+e.message }
    }

    async function submitCopy() {
      const receipt = await api('sandbox/submissions',copy)
      feedback.value = (receipt.duplicate?'重复提交，原回执 ':'已接收 ')+receipt.receipt_id
    }

    function exportLogs() {
      const link = document.createElement('a')
      link.href = URL.createObjectURL(new Blob([pretty(logs.value)],{type:'application/json'}))
      link.download = state.value.task_id+'.json'
      link.click()
      setTimeout(() => URL.revokeObjectURL(link.href),1000)
    }

    onMounted(() => guard(async () => {
      config.value = await api('platform')
      const sample = config.value.sample
      Object.assign(draft,{...sample,sources:pretty(sample.sources)})
      for (const name of config.value.modules) {
        try { await import('/ui/modules/'+name+'/entry.js') }
        catch { error.value = '界面模块加载失败 · '+name }
      }
      await refresh(localStorage.getItem('reqmind'))
    }))
    onUnmounted(() => clearTimeout(timer))
    return { config, steps, labels, task, logs, recent, state, pending, actions, grouped,
      busy, error, feedback, create, sheet, file, draft, copy, pretty, guard, refresh,
      act, command, openDialog, createTask, submitCopy, exportLogs }
  }
}).mount('#app')
