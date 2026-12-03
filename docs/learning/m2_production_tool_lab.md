# M2 学习练习：让 Agent 调用生产日报 Tool

对应任务：`tasks/M2_PRODUCTION_TOOL.md`。先完成 [生产日报 KPI 练习](m2_production_kpi_lab.md) 和 [基础交互页练习](m2_run_workspace_lab.md)。本练习围绕固定模拟数据与演示命令；真实模型、MES 和审批仍在后续阶段。

## 学习目标

完成后，你应能沿着一次 Run 找到四个边界：演示模型选择工具、Registry 校验参数、Tool 调用只读业务服务、页面读取服务端结果。你还应能说明为什么“无数据”和“产量为零”不是一回事。

## 练习一：从页面发起生产日报

在项目根目录启动当前代码的容器版应用：

```bash
make compose-app
curl -fsS http://127.0.0.1:18080/api/ready
```

打开 `http://127.0.0.1:18080`，输入 `生产日报 2026-12-01 A` 并发送。预期 Run 最终为 `completed`，页面显示工具调用和模型回答两个步骤，以及可读日报摘要。按模拟样本，A 产线应得到：计划 180、实际 170、一次合格 161、停机 30 分钟、达成率 94.44%、一次合格率 94.71%。记下页面右侧的 Run ID。

用该 ID 查询持久化结果（把 `实际RunID` 替换为页面中的完整值）：

```bash
curl -fsS "http://127.0.0.1:18000/runs/实际RunID" | python3 -m json.tool
```

预期：`steps` 的第一项是 `production_daily_kpis` 工具，`payload.result` 包含日期、产线、`found` 和数量与比率；第二项是模型回答。工具结果的比率应能与页面摘要对照。对照阅读 `backend/apps/worker/forgeagent_worker/manufacturing_demo.py`、`backend/apps/worker/forgeagent_worker/main.py`、`backend/packages/harness_core/tools/registry.py` 和 `backend/packages/domain_services/reporting/service.py`，标出每层负责的工作。

## 练习二：区分无数据、无效命令和普通输入

在同一页面依次提交下列内容；每次待上一次 Run 结束再发送下一次：

```text
生产日报 2026-12-02 A
生产日报 2026-12-01
观察一次模拟运行
```

预期：第一条明确表示无数据，不显示全零日报；第二条汇总当日所有模拟产线；第三条走 `echo` 并回传原文。固定样本中 2026-12-01 的 A、B 两条产线合计计划 300、实际 270、一次合格 256、停机 60 分钟。再尝试 `生产日报 2026-02-30 A`：它不能得到一份正常的 2 月 30 日日报；观察运行记录或对应单元测试，说明无效日期由哪一层处理。

运行针对这条业务边界的测试：

```bash
cd backend && ../.venv/bin/pytest tests/unit/test_manufacturing_demo.py
```

请记录实际通过数量和失败原因，不把尚未执行的检查标为通过。

## 自检与参考答案

1. **为什么 Tool 不自己写达成率公式？** 公式已经在 `domain_services.reporting.kpi` 中实现。Tool 是输入输出适配层，重复写公式会造成两套口径。
2. **固定命令能证明 Agent 理解任意生产问题吗？** 不能。演示模型只按确定性格式选择工具；真实模型接入后还需要工具选择评估和权限控制。
3. **为什么需要 `found`？** 没有班次记录应被识别为数据缺失。存在一条数量为零的记录则是另一种业务状态，不能合并显示。
4. **哪里保存执行证据？** PostgreSQL 的 Run、Step 和 Event。Redis 仅传递 Run ID；页面根据服务端状态与 SSE 显示过程。

最后写下你看到的 Run ID、Tool 名称、四个合计值、两个百分比和一处还需要业务人员确认的日报口径。当前数据为固定本地样本，Run API 尚无登录与租户隔离，请勿对公网开放。
