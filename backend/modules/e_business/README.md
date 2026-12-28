# E 服装电商业务模块

本模块在仓库根目录运行，已用 Windows、Python 3.14 验证。安装依赖后启动单进程服务。

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r backend/modules/e_business/requirements.txt
.\.venv\Scripts\python.exe -m uvicorn backend.modules.e_business.app:app --host 127.0.0.1 --port 8765
```

访问 http://127.0.0.1:8765/ 。本机已有虚拟环境时可双击本目录 start.cmd。无需改 PowerShell 策略。仅供本机教学，未提供多人认证，禁止公网暴露。

## 代码导读

1. read_excel.py 读取 Sheet1 表头，按 Excel 行号生成 row 和 original。只读，不改原文件。
2. app.py 的 process 按原文缓存同批结果。联调时送 B 的模型，离线读取 copybook.txt 中针对课程样表撰写的 25 条示范稿。第 2 行 coolmax 需补成分、结构或规格。修改原文后重新导入新批次。
3. rules.py 的 inspect_text 用 Python len 按 Unicode 码点计数，标点、数字、字母各算一个，空格与换行拒绝。检查营销词、规格、成分和功效。离线仅放行样例库原文与文案配对，未收录的表述须联调核对。样例中有织物结构常识，未经客户确认，不能仅凭本地通过就对外发布。
4. 提交前服务端比对校验快照。SQLite 保存原文、回执、预览与副本。按批次和原行号去重。临时失败显式重试，409 留给人核对。重载样表会创建新批次，重试应留在当前批次。提交到 B 使用其测试网页的接收接口。
5. 图片按一个款式一批上传。相对路径保留，按内容摘要去重。视觉模型给标签，select 函数安排七类目标。海报按上半身、全身、下半身选，有 ya 时整组跳过待确认。颜色图不复用主图，未确认“下面”前暂优先侧面。预览只存映射，确认时重查原图摘要，同批次同目标跳过。单机副本按文件编号保存在 SQLite，页面可下载。
6. 颜色图验证从 Release.traces 读取用例，运行甲乙和移走乙两种情况，分别写 TestResult。第二次使用第一次返回的 revision。遇到冲突停止，由人重读后处理。只适用于预期明确包含甲、乙、缺的课程用例。

## 交给 B 和 D

默认 mock。联调前在启动进程中设置 E_API 为 B 提供的完整接口前缀（如 http://127.0.0.1:8000/api/v1），使用该环境独立的 E_DB 路径。由 B 创建 task_id，再填写任务号。后端访问 /files、/model/invoke、/sandbox/submissions，以及 D 的任务、版本与 results。模型提示词在 rules.py 与 app.py 的核查分支，参数为 task_id、agent=E、prompt，图片另传 file_ids。模型需支持图片和纯 JSON 标签数组。拒收 mock 模型作为正式结果。当前未接入真实服务，不含密钥。

B 可独立运行本服务，并代理 /api/v1/business 下的 excel、copy、validate、images/preview、images/rename 五个 POST。也可将 backend.modules.e_business.app.router 注册至 FastAPI，保留其前缀并注册 Problem 与 RequestValidationError 的处理器 handle。页面另需本模块的 /local 辅助路由，独立服务可直接嵌入。公共字段以 contracts/openapi.yaml 为准。B 的文件服务须确保文件编号不可变并保护原图，E 不调用覆盖或删除。正式图片必须经过授权登记。本地模拟读取预置标签或文件名关键词，不分析真实像素，不能据此报告识别准确率。

本机数据在 var/e_business/store.sqlite，事件在 items 表 kind=event，记录工具、模式、时间、编号及结果，样例见 tests/e_business。原文、文件、回执仅用于本地功能，不提交数据库。正式通信日志由 B 统一记录。AI 辅助编写了代码、离线文案、提示词和测试，正式答辩须由组员复核样本并补充实际用户反馈。
