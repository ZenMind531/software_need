# C 模块 · 需求抽取、分析与规划

从仓库根目录运行。离线演示只用 Python 3.10+ 标准库，不安装或修改公共依赖。

```powershell
python -B -m backend.modules.c_analysis.server
```

也可双击 frontend/modules/c_analysis/start.cmd。自检通过后自动打开浏览器，端口动态分配，请以本次终端显示的地址为准。第一条为组内颜色图样例。展开原文，输入“仿真假设，优先采用侧面图”，查看暂缓项转入必须做。切换“文件保护”，把首版容量改为 1 条，再看质量项的取舍理由。页面仅在内存模拟任务与修订号，刷新即清空，Ctrl+C 结束。测试与交接样例见 [C 测试说明](../../../tests/c_analysis/README.md)。

## 给 A 和 B 的调用说明

```python
from backend.modules.c_analysis import extract, analyze, plan, clarify

# payload 是 ExtractIn。无命中时 A 应先转 needs_evidence。
draft = extract(payload)  # 本地规则。联调时传 invoke=b_model_invoke
checked = analyze(draft)
# 若有 open 问题，A 暂停并保存快照。收到答复后将 issue_id、text 放进
# ExtractIn.answers 重新抽取，或用 clarify(checked, answers) 保留已有快照。
recommended = plan(dict(checked, resource_limit="最多 8 条"))
```

三个函数均返回 Draft，按值处理，不写共享数据库，不递增任务修订号。抽取阶段预先检测问题以匹配回传答案。再次分析不重复追加同一问题。A 保存每次命令的结果并处理状态。缺失来源需要重新检索，不能用口头答复补作证据。涉及冲突、重复或循环的条目即使收到答复也须修订草稿、消除矛盾后重新分析。D 核对原文、未决项和范围后才能发布。

B 可在已有 FastAPI 应用中调用以下函数。不要同时启动演示服务来承担任务写入。

```python
from backend.modules.c_analysis.server import register
register(app, invoke=b_model_invoke)
# 已有 /api/v1 前缀的 APIRouter 改传 prefix="/requirements/"
```

| POST 路径 | 输入 | 输出 |
|---|---|---|
| /api/v1/requirements/extract | ExtractIn | Draft |
| /api/v1/requirements/analyze | Draft | Draft |
| /api/v1/requirements/plan | Draft | Draft |

同步网关函数接收 ModelIn，返回 ModelOut。提示词在 __init__.py 的 PROMPT，agent 为 C，默认不携带个人资料、文件路径或密钥。B 控制模型参数、脱敏与事件记录。模型异常或伪造证据编号时返回 503，不悄悄替换成规则结果。工具拒绝已批准输入，不改原版本。错误体遵循 Error，独立运行时使用本地请求编号，接入 B 时由公共层关联请求。正式验收仍需 B 网关、A 的检索和 D 的发布联测。

## 需求字段表

| 业务含义 | 字段或来源 | 填写规则 |
|---|---|---|
| 所属任务及修订 | Draft.task_id、Task.state.revision | C 保留任务号，由 B 保存修订 |
| 需求编号、类型 | requirement_id、type | FR 功能，BR 业务规则，NFR 质量约束。EV01 对应 FR-01，普通编号由证据 ID 派生 |
| 原话及位置 | evidence_ids → Evidence.quote、source_id、source_version、locator | 原文跟随检索快照保存。演示同时保留在 constraints，答复不得覆盖 |
| 角色、描述 | role、description | 明确使用者和可观察行为 |
| 推断与答复 | interpretation、Issue.answer | 区分模型或规则建议与人工答复 |
| 约束、前置和影响 | constraints、dependencies、impact | 前置填需求编号，影响填业务范围 |
| 问题记录 | issue_id、kind、question、reason、options、status | 关联 evidence_ids 和 requirement_ids，open 待答，resolved 留原答复 |
| 验收条件 | acceptance | 给出输入、预期结果及异常情形 |
| 质量五要素 | quality.condition、metric、threshold、method、basis | NFR 必填。没有依据时要求补证，不自定数字 |
| 首版规划 | resource_limit、priority、rationale | 容量以条计，可用“最多 8 条”。自由文本由人核算 |
| 确认、测试和版本 | confirmed、test_ids、Release.version | C 返回 false，D 分配测试和正式版本，不在 Draft 自增版本 |

