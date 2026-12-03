# M2 学习练习：从一次 Run 下载 Excel 报告

状态：可开始练习。先完成[质量、设备与异常分析练习](m2_operational_analysis_lab.md)。以下数据都是本地固定样本，下载文件标记为“模拟数据、未审批”。

## 学习目标

完成后，你应能回答：报告的数据从哪里来，为什么使用 Run 保存的 Tool Step 而不是重新查询；下载接口如何决定能否交付；Excel 中数值、百分比、日期和文本如何区分；为什么“未审批”的下载文件不能当作正式报告。

先阅读 `tasks/M2_EXCEL_REPORT.md`，再按顺序查看：

1. `backend/apps/worker/forgeagent_worker/manufacturing_demo.py`：分析 Tool 产生什么结构化结果。
2. `backend/packages/harness_core/infrastructure/postgres_runs.py`：Step 如何写入、如何随 Run 被查询。
3. `backend/apps/api/forgeagent_api/runs.py`：下载路由检查哪些条件。
4. `backend/packages/domain_services/reporting/excel_report.py`：快照校验、单元格类型和工作簿生成。
5. `frontend/src/composables/useRunWorkspace.ts` 与 `frontend/src/App.vue`：页面何时显示下载入口。

## 练习一：从页面交付一份报告

在项目根目录启动当前版本：

```bash
make compose-app
curl -fsS http://127.0.0.1:18080/api/ready
```

打开 `http://127.0.0.1:18080`，输入 `生产分析 2026-12-01 A`，等待状态变为“已完成”。确认回答包含生产实际 170、质量缺陷 9、设备可用率 96.88% 以及三项偏低提示；记录右侧完整 Run ID，然后点击“下载 Excel 报告”。打开下载文件，分别找到“模拟数据”“未审批”和 Run ID，再核对这几个数值。若点击时没有下载入口，先核对当前 Run 的状态、工具步骤和 `found` 字段。

也可以把页面中的 ID 写入命令，检查 HTTP 附件头并保存文件。只替换赋值右侧的示例 ID：

```bash
REPORT_RUN_ID=把页面中的完整RunID放这里
curl -fsS -D /tmp/forgeagent-report.headers -o /tmp/forgeagent-report.xlsx "http://127.0.0.1:18080/api/runs/${REPORT_RUN_ID}/report.xlsx"
cat /tmp/forgeagent-report.headers
unzip -t /tmp/forgeagent-report.xlsx
```

预期响应是 Excel MIME 和附件下载文件名，ZIP 结构检查通过。用当前项目 Python 环境读取工作簿，不依赖你电脑安装 Excel：

```bash
.venv/bin/python - <<'PY'
from openpyxl import load_workbook

book = load_workbook('/tmp/forgeagent-report.xlsx', data_only=False)
sheet = book.active
print('工作表：', sheet.title)
for row in sheet.iter_rows():
    cells = [(cell.coordinate, cell.value, cell.data_type, cell.number_format)
             for cell in row if cell.value is not None]
    if cells:
        print(cells)
PY
```

查找计划产量 `180`、实际产量 `170`、质量缺陷 `9`、设备计划分钟 `960`、停机分钟 `30`。百分比单元格底层应为数值，例如设备可用率约 `0.9688`，显示格式应包含 `%`；日期应是日期单元格。文本不是以 `=` 开头的公式类型。

## 练习二：核对证据与交付门槛

查询刚才的 Run：

```bash
curl -fsS "http://127.0.0.1:18080/api/runs/${REPORT_RUN_ID}" | python3 -m json.tool
```

在 `steps` 中找 `payload.name=manufacturing_daily_analysis` 的工具步骤，对照其 `payload.result` 与工作簿的数字、异常提示和缺陷原因。回答写在 Run 的 `result` 中，Excel 的来源是工具步骤的结构化结果。想一想：如果明天模拟数据变了，重新查询生产服务会怎样影响今天这份报告？

再在页面分别执行 `生产分析 2026-12-02 A` 和 `生产日报 2026-12-01 A`，记下各自 Run ID。前者虽可完成，但没有匹配数据，不应生成全零报告；后者使用 `production_daily_kpis` Tool，不是分析报告的来源。分别访问它们的 `/report.xlsx` 地址，记录实际 HTTP 状态和页面下载入口的表现。预期无数据是 409，普通日报 Run 没有分析步骤是 404。正在排队、运行、失败或取消的 Run 也不能下载，测试中应覆盖相应状态。

## 练习三：验证工程边界

在项目根目录运行：

```bash
make lint
make typecheck
make test
make eval
```

把实际通过数量与未执行项写进你的学习记录。`make eval` 如果仍仅打印提示，就只记录“评估未实现”，不能写成模型质量检查通过。阅读报表服务测试和 API 测试，分别指出：哪个测试证明 Excel 单元格类型正确，哪个测试证明无数据不会得到 200，哪个测试证明动态文字不会变成公式。

## 自检与参考答案

1. **为什么用工具步骤快照？** 它记录这次 Run 分析时的结构化结果。重复下载可以核对当时的回答，避免重新查询后数值漂移。
2. **为什么不在 Excel 里重新计算 KPI？** KPI 和异常阈值已有 Python 业务服务作为唯一口径。报告负责呈现结果；再写一套公式会产生两套不一致的规则。
3. **为什么缺失和零分母不能都写成 0%？** 缺失表示没有来源记录，零分母表示有记录但比率无法计算。0% 则是一个有明确分母的有效计算结果。
4. **“未审批”代表什么？** 当前没有审批工作流，也没有签发后的报告版本。下载只是本地演示交付，不能代表主管批准。
5. **正式上线还缺什么？** 至少需要用户和租户授权、报告实体和版本、文件留存、下载审计，以及 M3 的审批状态与恢复流程。

最后用自己的话写下“Run → Tool Step → 报表服务 → 下载响应”这条链路，并附上你实际使用的 Run ID、核对的三个数值和一个你发现的交付限制。
