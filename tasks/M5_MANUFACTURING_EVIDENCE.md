# M5.6 制造回答的工具证据门槛

状态：Done（本地验收完成）

## 背景与范围

M5.4 的 DeepSeek 适配器可直接返回 `FinalAnswer`。当前 Agent Loop 会保存并展示该文本，即使本轮没有调用制造工具；系统提示模型“不要编造”不能作为业务事实校验。M2 的 Excel 下载已有工具快照门槛，文字回答仍存在缺口。本切片先约束可由代码明确识别的 `生产日报 YYYY-MM-DD [产线]`、`生产分析 YYYY-MM-DD [产线]` 和已有的精确“那昨天呢？”追问。任意自然语言制造意图的识别和真实模型在线效果不在本切片的验收声明内。

## 验收标准

1. 外部模型处理上述明确命令时，最终回答前必须有同类工具、同日期、同产线的已完成结果；未调用工具、调用错误工具或参数不匹配时，Run 以受控错误失败，不保存未核实的模型答案。
2. 有匹配结果时，从本次工具结果快照确定性生成日报或分析文本。模型生成的数字不进入最终回答；分析审批和 Excel 仍基于同一工具快照。
3. Worker 步骤重放遇到已保存的模型回答时重新核对证据；不重复执行只读工具，不以新模型结果覆盖旧 Step。规则演示与普通非制造输入保持现有行为。
4. Harness Core 只认识可注入的回答策略端口，不导入制造服务。API、租户、审批、Redis 与数据库模式不需要更改。
5. 单元测试覆盖缺证据、错证据、正确快照、重放和规则路径；真实 PostgreSQL/Compose 的规则闭环回归通过。运行项目质量命令并记录实际结果。

## 文件、依赖与风险计划

| 文件 | 计划 |
| --- | --- |
| `harness_core/application/ports.py`、`runtime/agent_loop.py` | 增加可选的完成前回答策略，在首次完成和保存 Step 重放时验证。 |
| `forgeagent_worker/manufacturing_queries.py`、`manufacturing_demo.py`、`manufacturing_evidence.py`、`main.py` | 共用固定命令解析和确定性格式化；仅外部模型绑定装配证据策略。 |
| `backend/tests/unit/`、`backend/tests/integration/` | 假模型覆盖工具证据与状态；现有真实数据库测试和 Compose 回归覆盖审批恢复。 |
| `docs/`、`README.md`、`tasks/TODO.md` | 记录行为边界、架构决策和实际测试。 |

风险：精确命令门槛不能自动识别自由文本中的制造事实请求；已有外部 Run 的旧模型 Step 可能没有可验证工具证据，恢复时应安全失败。工具结果格式损坏时不得生成看似有效的回答。M5.4 的真实 DeepSeek 在线契约仍待单独验收。

## 开发报告

### 修改与决策

- `FinalAnswerPolicy` 作为 Harness Core 的同步端口，由 Agent Loop 在保存成功的 Model Step 前调用；重放历史 Model Step 时重新应用，并要求已存文本与策略生成的文本一致。失败只记录异常类型，不写入模型原始答案。
- Worker 只给 DeepSeek 绑定装配 `ManufacturingEvidencePolicy`。规则模型与该策略共用固定命令解析和确定性日报、分析格式化；普通输入不触发此门槛。
- 策略核对工具名、调用日期与产线、结果日期与显式产线字段以及快照结构。有匹配结果时，交付文本由工具快照生成。固定分析命令仅允许一份分析 Tool 结果；固定日报命令若夹带分析 Tool 结果则失败，避免 Excel 使用另一份快照或绕过审批。
- Worker 在批准旧外部 Run 时，先重放已保存的 Tool/Model Step 并核对审批草稿，再推进 LangGraph 检查点；已完成的只读 Tool 不重复执行。数据库模式和 API 协议没有变更。

### 实际验证

| 命令或检查 | 结果 |
| --- | --- |
| `make lint` | 通过：Ruff 检查及格式检查、前端 ESLint。 |
| `make typecheck` | 通过：Mypy 检查 80 个源码文件、前端 `vue-tsc`。 |
| `make test` | 通过：后端单元/契约 183 项，集成测试按门槛跳过 36 项；前端 51 项。 |
| `make test-integration` | 通过：真实 PostgreSQL 集成测试 36 项。 |
| `make eval` | 通过：规则演示 M3 4/4，M4.2 5/5；不涉及真实模型质量。 |
| `cd frontend && npm run build` | 通过：TypeScript 检查与 Vite 生产构建。 |
| `docker compose --profile app up -d --build worker` | 通过：新 Worker 镜像构建并启动。 |
| Compose 规则闭环 | 临时规则分析 Run 通过 Redis 入队，进入待审批；批准后恢复为 `completed`，保存 Tool/Model 两条 Step，从该 Tool 快照生成 6844 字节 Excel。临时 Run 与检查点已清理。 |

### 边界与后续

- 离线假外部模型测试证明指定状态和证据约束；本轮未进行真实 DeepSeek 在线调用或质量评估，M5.4 的在线契约与基线仍需独立验收。
- 只有明确固定命令和精确追问受此门槛约束。自由文本制造意图、真实数据细粒度授权及外发治理仍需后续设计。
- 分支：`codex/m5-manufacturing-evidence`；变更提交见该分支 Git 历史。
