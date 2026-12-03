# M1 取消与执行记录的写入顺序

状态：Done

## 背景与目标

`finish` 和 `cancel` 已通过条件更新保护 Run 终态。`record_step` 与普通 `append_event` 只在插入语句中读取 `running`，与取消事务并发时可能读到旧状态。目标是让同一 Run 的取消、步骤和普通事件按数据库事务串行化。

## 计划

1. 在 `PostgresRunStore` 的步骤与普通事件事务中，先对所属 `runs` 行执行 `SELECT ... FOR UPDATE`，确认仍是 `running` 后再写入。保留 Step 与 `step_recorded` 事件的同一事务。
2. 扩展 PostgreSQL 集成测试：让取消事务先更新 Run 并持有行锁，同时发起迟到的 Step 和普通事件写入；确认它们等待取消提交，然后不落库。保留现有顺序取消测试。
3. 更新架构、数据库、测试说明与开发日志，把保障范围写准确。

## 涉及文件、依赖与风险

- 代码：`backend/packages/harness_core/infrastructure/postgres_runs.py`。
- 测试：`backend/tests/integration/test_run_store.py`。需要本地 PostgreSQL 已启动并迁移到 `0002_runs`。
- 文档：`docs/ARCHITECTURE.md`、`docs/DATABASE.md`、`docs/TESTING_STRATEGY.md`、`docs/DEVELOPMENT_LOG.md`、`tasks/TODO.md`。
- 行锁会让同一 Run 的取消和写入互相等待；事务必须保持短小。它只约束数据库记录，不中断已经开始的模型或工具计算。

## 验收与检查

- [x] 取消先拿到行锁时，迟到的 Step 和普通事件在取消提交前不能完成，提交后不会写入。
- [x] Step 先完成时，取消在它提交后继续，事件顺序与事务顺序一致。
- [x] `make lint`、`make typecheck`、`make test`、`make test-integration` 通过；`make eval` 的实际状态如实记录。

## 开发报告

- 修改：`PostgresRunStore` 为普通事件和步骤写入增加同一 Run 行的 `FOR UPDATE` 锁；测试覆盖取消先持锁和步骤先提交两种顺序。
- 验证：`make lint`、`make typecheck` 通过；`make test` 后端 8 项通过、3 项集成测试按配置跳过，前端 1 项通过；`make test-integration` 在本地 PostgreSQL 上 3 项通过；`git diff --check` 通过。
- 评估：`make eval` 仅输出占位说明，尚无真实模型质量评估。
- 限制：数据库写入顺序已受行锁约束；已经开始的模型或工具计算仍是协作式取消。Worker 崩溃后的重试与恢复仍属后续任务。
