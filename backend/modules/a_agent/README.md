# A 模块 · RAG 知识库与证据检索

第一阶段只提供建库和检索。报文以 [OpenAPI 3.1](../../../contracts/openapi.yaml) 为准，职责见[五人接口规范](../../../docs/五人接口规范.md)。服务不写 B 的任务快照或修订号，不注册命令路由。默认使用 SQLite 和本地 TF-IDF，无需 API Key 或联网。

## 本地运行

在 `backend/modules/a_agent` 下使用已有的 Python 3.11 和 uv 环境。pytest 的测试目录和仓库导入路径由本模块 `pyproject.toml` 指定。

```powershell
uv run ruff check
uv run ruff check --config pyproject.toml ../../../tests/a_agent
uv run pytest
```

在仓库根目录运行以下 PowerShell 示例。它读取仓库中的教学数据，使用独立内存库，演示第二阶段 Agent 如何把命中的原文交给 C。

```powershell
@'
import json
from pathlib import Path
from backend.modules.a_agent import ExtractIn, IndexRequest, KnowledgeService, Query

examples = Path("contracts/examples")
request = IndexRequest.model_validate_json((examples / "IndexRequest.json").read_bytes())
with KnowledgeService(":memory:") as rag:
    index = rag.index(request)
    payload = json.loads((examples / "Query.json").read_bytes())
    query = Query(**{**payload, "index_id": index.index_id})
    result = rag.search(query)
    if result.missing:
        print(result.follow_up)
    else:
        handoff = ExtractIn(task_id=query.task_id, question=query.question, evidence=result.evidence)
        print(handoff.model_dump_json(exclude_none=True, indent=2))
'@ | uv run --project backend/modules/a_agent python -X utf8 -
```

缺证据时将 `follow_up` 交还调用方，等待补料。`ExtractIn.evidence` 至少需要一条，缺口分支不调用 C。后续 supplement 可用原 `task_id` 只提交新增或替换的资料，再用原 `index_id` 检索。

## 同进程入口与 B 的路由

从 `backend.modules.a_agent` 导入 `KnowledgeService`、`KnowledgeError`、`handlers` 和契约模型。每个进程可共用一个服务实例，退出时调用 `close()` 或使用上下文管理器。

| B 挂载的 POST 路径 | 同进程方法 | 直接返回 |
| --- | --- | --- |
| `/api/v1/knowledge/index` | `index(payload: IndexRequest \| dict, *, request_id=None, event_id=None)` | `IndexResult` |
| `/api/v1/knowledge/search` | `search(payload: Query \| dict, *, request_id=None, event_id=None)` | `SearchResult` |

`handlers(service)` 返回不含 `/api/v1` 前缀的路径到绑定方法的映射。B 负责授权、任务检查和分配共享编号。下面的适配示例放在 B 的已有应用中使用，`router` 带统一前缀，`new_event_id` 由 B 提供，`request.state.request_id` 由其中间件填入。FastAPI 无需安装在 A 的环境中。

```python
from fastapi import Body, Request
from fastapi.responses import JSONResponse
from backend.modules.a_agent import KnowledgeError, handlers


def register_knowledge(router, service, new_event_id):
    def endpoint_for(handler):
        def post(request: Request, body: object = Body(...)):
            try:
                result = handler(body, request_id=request.state.request_id, event_id=new_event_id())
            except KnowledgeError as exc:
                return JSONResponse(status_code=exc.status_code, content=exc.to_error().to_dict())
            return JSONResponse(status_code=200, content=result.to_dict())

        return post

    for path, handler in handlers(service).items():
        router.add_api_route(path, endpoint_for(handler), methods=["POST"], name=handler.__name__)
```

成功体直接返回对象。语义冲突返回 400，未知任务或索引返回 404，字段错误返回 422，任务服务、数据库、向量或模型服务不可用返回可重试的 503。对 HTTP 框架在进入 handler 前拒绝的请求（如损坏的 JSON），由 B 的统一异常处理器转换为 `Error`。

### 构造参数和端口

