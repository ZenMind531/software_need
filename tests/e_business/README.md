# E 测试记录

仓库根目录运行以下命令。

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests/e_business -v
```

## 两条带来源的验收样例

| 材料及位置 | 要核对的问题 | 输入与预期 |
|---|---|---|
| data/原始样例数据.xlsx 的 Sheet1!A2，分工计划第 4 页作业一 | 品牌名能否推断性能 | coolmax 对应原行 2，状态 needs_info，不生成性能承诺，不提交。A12、A13、A22 重复但保留三个行号。 |
| 项目1/作业2 描述.txt 的颜色图条款，分工计划第 4 页第一次联调 | 主图能否复用 | 按 contracts/examples/ImageBatch.json 构造甲乙标签，甲已有 used_yz，只能选 F02。移走乙，missing 包含 yc。模拟依据为同一规则，非客户照片。 |

接口输入可用 POST /local/sample 返回的批次调用 /api/v1/business/copy，再把返回值传给 validate。颜色图测试使用 contracts/examples/Release.json 的 TC01。共享示例只展示 yc，七类预览还会报告其他缺口。

本地自动化共 9 项，覆盖真实样表、换列与空值、违规拦截、授权与失败重试、篡改防护、七类映射与重复执行、已有海报与路径、甲乙两次验证、模型网关模拟。实际脱敏事件见 mock-events.json。本机 Edge 无界面测试覆盖按钮与 JSON 下载，30 行中 29 行模拟成功，1 行信息不足。12 张自制 PNG 标签卡生成 18 份副本，再次执行跳过 18 份。使用模拟标签只能验证选图逻辑。

待现场记录：测试人、任务、版本、操作、预期、实际、反馈、修复和复测。尚无真实用户访谈、授权服装照片、B 模型响应或 D 正式回执。
