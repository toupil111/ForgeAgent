# M0/M1 代码注释补充

状态：Done

## 背景与目标

用户希望通过阅读现有代码学习 ForgeAgent 的技术架构。为已实现的 M0/M1 入口、Agent Loop、工具、存储、队列和迁移补充中文解释，说明职责与关键取舍。

## 范围与依赖

- 代码文件只修改注释和文档字符串；任务记录与开发日志记录过程，相关架构文档纠正发现的不准确表述。
- 重点解释 API → Redis → Worker → Harness Core → PostgreSQL → SSE 的链路。
- 不把计划中的真实模型、制造业务、LangGraph、权限或观测写成已实现。

## 验收与验证

- 关键模块可以从注释理解职责、输入输出和状态边界。
- 注释准确描述取消、失败、超时、SSE 续读等已实现行为。
- Diff 不包含逻辑变化，运行 `make lint`、`make typecheck`、`make test`；`make eval` 记录实际输出。

## 实际结果

- 为 API、Worker、Harness Core、PostgreSQL、Redis、迁移、前端和关键测试补充中文职责与设计注释。
- `make lint`、`make typecheck` 通过；`make test` 后端 8 项通过、1 项集成测试按条件跳过，前端 1 项通过。
- `make eval` 只输出占位说明，没有执行模型质量评估。
- 对 22 个修改过的 Python 文件比较去除文档字符串后的语法树，未发现行为代码变化；`git diff --check` 通过。

## 发现的后续问题

`finish` 的条件更新保护 Run 终态，但 Step 和普通事件的写入仅按语句读到的 `running` 状态过滤。与取消并发时尚无行锁或版本控制，不能严格保证迟到写入的顺序。本次按注释范围没有修改逻辑，已在架构、数据库、测试文档和待办中记录。
