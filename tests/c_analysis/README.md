# C 模块验证与角色评审

在仓库根目录运行，Python 3.10+ 和 Node.js 22.7+，无需联网或安装依赖。

```powershell
python -B -m unittest discover -s tests/c_analysis -v
node --test tests/c_analysis/panel.test.mjs
```

cases.json 存放三组 ExtractIn。handoff.json 是规则演示生成的两组输入和 Draft，第一组另附人工答复后的规划快照。示例中的 score 和来源编号为演示值，仿真访谈与质量指标的构造依据记录在 locator。不得将仿真记录算作真实评审。

| 场景 | 操作 | 验收点 |
|---|---|---|
| 原话歧义 | 使用仓库 ExtractIn.json，再带回 Command.answer 的 issue_id 与 text | I01 从 open 变为 resolved，保留原话，FR-01 从 wont 变为 must，confirmed 仍为 false |
| 文案字数 | 取 cases.json 第 1 项 | BR-02 包含 49、50、65、66 四个边界 |
| 冲突与取舍 | 取第 2 项 | 相反规则引用两个证据编号，不能一同纳入首版 |
| 资源限制 | 取第 3 项，容量从 2 改为 1 | 保留文件保护硬约束，暂缓质量项，五要素不丢失 |
| 失败恢复 | 缺少证据、未知答复、错误网关返回 | 分别返回 422、404、503，保留原输入 |

后端测试覆盖本地 HTTP、静态资源、网关替身、字段检查、依赖、容量及答复重放。前端用 Node 和 DOM 替身检查命令、错误处理、安全展示与版本追踪，不代替真实浏览器联调。

## 待组织的角色评审

运营核对“下面”及计数口径，E 核对缺图和重复执行，A 核对补证与暂停，B 核对旧修订号，D 核对版本和测试关联。评审记录逐项填写日期、角色、任务号、需求号、原始反馈、结论、修订前后差异、复测结果及证据位置。保留真实答复，未执行项留空。

AI 使用说明：本模块由 Codex 协助编写规则、页面、测试和文档。离线样例没有调用真实模型。运行时提示词保存在后端 PROMPT 中。需由组员复核需求含义和验收条件，真实日志由接入 B 后的脱敏事件提供。

## 跨模块测试

安装工作台依赖后，运行原 Python 测试发现命令会同时执行 test_platform_link.py。测试使用临时 SQLite、实际 A 检索与命令处理、B 网关和 C 客户端，覆盖旧修订、人工澄清、失败重试及待审核边界。live 报文测试替换 HTTP 传输，不访问外部模型。

```powershell
node --test tests/c_analysis/entry.test.mjs tests/c_analysis/panel.test.mjs
python -B -m backend.modules.c_analysis.workbench --check
```

第一条用 DOM 替身验证插件挂载与提交。第二条启动临时 B 工作台，以 HTTP 创建样例任务、答复并运行至待审核，结束后释放数据库。真实浏览器验收步骤见后端说明。
