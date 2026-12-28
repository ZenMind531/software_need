# C 需求面板

独立演示按 [后端说明](../../../backend/modules/c_analysis/README.md) 启动。index.html 仅用于离线演示，B 集成时只引入 panel.js。组件使用 Shadow DOM 隔离样式，无第三方依赖。

```js
import { renderPanel } from './panel.js'

// host 是专用 div。task 是 GET /tasks/{task_id} 返回的快照。
// submitCommand 由 B 提供，将 Command 提交给 A，返回更新的 Task。
renderPanel(host, task, command => submitCommand(task.state.task_id, command))
```

每次重读任务后重新调用 renderPanel。Vue 3 可在 onMounted 和任务更新时传入 ref 对应的 DOM 节点。省略回调为只读模式。仅在 needs_answer 时展示对应表单，提交包含 revision、action、issue_id、text。409 时回调抛出可公开的错误提示，由 B 重读后让用户核对，组件不自动重试。下一步 run 或 step 仍由 B 触发。仅展示 D 已分配的追踪编号，不发送审核或模型请求。
