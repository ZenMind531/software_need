import {renderPanel} from './panel.js'

// B emits a fresh snapshot after every successful command.
export function mountTask(task) {
  const root = document.getElementById('extensions')
  if (!root || !task?.state) return
  let host = root.querySelector('#c-analysis')
  if (!host) {
    host = document.createElement('div')
    host.id = 'c-analysis'
    root.append(host)
  }
  host.currentTask = task
  const {task_id, revision, issue_id} = task.state
  renderPanel(host, task, async command => {
    const refresh = document.getElementById('refresh')
    if (refresh?.disabled || host.currentTask !== task ||
        command.revision !== revision || command.issue_id !== issue_id) {
      throw Error('任务已变化或正在执行，请刷新后再核对。')
    }
    const response = await fetch('/api/v1/tasks/' + encodeURIComponent(task_id) + '/commands', {
      method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(command)
    })
    const result = await response.json()
    if (!response.ok) {
      throw Error(response.status === 409 ? '任务已更新，请刷新后重新确认答复。' :
        result.message || '提交失败，请核对任务状态。')
    }
    if (host.currentTask !== task) return
    if (refresh && !refresh.disabled) refresh.click()
    return result
  })
}

if (typeof window !== 'undefined') {
  window.addEventListener('reqmind:task', event => mountTask(event.detail))
}