## 两条填写示例

**FR-01　颜色图排重**　来源为组内仿真材料 S01 v1，颜色图规则第 1 行，EV01。原文见 contracts/examples/ExtractIn.json，构造依据见 Task.json。商品运营选择颜色图时排除已用主图，影响图片选择，无前置需求。图甲已作主图时应选符合条件的乙，拿走乙后应报缺图。“下面”产生 I01，未答时暂缓。用 Command.answer.json 中的模拟答复澄清后建议 must。仍未批准，测试编号待 D 登记。

**BR-02　文案字数边界**　来源为分工计划第 4 页作业一，示例编号 S02 v1，EV02。原话“目标为50–65 字，说明计数方法，过滤营销、夸大及无事实依据的内容。”本条只覆盖商品运营的字数校验，无前置需求，影响文案校验。49 和 66 字不通过，50 和 65 字通过。建议 must，待 D 审核。空格、标点的计数口径须与 E 核对，不能据此推定其他合规项已通过。

## 功能流程与限制

```mermaid
flowchart TD
  A[接收问题与引文] --> B{来源充分吗}
  B -->|否| C[退回 A 补充证据]
  C --> A
  B -->|是| D[生成候选并检查六类问题]
  D --> E{有未决项吗}
  E -->|有| F[展示原话与选项]
  F --> G[记录答复或修订材料]
  G --> D
  E -->|无| H[核对前置项和容量]
  H --> I[输出首版建议供 D 审核]
```

规划先排除阻塞项，再按硬约束、普通目标、可选增强分配容量。前置项与依赖它的需求一起计入，容量不足则暂缓。排序结果不代表批准。A 应保证同一证据编号对应同一业务含义，复合规则尽量按单条拆分。当前每段最多生成一项，规则模式只覆盖示例及部分固定表达，冲突检测聚焦颜色图复用和同指标阈值差异，不能替代角色评审。

## A/B/C 联调入口

Windows 双击 frontend/modules/c_analysis/start-workbench.cmd。建议 Python 3.11。首次启动将使用 C 目录下独立的 .venv，按 B 的 backend/requirements.txt 安装依赖，并满足 A 的 pydantic>=2.11 约束。先用临时数据库运行 HTTP 自检，通过后才启动工作台。启动失败时保留终端错误。原来的 start.cmd 仍只运行 C 的离线样例。

已有依赖的环境可以在仓库根目录运行

```powershell
python -B -m backend.modules.c_analysis.workbench --check
python -B -m backend.modules.c_analysis.workbench
```

1. 在工作台用内置颜色图样例新建任务，点击“一键运行”。A 负责建库及检索，C 面板显示原文和待澄清项。
2. 在 C 面板输入“优先侧面图”并记录答复，等待 B 刷新，再点“一键运行”。检查 FR 的 must 建议、证据编号、两次网关事件及 revision=3。
3. 到 needs_review 即停止。D 尚未接入，批准和退回会返回 503，不会创建模拟发布版本。启动器禁用 B 演示命令，独立任务库及知识库位于 C 后端 var 目录，未更改公共配置。

A 可直接将 integration.AnalysisClient() 注入 AgentService 的 analysis_client，任务必须已登记在 B。联调启动器仅在专用进程中临时提供命令路由，正式集成请使用 A 的路由，避免重复注册。B 如需内部 HTTP 工具，REQ_ROUTERS 加入 backend.modules.c_analysis.routes，需通过 B 的 internal 鉴权。C 面板只走任务命令。

一键脚本固定 MODEL_MODE=mock。B 网关记录模拟回执，C 使用本地规则生成候选。真实模型须由组内配置 B 的 MODEL_URL、MODEL_KEY、MODEL_NAME，在进程环境中明确设置 MODEL_MODE=live 后运行上述第二条 Python 命令。仅使用获准发送的材料，真实失败不会回落至模拟。不要将密钥写入仓库。
