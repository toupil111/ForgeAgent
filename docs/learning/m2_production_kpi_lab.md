# M2 学习练习：从班次记录到生产日报 KPI

对应代码提交：`cf0a25b`。本练习只用模拟数据，目的是理解业务计算为什么放在普通 Python 服务里，以及如何用测试锁定计算口径。

## 学习目标与准备

完成后，你应能解释 `ProductionRecord → ProductionRepository → DailyReportService → calculate_daily_kpis` 的数据流；能手算两班次合并后的达成率和一次合格率；能说明无数据与零分母的区别。

先阅读 `docs/PRD.md` 的“M2 第一批模拟生产数据与 KPI 口径”，再查看 `backend/packages/domain_services/production/`、`backend/packages/domain_services/reporting/` 和 `backend/tests/unit/test_daily_kpis.py`。本节只验证普通 Python 业务服务；完成后可继续 [日报 Tool 练习](m2_production_tool_lab.md)，通过页面观察同一组 KPI。

## 练习一：自己算，再调用服务

固定样本中，2026-12-01 的 A 产线日班计划 100、实际 90、合格 85、停机 20 分钟；夜班计划 80、实际 80、合格 76、停机 10 分钟。先在纸上写出四个合计值，再根据 PRD 公式计算两个百分比。

在仓库根目录执行：

```bash
.venv/bin/python -m pip install --no-deps -e ./backend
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

预期：A 产线合计计划 180、实际 170、合格 161、停机 30 分钟；达成率 `94.44%`、一次合格率 `94.71%`。没有记录的日期返回 `None`。

## 练习二：检查边界和测试

打开 `backend/packages/domain_services/reporting/kpi.py`，找出先汇总数量、再计算比率的代码。对照以下命令观察零分母：

```bash
.venv/bin/python - <<'PY'
from datetime import date
from domain_services.production.models import ProductionRecord
from domain_services.reporting.kpi import calculate_daily_kpis

zero = ProductionRecord(date(2026, 12, 1), "A", "day", 0, 0, 0, 0)
print(calculate_daily_kpis((zero,)))
print(calculate_daily_kpis(()))
PY
make test
```

预期：第一行是存在记录、数量全为 0 的 `DailyKpis`，两个百分比均为 `None`；第二行因无记录直接返回 `None`。`make test` 应执行包括多班次汇总、非法数据和跨日混入在内的单元测试。请以实际命令输出为准记录通过数量。

## 自检与参考答案

1. **为什么不能把两个班次的达成率简单平均？** 每班计划产量不同，应先求 `170 ÷ 180 × 100%`，避免小计划班次获得同等权重。
2. **计划量为 0 时为什么返回空比率？** 没有有效分母，`0%` 会被误读为“明确未达标”。实际产量为 0 时一次合格率同理。
3. **为什么无记录不返回全零 KPI？** 无记录表示没有可用数据；全零 KPI 表示记录存在但数值确实为零，两者的业务含义不同。
4. **Agent 在这里负责什么？** 当前固定演示命令让 Agent 选择何时调用只读 Tool；过滤、校验和 KPI 公式仍由业务服务执行。本节的直接 Python 调用有助于先验证业务口径。

练习结束后，把你手算的过程、命令输出和一个仍不清楚的业务口径写进学习笔记。真实工厂的跨日班次、返工与计划调整需要另行确认。
