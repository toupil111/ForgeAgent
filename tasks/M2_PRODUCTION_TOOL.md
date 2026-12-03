# M2 生产日报只读 Tool 与演示 Run

状态：Done（M2 只读 Tool 演示）

## 背景与目标

生产班次查询和 KPI 计算已作为独立业务服务实现，基础交互页也能提交单轮 Run。下一步把该业务能力通过只读 Tool 注册进现有 Harness Core，让明确格式的演示请求经 Agent Loop 调用业务服务并返回日报摘要。自研 Harness Core 不导入制造业务代码。

## 演示请求和验收标准

演示命令：`生产日报 YYYY-MM-DD [产线ID]`，例如 `生产日报 2026-12-01 A`。日期、产线参数由代码解析与 Pydantic Schema 验证；其他输入继续使用 M1 的 `echo` 路径。它是确定性的路由规则，不代表真实模型理解自然语言。

- [x] Tool 只读查询 `DailyReportService`，不复制 KPI 公式；结果包含日期、产线、是否有数据、数量及比率，数值可 JSON 序列化。
- [x] Worker 将 Tool 注册进 Registry；演示模型按明确命令选择它，获得工具结果后生成可读回答。Harness Core 不导入 `domain_services`。
- [x] 无记录、无效日期、无效参数和原有 `echo` 路径有测试；无记录不能冒充零产量。
- [x] 经页面发起生产日报请求，Run 完成并保存 Tool/Model 两步骤及可核对的业务结果。
- [x] 完整容器镜像按新代码重建并验证；开发报告记录检查结果和限制。

## 文件、依赖、风险与实施计划

1. 新增 `backend/apps/worker/forgeagent_worker/manufacturing_demo.py`，放生产 Tool、严格命令解析和演示模型；只从这里组合 `domain_services` 与 Harness 端口。修改 Worker 装配以注册 Tool，并核对现有 `backend/pyproject.toml` 打包配置。新文件处于已声明的 `forgeagent_worker` 包内，无需修改依赖或包配置。
2. 新增单元测试覆盖参数校验、无数据、正常 KPI、原有回声路径以及模型第二轮回答。保持既有 Run API、数据库 Schema 和前端协议不变。
3. 更新页面演示提示和相关 PRD、架构、测试、README、学习练习、任务记录；构建 API/Worker/Web 镜像，统一 Worker 版本后做容器端到端验证。
4. 执行 `make lint`、`make typecheck`、`make test`、`make eval`、前端构建及 Diff 检查。后端运行链路变更，必要时执行 PostgreSQL 集成测试。

风险：当前内存样本仅固定日期和产线，真实工厂需要 MES 数据适配、认证、租户隔离和业务口径确认。演示命令不解析任意自然语言；不把 Prompt 当权限系统。两个 Worker 共用 Redis 队列，验收时需隔离旧版本消费者。

## 开发报告

- 实现：`manufacturing_demo.py` 定义只读 Tool、严格参数 Schema 和固定命令演示模型；Worker 装配层注入内存生产仓库及日报服务。页面提示增加可执行示例，原有 `echo` 路径保留。代码提交：`dd55924`。
- 质量检查：`make lint`、`make typecheck` 通过；`make test` 后端 33 项通过、3 项数据库集成测试按配置跳过，前端 7 项通过；`make test-integration` 在真实 PostgreSQL 上 3 项通过。`make eval` 仅输出占位说明，没有运行真实模型评估。
- 镜像：`docker compose --profile app build api worker web` 和 `docker compose --profile app up -d --no-build` 成功；PostgreSQL、Redis、API 为 healthy，Worker 和 Web 为 running。验收时停止旧版本机 Worker，仅由新容器 Worker 消费队列。
- 端到端：通过 Web 代理创建 Run `11beefbb-ecb4-4c8b-8e4e-437ca11d841f`，`生产日报 2026-12-01 A` 完成，Tool Step 的结构化结果为计划 180、实际 170、一次合格 161、停机 30、达成率 `94.44`、一次合格率 `94.71`，模型 Step 和最终回答与之相符。真实浏览器在 `http://127.0.0.1:18080` 提交同命令的 Run `33b133a8-15e8-4d80-b3db-563745de4a4c`，页面显示两步、6 条事件和对应日报数字。
- 边界：`生产日报 2026-12-02 A` 完成但明确提示没有生产记录；普通文字仍由 `echo` 返回；`生产日报 2026-99-99 A` 被 Tool 参数校验拒绝，Run 为 `failed`。当前失败回答仅显示通用错误类型，后续可改善面向用户的错误码与提示。
- 风险与后续：数据只来自固定本地样本；固定命令路由不等于真实自然语言理解。生产业务口径、租户授权、幂等与故障恢复仍待建设；质量、设备、异常分析、报告和审批继续按后续任务推进。验收后本机 Worker 已重新启动，现与容器 Worker 使用相同代码版本。
