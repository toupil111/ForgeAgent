# Run 审计查询协议（M5.1 记录，M5.2 授权）

## 读取

`GET /runs/{run_id}/audit?limit=30&before_id=<审计 ID>` 返回指定 Run 的审计事件，按自增 `id` 从新到旧排列。`before_id` 是不包含该 ID 的上一页游标；`limit` 为 1–50。返回结构：

```json
{
  "items": [
    {
      "id": 42,
      "run_id": "00000000-0000-0000-0000-000000000001",
      "action": "approval_decided",
      "actor": "00000000-0000-0000-0000-000000000002",
      "details": {"decision": "approved"},
      "created_at": "2026-12-01T09:00:00+00:00"
    }
  ],
  "next_before_id": null
}
```

没有记录时返回空 `items`。请求需要有效 Cookie；Run 不存在、属于其他租户或为迁移前无归属记录时返回 404；无效页大小或游标返回 422。查询先按当前用户的租户限定 Run，再读取审计页。

## 动作含义

| action | 写入时机 | details | actor |
| --- | --- | --- | --- |
| `approval_decided` | 首次批准或拒绝，与审批状态、Run 状态和 SSE 事件同事务提交 | `decision: approved/rejected` | 当前已登录审批者的用户 ID |
| `report_generated` | Excel 通过门槛并成功生成之后、响应附件之前 | `size_bytes`、小写十六进制 `sha256` | 当前已登录下载请求者的用户 ID |

相同审批决定的幂等重试不会追加第二条决定事件；每次成功生成 Excel 都会追加一条报告事件。资格检查失败或生成失败不追加 `report_generated`。审计存储失败时，下载接口返回 503，不交付附件。该事件不能证明客户端收到或打开文件；历史 M1–M4 操作没有补造记录。

实现见 `backend/packages/platform_services/audit/repository.py`、`backend/apps/api/forgeagent_api/runs.py` 和迁移 `backend/migrations/versions/0005_audit_events.py`。迁移前的演示审计可能仍包含 `local_demo_reviewer` 或空 actor，但其 Run 无归属，M5.2 API 不会向任何新租户展示。当前表随 Run 级联删除，数据库账户也尚未启用不可变日志权限或独立归档。身份与租户授权见 [AUTH.md](AUTH.md)；正式留存策略仍需后续设计。