| 参数 | 接口与默认行为 |
| --- | --- |
| `db_path` | 模块内 `var/a_agent_rag.sqlite3`，可传文件路径或 `":memory:"` |
| `task_exists` | `(task_id: str) -> bool`。B 应接入任务查询，未知任务返回 False。离线时首次建库接受调用方提供的任务号，检索要求本地已建库 |
| `file_reader` | `FileReader.read(file_id: str) -> FileContent`，包含 `content: bytes \| str` 和 `media_type: str`。默认 `MemoryFileReader`，不把文件号当成本地路径 |
| `decoders` | MIME 类型到 `(bytes \| str) -> str` 的映射。Excel 可注入解码器，按原行序输出文本并标明 `kind="sheet"`。内置解析器不读取二进制工作簿 |
| `model_gateway` | `ModelGateway.invoke(request: ModelIn) -> ModelOut`。默认关闭，命中只返回证据。`MockModelGateway` 逐字返回第一条引文，`mode="mock"` |
| `event_sink` | `EventSink.append_event(event: Event) -> None`。默认 `MemoryEventSink.events` 仅供本地检查。B 可注入日志适配器，并传入每次调用的 `request_id` 与 `event_id`，省略时使用本地 UUID |
| `embedder` | `Embedder.embed(texts: Sequence[str]) -> Sequence[Vector]`，按序返回切片和最后一个查询的向量。`Vector` 是维度名或整数下标到数值的映射，稠密向量可用 `dict(enumerate(values))` 接入 |
| `threshold` | 默认 0.29，可设为 (0, 1]。该值由教学样例和弱匹配回归用例选取，接入新向量模型后应重新评估 |

## 实现与边界

- `schemas.py`、`errors.py` 定义严格 Pydantic v2 契约与 `KnowledgeError`。可选值省略，显式 null 会被拒绝。`to_dict()` 和 `model_dump_json()` 均省略未提供的可选字段。
- `parser.py`、`chunker.py` 优先使用正文，否则读取 UTF-8 文本、Markdown、JSON、CSV 或 TSV。JSON 只做语法验证，保留原格式。短正文保留一块，长正文沿行和句末切分，单块最多 320 字符。表格按物理行编号，表头为第 1 行，多行引号字段仍按物理行定位。单块保留原定位，多块附加 `#段N` 或 `#行N`。引文直接截取原文。
- `store.py` 管理 `indexes`（唯一任务、稳定 IDX、下一证据号）、`sources`（任务和资料号、版本、正文摘要）、`chunks`（任务内 EV 序号、资料号、定位、引文）。版本由资料表关联得到。索引号在库内唯一，证据号在任务内唯一，引用时保留任务号。写事务使用 `BEGIN IMMEDIATE`，撤回和换版通过外键级联移除旧切片，计数器一并提交或回滚。读事务在同一快照中检查归属并取出切片。
- 同版本、同正文和相同切分的资料重复导入保留 EV，允许更新定位。改正文、换版本或撤回后重建均使用新号。`indexed` 包含幂等成功的资料数。无法解析的单条资料进入 `failed_ids`，失败的更新保留原版本。整批解析失败时也可以返回空索引。`sources` 不能空，撤回需与至少一条其他资料同批提交，允许重交未变的保留资料。未知撤回号按无操作处理。
- `FileReader.read` 找不到文件、编码损坏和不支持的格式按单条失败处理。超时、连接故障或上游明确返回 503 时，服务在写入前中止整批操作，用本次请求编号返回可重试的 `503 UNAVAILABLE`，不执行同批的撤回。
- `retriever.py` 根据当前任务的资料提取中文二元词项。查询先处理疑问词和常见量词，再按语料中的最长连续片段划分词项。保留未匹配的属性词，避免把“主图怎么定价”简化成“主图”。需求编号和数值区间分开校验，同类至少命中一个。`50-65`、`50~65` 和 `50 到 65` 等写法在检索时统一，返回的引文保持原样。
- 排序分数由 40% 归一化 BM25、25% 查询词覆盖率和 35% 向量余弦相似度组成。多词问题至少匹配两个词项才计入词法分，单词问题命中一个即可。向量分独立保留，默认用本地 TF-IDF。按分数降序、证据序号升序，过滤低分后取前 `top_k` 条。每次查询重新计算任务内统计量，适用于课程规模资料。
- `rag_service.py`、`ports.py`、`events.py` 负责调用编排、依赖注入和事件。无可靠证据时返回空列表、`missing=true` 和补料建议，跳过模型并省略 `answer`。启用模型后只接受证据中的完整句子或整段原文，其他输出回退到首条引文。事件只记录计数、分支、耗时、编号和错误码等摘要，不记录问题、原文、人员或模型正文。疑似凭据、手机和邮箱在标识字段中替换为 `[REDACTED]`。日志端口失败只发出无正文告警，避免已提交的建库被误判为失败。
