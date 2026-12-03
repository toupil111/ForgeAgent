# 第 02 课：KPI 为什么由业务服务计算，再交给 Agent Tool？

[课程地图](Course-Map.md) · [上一课：一次 Run 的生命周期](01-Run-Lifecycle.md) · [下一课：审批与恢复](03-Approval-and-Recovery.md)

> 本课用 **2026-12-01 A 产线的固定模拟数据**。生产日报的计算和 Tool 接入分别在 M2 提交 [`cf0a25b`](https://github.com/toupil111/ForgeAgent/commit/cf0a25b) 与 [`dd55924`](https://github.com/toupil111/ForgeAgent/commit/dd55924) 引入；下方操作按已完成的 M4.1 容器版本验证。演示模型按固定命令选工具，不理解任意生产问题。

## 学完你应能做到

1. 手算两班次合计的产量达成率和一次合格率，并解释为什么要先汇总数量。
2. 在源码中指出谁查询数据、谁算 KPI、谁把业务能力暴露为 Tool、谁决定调用 Tool。
3. 用一次真实 Run 的步骤核对“业务结果”和“模型回答”，区分无记录与记录数值为零。

**准备：**在仓库根目录，已安装 Python 3.11+、Node.js 20.19+、Docker Desktop，并执行过 `make install`。本课只读取固定模拟数据，不连接 MES 或控制设备。若沿着课程顺序学习，可复用前一课启动的容器。

## 先预测，再看代码

模拟班次记录如下。先不要往下看，在纸上写出四个总量和两个比率。

| 班次 | 计划 | 实际 | 一次合格 | 停机分钟 |
| --- | ---: | ---: | ---: | ---: |
| 日班 | 100 | 90 | 85 | 20 |
| 夜班 | 80 | 80 | 76 | 10 |

项目规定先合计分子和分母，再用 `Decimal` 按 `ROUND_HALF_UP` 保留两位小数。写下你的计算，再展开核对：

<details><summary>查看手算结果</summary>

计划 180、实际 170、一次合格 161、停机 30 分钟。产量达成率 = `170 ÷ 180 × 100% = 94.44%`；一次合格率 = `161 ÷ 170 × 100% = 94.71%`。

</details>

如果分别算日班和夜班的达成率再简单平均，会让不同计划量的班次拥有相同权重。这里的口径由 [PRD 的 M2 指标定义](https://github.com/toupil111/ForgeAgent/blob/cf0a25b/docs/PRD.md) 和 [KPI 单元测试](https://github.com/toupil111/ForgeAgent/blob/cf0a25b/backend/tests/unit/test_daily_kpis.py) 固定；真实工厂的跨日班次、返工和计划调整仍需业务确认。

## 沿着源码找四层职责

| 层 | 你要找的事实 | 固定版本源码 |
| --- | --- | --- |
| 模拟仓库 | 按生产日和产线返回只读班次记录 | [样本](https://github.com/toupil111/ForgeAgent/blob/cf0a25b/backend/packages/domain_services/production/demo_data.py)、[查询端口与内存实现](https://github.com/toupil111/ForgeAgent/blob/cf0a25b/backend/packages/domain_services/production/repository.py) |
| 业务服务 | `DailyReportService.summarize` 调用仓库；`calculate_daily_kpis` 求和、计算比率并处理零分母 | [日报服务](https://github.com/toupil111/ForgeAgent/blob/cf0a25b/backend/packages/domain_services/reporting/service.py)、[KPI 函数](https://github.com/toupil111/ForgeAgent/blob/cf0a25b/backend/packages/domain_services/reporting/kpi.py) |
| Registry 与 Tool 适配 | Tool 声明参数模型，Registry 在调用前校验参数；`ProductionDailyKpisTool` 调用服务，把 `Decimal` 转成可写入 Run 的结果；这里没有第二份 KPI 公式 | [Tool 与参数模型](https://github.com/toupil111/ForgeAgent/blob/dd55924/backend/apps/worker/forgeagent_worker/manufacturing_demo.py)、[Registry](https://github.com/toupil111/ForgeAgent/blob/dd55924/backend/packages/harness_core/tools/registry.py) |
| Worker 与演示模型 | Worker 注册 Tool；`ManufacturingDemoModel` 识别 `生产日报 YYYY-MM-DD [产线]` 并选择 Tool | [Worker 装配](https://github.com/toupil111/ForgeAgent/blob/dd55924/backend/apps/worker/forgeagent_worker/main.py)、[固定命令路由](https://github.com/toupil111/ForgeAgent/blob/dd55924/backend/apps/worker/forgeagent_worker/manufacturing_demo.py) |

把这条调用链画在笔记里：`固定输入 → 演示模型选 Tool → Registry 校验参数 → Tool 调日报服务 → 仓库取班次 → KPI 函数计算 → Tool 结果写入 Step → 模型格式化回答`。业务服务不导入 Harness Core；平台的 Agent Loop 也不导入制造模块。未来替换数据来源时，应在查询端口后接新的适配器，而不是把公式放进 Prompt。

## 动手一：绕开 Agent，直接核对业务计算

从仓库根目录运行：

```bash
.venv/bin/python - <<'PY'
from datetime import date
from domain_services.production.demo_data import demo_records
from domain_services.production.repository import InMemoryProductionRepository
from domain_services.reporting.service import DailyReportService

service = DailyReportService(InMemoryProductionRepository(demo_records()))
print(service.summarize(date(2026, 12, 1), "A"))
print(service.summarize(date(2026, 12, 2), "A"))
PY
```

**应看到：**第一行 `DailyKpis` 含 `planned_quantity=180`、`produced_quantity=170`、`good_quantity=161`、`downtime_minutes=30`，两个 `Decimal` 比率为 `94.44` 与 `94.71`；第二行是 `None`，因为 12 月 2 日没有匹配记录。这里没有 Agent 参与，说明业务结果可以独立测试。

再运行针对该口径和 Tool 的测试：

```bash
(cd backend && ../.venv/bin/pytest tests/unit/test_daily_kpis.py tests/unit/test_manufacturing_demo.py -q)
```

本课核对时，这两组测试在当前 M4.1 代码上为 **15 passed**。若你运行的是更新后的提交，请记录自己的实际输出。测试中还覆盖了零分母、无记录、跨日记录、固定命令和 Tool 参数。

## 动手二：让工作台产生一条可查的 Run

仍在仓库根目录，启动当前容器版本：

```bash
make compose-up
make migrate
make compose-app
curl -fsS http://127.0.0.1:18080/api/ready
```

打开 `http://127.0.0.1:18080`，创建一个会话，发送 `生产日报 2026-12-01 A`。待状态变为“已完成”，记录右侧完整 Run ID，并替换下面的占位值：

```bash
RUN_ID='把页面右侧的完整 Run ID 放在这里'
curl -fsS "http://127.0.0.1:18080/api/runs/${RUN_ID}" | python3 -m json.tool
```

在响应中核对 `status=completed`，第一条 `steps` 是 `kind=tool`、`payload.name=production_daily_kpis`，`payload.result.metrics` 中的四个总量和两个比率与你手算一致；第二条是模型回答。`result` 是可读日报。这个请求不进入 M3 审批流程；**`生产分析` 有数据时才会先等待本地演示审批**，详见下一课。

再发送 `生产日报 2026-12-02 A`，应看到“没有生产记录”，而不是一份全零日报。若数据库里存在一条数量全为零的班次记录，业务服务会返回一个指标对象、比率因零分母而为 `None`；这与“根本没有记录”不同。固定模拟样本没有这种全零班次，零分母由 [单元测试](https://github.com/toupil111/ForgeAgent/blob/cf0a25b/backend/tests/unit/test_daily_kpis.py) 验证。

## 自检：先回答，再展开结论

1. **为什么不把 `170 ÷ 180` 写进 Prompt 或 Tool？** 指标口径必须由可测试的确定性业务代码执行。Tool 负责输入输出适配，Prompt 与演示模型只决定调用路径。
2. **无记录与零分母分别是什么？** 无记录时日报服务返回 `None`；有记录但分母为 0 时保留指标对象，对应比率为 `None`，不伪造成 `0%`。
3. **为什么模型回答与 Tool 结果都要查看？** Tool Step 保留结构化计算结果；模型 Step 与最终回答是基于结果的文字呈现。两者可对账，避免只看一段流畅回答就相信数字。
4. **`生产日报 2026-12-01 A` 能证明模型理解任意生产问题吗？** 不能。它只命中固定命令规则；本地数据也不是工厂真实数据。

把手算式、直接调用服务的输出、Run ID 和第一条 Tool Step 的 `metrics` 记进学习笔记。若四处数字有一处不一致，先查 [固定样本](https://github.com/toupil111/ForgeAgent/blob/cf0a25b/backend/packages/domain_services/production/demo_data.py)，再查服务计算和 Tool 序列化，不要直接修改展示文字。

## 本课证据与边界

- **历史实现：**`cf0a25b` 引入确定性 KPI 服务，`dd55924` 将它接入只读 Tool；历史验收见 [KPI 任务](https://github.com/toupil111/ForgeAgent/blob/cf0a25b/tasks/M2_PRODUCTION_KPI.md) 与随后补全的 [Tool 任务报告](https://github.com/toupil111/ForgeAgent/blob/09df7e8/tasks/M2_PRODUCTION_TOOL.md)。
- **当前实验：**在 M4.1 工作区，本课直接 Python 调用得到 `180/170/161/30`、`94.44/94.71` 和无记录 `None`；上述两组 pytest 实际为 `15 passed`。真实容器的 [M4.1 开发报告](https://github.com/toupil111/ForgeAgent/blob/6d4bc4c/tasks/M4_SESSION_WORKSPACE.md) 记录了日报 Run、6 条事件与 `echo` 对照。
- **范围：**模拟数据、固定命令、只读工具；没有 MES 接入、正式用户权限、真实语言模型或设备控制。`make eval` 当前只检验确定性演示样本，不能证明真实模型质量。
