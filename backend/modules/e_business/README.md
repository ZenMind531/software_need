# E 服装电商业务模块

## 在 B 的工作台运行

需要包含 B 的 backend/main.py 及 shared/platform.py 的工作树。以下命令在仓库根目录运行，使用独立虚拟环境。联调包已经包含未修改的 B 代码。

~~~powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r backend/requirements.txt -r backend/modules/e_business/requirements.txt
.\backend\modules\e_business\start_platform.cmd
~~~

在 http://127.0.0.1:8876/ 新建或选择任务。打开步骤结果下方的「E　商品文案与图片处理」。任务号由平台提供。关闭面板、刷新同一任务保留当前内容，切换任务前请导出结果。演示脚本仅在当前进程启用 B 的演示模式、模拟模型和 E 路由，使用 var/e_business 下的两份独立测试库。启动不会改变团队 .env。

已有 B 服务时，将 backend.modules.e_business.app 追加到 REQ_ROUTERS，保留其他组员的模块名，安装本目录 requirements.txt 并重启。B 通过 entry.js 自动发现前端。router 提供 /business 下的五个 POST 和 /business/local 下的辅助接口。/api/v1 前缀由 B 挂载时统一添加。业务字段和 OpenAPI 说明从 contracts/openapi.yaml 读取。E 的自定义路由只处理自身异常。

## 单独运行 E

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

## 网关与数据

- 平台内运行时，文件上传和读取沿用 B 的会话鉴权，填报使用 /sandbox/submissions。E 的后端经 B 鉴权后调用 gateway.invoke。网关按任务写日志，浏览器不需要密钥。B 的 MODEL_MODE=mock 时文案来自 copybook.txt，图片按预置标签或文件名选取，填报会写入 B 当前使用的测试库。模拟响应不代表视觉识别准确率。
- 正式模式由 B 配置 MODEL_MODE=live 和上游服务，E 的提示词在 rules.py 和 app.py。未获授权的资料不可外发。仅在团队测试环境操作。D 的版本、结果路由未挂载时不会虚构登记成功。
- 跨进程运行时，在 E 启动前设置 E_API 为 B 的完整接口前缀（例如 http://127.0.0.1:8000/api/v1），两个后端环境变量 INTERNAL_TOKEN 须一致。只向受信任的 B 地址发送文件和模型请求，不把令牌放进页面或仓库。跨进程模式拒收 mock 作为正式模型结果。切换环境应分别指定 E_DB。
- 未配置 E_API 的独立模式只使用本地数据和模拟回执。运行记录保存在 E_DB，默认为 var/e_business/store.sqlite。当前为单机教学版本，勿公开部署。AI 辅助编写代码、提示词、样例及测试。真实用户反馈和客户素材授权须另外核实。
