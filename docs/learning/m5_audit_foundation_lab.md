# M5.1 练习：一条 Run 留下哪些审计证据

## 学完要能解释

1. Run 状态、SSE 事件和独立审计记录各回答什么问题。
2. 为什么首次审批决定和审计插入必须在同一事务；幂等重试为何只留一条。
3. 为什么 `report_generated` 能记录多次，且不能证明浏览器收到文件。
4. 当前审计记录有哪些身份与留存限制。

前置知识：完成 [M3 审批练习](m3_approval_workflow_lab.md)；理解 Run、`waiting_approval`、批准后的 Worker 恢复。源码先看[审批事务](../../backend/packages/harness_core/infrastructure/postgres_runs.py)、[审计存储](../../backend/packages/platform_services/audit/repository.py)、[下载端点](../../backend/apps/api/forgeagent_api/runs.py)和[协议说明](../api/AUDIT.md)。本练习使用本地模拟数据，仍没有正式用户身份与租户隔离。

## 先预测

对同一条有数据的分析 Run，分别在“待审批”“已批准但未下载”“成功下载两次”时，预测 `approval_decided` 与 `report_generated` 各有几条。再预测相同批准决定重试、待审批时直接猜下载 URL 会怎样。把预测写进笔记，再按下面步骤核对。

## 准备环境

从仓库根目录运行；已有 `.env` 时保留原文件。只运行当前版本的一套 Worker，避免旧容器或本机 Worker 领取任务。

```bash
test -f .env || cp .env.example .env
make install
docker compose up -d --wait postgres redis
make migrate
docker compose --profile app up -d --build --wait
curl -fsS http://127.0.0.1:18080/api/ready
```

预期最后一条返回包含 `"status":"ready"` 的 JSON。在 `http://127.0.0.1:18080` 的工作台创建会话，输入 `生产分析 2026-12-01 A`，等待 Run 进入“等待审批”，复制完整 Run ID。下文的 `COURSE_RUN_ID` 要替换成你自己的值。

## 实验一：决定之前没有成功审计

```bash
COURSE_RUN_ID='替换为完整 Run ID'
curl -fsS "http://127.0.0.1:18080/api/runs/${COURSE_RUN_ID}/audit" | python3 -m json.tool
curl -sS -o /dev/null -w '%{http_code}\n' "http://127.0.0.1:18080/api/runs/${COURSE_RUN_ID}/report.xlsx"
```

预期审计 `items` 为空，下载状态为 **409**。这条 Run 已有待审批记录和 SSE `approval_requested`，但还没有“决定已保存”或“文件已生成”的审计事实。若你选了以前创建的 Run，历史操作不会补造审计；请用本练习中新建的 Run。

## 实验二：首次决定与幂等重试

在“审批”页复核该 Run，点击“批准交付”，等待 Worker 将它完成。然后在同一终端运行：

```bash
curl -fsS "http://127.0.0.1:18080/api/runs/${COURSE_RUN_ID}/audit" | python3 -m json.tool
curl -fsS -H 'Content-Type: application/json' -d '{"decision":"approved"}' "http://127.0.0.1:18080/api/runs/${COURSE_RUN_ID}/approval" | python3 -m json.tool
curl -fsS "http://127.0.0.1:18080/api/runs/${COURSE_RUN_ID}/audit" | python3 -m json.tool
```

预期决定审计只有一条，`action=approval_decided`、`details.decision=approved`；重试响应的 `accepted=false`，再次查询仍只有一条。`actor=local_demo_reviewer` 是服务端写的演示标识，不能解释为已验证的主管。若审计插入在数据库里失败，整个首次决定会回滚；[真实 PostgreSQL 故障测试](../../backend/tests/integration/test_approval_store.py)验证了审批状态和 SSE 也不会留下半次决定。

## 实验三：报告生成可以发生多次

先确认 Run 已 `completed`，再在同一终端下载两次，并核对审计里的大小和摘要。以下命令只在系统临时目录创建练习文件。

```bash
COURSE_AUDIT_DIR=$(mktemp -d)
curl -fsS -o "$COURSE_AUDIT_DIR/first.xlsx" "http://127.0.0.1:18080/api/runs/${COURSE_RUN_ID}/report.xlsx"
curl -fsS -o "$COURSE_AUDIT_DIR/second.xlsx" "http://127.0.0.1:18080/api/runs/${COURSE_RUN_ID}/report.xlsx"
curl -fsS "http://127.0.0.1:18080/api/runs/${COURSE_RUN_ID}/audit?limit=3" > "$COURSE_AUDIT_DIR/audit.json"
python3 - "$COURSE_AUDIT_DIR" <<'PY'
import hashlib, json, pathlib, sys
folder = pathlib.Path(sys.argv[1])
events = json.loads((folder / 'audit.json').read_text())['items']
reports = [item for item in events if item['action'] == 'report_generated']
assert len(reports) == 2
for event, filename in zip(reports, ('second.xlsx', 'first.xlsx'), strict=True):
    data = (folder / filename).read_bytes()
    assert event['details']['size_bytes'] == len(data)
    assert event['details']['sha256'] == hashlib.sha256(data).hexdigest()
print('两次生成的大小与 SHA-256 均匹配审计')
PY
```

预期脚本打印“两次生成的大小与 SHA-256 均匹配审计”。审计按 ID 倒序，所以第二次下载对应第一条 `report_generated`。不要求两份 XLSX 的二进制摘要彼此相同；这里只核对每次响应与该次审计是否一致。回到工作台，选中这条 Run 并刷新审计面板，应看到两条报告生成记录和一条审批决定。用 `limit=2` 查询时，`next_before_id` 指向可继续读取更旧事件的游标。

## 自检答案

1. **为什么不能只看 Run 状态？** `completed` 是当前执行结果，不记录后来下载了几次。SSE 记录运行过程，报告生成发生在后续 HTTP 请求中。独立审计按时间追溯两类动作。
2. **为什么批准重试只有一条？** 数据库先锁定 Run，发现已有相同决定就返回原状态；首次决定的审批、Run、SSE 与审计共用事务。
3. **为什么不叫“报告已送达”？** 审计写在返回附件之前，服务端无法从这一写入证明客户端网络接收或用户打开文件。
4. **这份审计是否可用于正式追责？** 还不能。当前没有可信身份、租户授权、独立不可变存储和留存策略；Run 删除也会级联删除本地审计。

记录你的 Run ID、三阶段审计条数和一个你认为仍缺少的正式审计字段。下一步设计身份与租户时，再讨论这个字段从何而来、由谁可信地写入。
