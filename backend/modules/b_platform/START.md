# ReqMind 工作台 · B 组联调

仓库根目录使用 Python 3.11 或 3.12。技术栈为 Vue 3 + FastAPI + SQLite。前端使用 Vue 3 组合式 API 和浏览器 ES 模块，无需安装 Node.js 或启动单独的前端服务。PowerShell 首次启动执行

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r backend/requirements.txt
.\.venv\Scripts\python.exe -m uvicorn backend.main:app --host 127.0.0.1 --port 8000
```

再次运行只需最后一行。打开 http://127.0.0.1:8000 ，按 Ctrl+C 停止。仅供单机课程联调，单进程运行。任务列表、日志和填报页由同一台电脑的使用者共享，不提供多用户隔离。不要公开部署或录入真实个人信息。

## Vue 3 前端

工作台位于 frontend/modules/b_platform。index.html 定义 Vue 模板，app.js 管理任务状态、接口调用和日志组件。随项目提供 npm 包 vue@3.5.32 中的 dist/vue.esm-browser.prod.js 和 MIT 授权文件 Vue-LICENSE.txt。两者均来自该版本发行包，更新时请一并替换。各组员可在自己的 entry.js 中从 ../b_platform/vue.esm-browser.prod.js 导入 createApp，在 #extensions 下创建独立挂载点。

## 演示与验收

默认 REQ_DEMO=1，模拟 A 的命令响应，仅用于页面联调。新建任务使用仓库 TaskCreate.json 的仿真选图规则。创建后单击导入，模拟一次失败并重试，检查任务编号保持一致。点击一键运行，回答“颜色图不得复用主图”，再次运行后审核。退回可修订，批准后执行验证。展开步骤结果和通信日志，导出 JSON。模拟审核不产生正式版本或真实业务结果。仅上传文件且不提供 text 时，模拟检索会要求补充一条新编号的文字来源。

测试填报使用仿真批次 B01 和 Excel 第 2 行，填入 50 至 65 字并确认授权。相同内容再次提交应返回原回执，改动文案后重交应返回 409。E 提交前检查 valid，B 检查授权、长度、行号并去重。

## 切换到组员模块

复制根目录 .env.example 为 .env，设置 REQ_DEMO=0 并重启。演示和正式默认分别使用 var/demo.sqlite 与 var/platform.sqlite。自定义 REQ_DB 时请自行区分。未注册 A 时命令接口会返回 404。不要同时挂载两套命令路由。

- 后端模块导出 FastAPI APIRouter 对象 router，路径不含 /api/v1。用 REQ_ROUTERS 指定逗号分隔的 Python 模块名，例如 backend.modules.a_agent.routes。由 A 提供 POST /tasks/{task_id}/commands。D 的内部审核写入不要挂到公开路由。
- 从 backend.shared.platform 导入 load(task_id)、save(task, expected_revision)、append_event(event)、read_file(file_id)、db()。save 接受原修订号并返回加一后的快照。A、D 负责业务状态校验与终态保护。事件传 Event 字典，省略 event_id、request_id、at 时自动补齐。日志会遮盖常见密钥、邮箱、手机号等，非结构化文本仍需人工脱敏。read_file 返回名称、类型和字节。文件上限 20 MB。
- 前端在自己的 frontend/modules/目录名/entry.js 注册 window 的 reqmind:task 事件，读取 event.detail 快照，向 #extensions 挂载本模块独立容器。重复触发时更新已有容器。页面只向 A 发命令，按返回的状态显示待办。
- 同进程从 backend.modules.b_platform.gateway 导入 invoke，传入 ModelIn 字典。跨进程调用 POST /api/v1/model/invoke 需设置随机 INTERNAL_TOKEN 并通过 Authorization: Bearer 传递。文件接口接受同一内部令牌或首页的本地会话。不要将令牌写入前端。
- MODEL_MODE 默认 mock。真实联调需设置 live、MODEL_NAME、MODEL_KEY、MODEL_URL（完整 HTTPS Chat Completions 地址）。只向已授权服务传送可外发的提示词、证据及图片。模型附件支持 PNG、JPEG、WebP。调用失败时按 request_id 查事件，由 A 控制重试。禁止提交 .env、数据库、真实日志和密钥。

## 测试

在已安装依赖的环境运行 python -m unittest discover -s tests/b_platform -v。可选安装 playwright 和本机 Chrome，PowerShell 设置 $env:UI_TEST='1' 后执行同一命令，可额外验证页面。测试使用临时数据库和模拟上游响应，不发起真实模型请求。

## AI 使用说明

使用 ChatGPT 辅助编写平台代码、演示适配器和测试。开发要求为依据五人接口规范实现 B 的独立分支、验证工作流并准备合并请求。业务提示词由 A、C、E 维护。
