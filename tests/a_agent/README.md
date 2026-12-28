# A 模块测试

在 `backend/modules/a_agent` 中执行 `uv run pytest`。测试直接读取仓库 [OpenAPI](../../contracts/openapi.yaml) 和 [JSON 示例](../../contracts/examples/)，数据库使用内存或 pytest 临时目录。无需 API Key。运行命令和对接示例见[模块说明](../../backend/modules/a_agent/README.md)。

- `conftest.py` 提供独立示例、资料工厂与服务实例。
- `test_contracts.py` 校验全部静态示例、严格模型、两个 POST 的返回值、错误、事件和交给 C 的证据。
- `test_rag_index.py` 验证解析、编号、补料、换版、撤回、并发和故障回滚。
- `test_rag_search.py` 验证混合排序、原文定位、缺口、任务隔离、模型约束和日志脱敏。
- `test_agent_workflow.py` 验证完整命令流、原文交接、多轮澄清、审核单次写入、并发、失败恢复、测试结果和事件。
