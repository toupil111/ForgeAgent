# M3 技术研究：LangGraph 审批中断与恢复

> 查询日期：2026-12-01（Asia/Shanghai）
>
> 问题：ForgeAgent 如何在保持自研 Harness Core 边界的前提下，用 LangGraph 持久化一次报告审批，并在 Worker 重启后安全恢复？

## 版本与核实范围

- 研究开始时 `backend/pyproject.toml` 尚未声明 LangGraph、Postgres checkpointer 或 psycopg 依赖；M3 实现已加入兼容范围。本机项目 `.venv` 本轮安装了 `langgraph==1.2.24`、`langgraph-checkpoint-postgres==3.2.1`、`psycopg==3.3.9`。
- 本机 Python 可导入 `langgraph==1.2.10`。2026-12-01 查询 PyPI 时，`langgraph` 最新版为 1.2.24，`langgraph-checkpoint-postgres` 为 3.2.1，均要求 Python >=3.10；项目要求 >=3.11，满足这个 Python 约束。[LangGraph PyPI](https://pypi.org/project/langgraph/)；[Postgres checkpointer PyPI](https://pypi.org/project/langgraph-checkpoint-postgres/)。这些是查询结果，**不是**建议自动升级到最新版。
- 以下接口依据 LangGraph 官方当前文档；最初用本机 1.2.10 对内存 checkpointer 做小实验，随后在项目虚拟环境与 PostgreSQL 上完成 M3 集成验证。

## 官方文档结论

1. `interrupt(payload)` 在节点中暂停执行，`payload` 要可 JSON 序列化。图编译时要有 checkpointer，调用时要传 `config={"configurable": {"thread_id": run_id}}`。默认 `invoke` / `ainvoke` 结果中的 `__interrupt__` 可取到请求；恢复时用**同一个** thread ID 调用 `Command(resume=decision)`，决定值成为 `interrupt()` 的返回值。[中断文档](https://docs.langchain.com/oss/python/langgraph/interrupts)；[检查点文档](https://docs.langchain.com/oss/python/langgraph/checkpointers)（均于 2026-12-01 核对）。
2. 恢复时，**中断所在节点从函数开头重新运行**，中断前的代码会再次执行。节点内部或其外部系统上的写入不会因为图的检查点而自动回滚；这些操作需要幂等键、upsert 或明确的读后写保护。多个 `interrupt()` 还要保持固定顺序；不要用宽泛的 `try/except` 吞掉中断。[中断文档](https://docs.langchain.com/oss/python/langgraph/interrupts)；[故障容错文档](https://docs.langchain.com/oss/python/langgraph/fault-tolerance)（2026-12-01）。
3. 异步图可使用 `langgraph.checkpoint.postgres.aio.AsyncPostgresSaver`。它来自单独的 `langgraph-checkpoint-postgres` 包，官方安装示例还包含 `psycopg[binary,pool]`；首次使用需要 `await checkpointer.setup()`。用 `async with AsyncPostgresSaver.from_conn_string(DB_URI) as checkpointer` 创建实例，再 `builder.compile(checkpointer=checkpointer)`，调用异步图的 `ainvoke`。[添加记忆文档](https://docs.langchain.com/oss/python/langgraph/add-memory)；[检查点文档](https://docs.langchain.com/oss/python/langgraph/checkpointers)（2026-12-01）。
4. `durability="sync"` 在进入下一步前同步写入检查点；`"async"` 在进程崩溃时有少量丢失风险；`"exit"` 只在退出、报错或人工中断时落盘，中途崩溃不能恢复已完成的中间步骤。若 M3 要验证 Worker 崩溃恢复，关键工作流使用 `"sync"`。[检查点文档](https://docs.langchain.com/oss/python/langgraph/checkpointers)（2026-12-01）。
5. 恢复失败中的执行使用 `graph.ainvoke(None, config)`；回答人工中断使用 `graph.ainvoke(Command(resume=decision), config)`。同一 thread ID 加新输入是一次从入口开始的新调用，并不等同恢复。图的节点完成写入与业务数据库里的 Run / Approval 状态属于两个持久化边界；应用层仍需处理一致性与重试。[检查点文档](https://docs.langchain.com/oss/python/langgraph/checkpointers)；[故障容错文档](https://docs.langchain.com/oss/python/langgraph/fault-tolerance)（2026-12-01）。

## 本机最小实验

在 `langgraph==1.2.10`、`InMemorySaver` 上运行两节点异步图：`prepare → approval(interrupt)`，使用 `durability="sync"`，同一 thread ID 以 `Command(resume=True)` 恢复。实际结果：初次返回 `__interrupt__`；恢复结果包含 `approved=True`；`prepare` 总共调用 1 次，`approval` 总共调用 2 次；恢复后 `aget_state(config).next == ()`。这个最初实验只验证内存 Checkpoint；M3 后续另用 PostgreSQL 集成测试验证跨 Worker 重建。

## 对 ForgeAgent 的实施建议

- 用独立的 `harness_core.workflows` 模块承载显式报告审批图。Run ID 可以作为稳定的 LangGraph thread ID；Harness Core 继续拥有 Agent Loop、Tool Registry、事件和状态机。业务分析与 Excel 生成继续由 `domain_services` 提供。
- 审批节点把 `interrupt()` 放在副作用之前。批准或拒绝之后的 Run / Approval 状态更新使用业务数据库事务、唯一决定键和条件状态迁移；不要依赖 Prompt 或前端按钮做授权。
- Run / Approval 表与 LangGraph 检查点并非一个原子事务。恢复 Worker 应根据业务状态与图检查点核对，重复消息或重复审批请求应返回稳定结果；对同一 Run 的恢复在应用层串行化。官方资料没有在上述文档中给出同一 thread 并发 `ainvoke` 的安全保证，因此这一条是保守设计建议，仍需集成测试。
- Postgres checkpointer 有自己的表初始化流程。M3 需决定初始化放在部署迁移步骤或应用启动阶段，并验证其与现有 Alembic 迁移共存；不能仅依赖开发机内存 saver 的测试结果。

## 实施验证与剩余边界

- 本地项目用 `langgraph==1.2.24` 和 PostgreSQL Saver 完成了真实集成测试：保存人工中断、重建 Saver 后分别恢复批准与拒绝、图已写中断但 Run 尚未等待时恢复，以及图已完成但 Run 尚未终结时恢复。测试命令和数量见 `tasks/M3_APPROVAL_WORKFLOW.md`。
- 同一 Run 的图调用用 PostgreSQL advisory lock 串行化，取得锁后重验 Worker 租约。集成测试确认旧 Worker 等待图锁期间失去租约后不能写入 Checkpoint。审批与取消的事务竞态由 PostgreSQL 测试覆盖。
- 当前制造 Tool 只读。若以后调用外部写入系统，仍须给业务请求独立幂等键；这里的图锁、租约和 Step 去重不能替代外部系统的一次性执行保证。
