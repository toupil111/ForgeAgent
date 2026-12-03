# MES / ERP 只读测试来源合同

M7.2 不增加用户可提交的数据源 URL 或凭据。Worker 只从部署环境读取固定连接；默认 `demo` 模式继续使用进程内样本，不发网络请求。`test_http` 只用于本地独立测试源和未来经过授权的测试环境，不能直接指向生产 MES/ERP。

## Worker 配置

| 环境变量 | 默认值 | 约束 |
| --- | --- | --- |
| `MANUFACTURING_SOURCE_MODE` | `demo` | 仅允许 `demo`、`test_http` |
| `MANUFACTURING_SOURCE_BASE_URL` | 无 | `test_http` 必填，只允许无用户名、密码、查询和 fragment 的 HTTP(S) 基址 |
| `MANUFACTURING_SOURCE_API_KEY` | 无 | `test_http` 必填，只由 Worker 读取 |
| `MANUFACTURING_SOURCE_TIMEOUT_SECONDS` | `3` | 0.1–10 秒；外层仍受 Tool 固定超时限制 |

API、Vue、Prompt、Tool 参数和 Agent 配置均不能改写这些字段。来源不可用时不能自动回退到 `demo`，否则会把模拟结果伪装成测试系统结果。

## 测试源端点

业务端点要求 `Authorization: Bearer <token>`，只支持 GET：

| 系统 | 路径 | 数据集 |
| --- | --- | --- |
| ERP | `/erp/v1/production-plans` | 班次计划量 |
| MES | `/mes/v1/production-actuals` | 班次实绩、一次合格量、停机分钟 |
| MES | `/mes/v1/quality-inspections` | 检验量、一次合格量、缺陷原因 |
| MES | `/mes/v1/equipment-statuses` | 设备计划分钟、停机分钟、事件数 |

每个请求只发送服务端已授权的 `tenant_id`、`production_date` 和一个或多个 `scope=工厂:产线`。测试源的 `/health` 不要求令牌，但只返回进程状态，不返回连接配置或业务数据。

响应采用严格 envelope：

```json
{
  "snapshotId": "test-mes-production-actuals-2026-v1",
  "generatedAt": "2026-12-02T00:00:00Z",
  "items": []
}
```

适配器拒绝未知字段、非法类型、无时区时间、重复业务键、超过 1 MB 的响应和任何超出授权租户、日期、工厂或产线的返回行。ERP 计划与 MES 实绩必须按租户、工厂、产线、生产日、班次一一对应，才能生成 `ProductionRecord`。

## 来源证据

成功的 Tool Step 在原 `data_scope` 外保存 `data_sources`：

```json
[
  {
    "system": "erp",
    "dataset": "production_plans",
    "snapshot_id": "test-erp-production-plans-2026-v1",
    "generated_at": "2026-12-02T00:00:00Z",
    "record_count": 2
  }
]
```

证据不包含令牌、完整 URL、请求参数或原始响应正文。生产分析合并生产、质量和设备来源；Excel 只读取已保存证据，不在下载或审批恢复时再次访问外部系统。旧 Tool Step 没有 `data_sources` 时仍可读取，并在报告中标为历史快照未记录来源。

## 受控错误

| 类型 | 含义 |
| --- | --- |
| `ManufacturingSourceUnavailable` | 连接失败、超时或远端 5xx |
| `ManufacturingSourceAuthenticationError` | 测试来源拒绝 Worker 凭据 |
| `ManufacturingSourceRejectedError` | 远端以其他非 200 状态拒绝查询 |
| `ManufacturingSourceContractError` | JSON、字段、领域值或授权范围不符合合同 |
| `ManufacturingSourceReconciliationError` | ERP 与 MES 业务键不一致或重复 |

Run 只保存错误类型，不保存远端正文或底层异常消息。测试系统仍使用固定全检样本；真实工厂的时区、生产日边界、返工、抽检、单位和主数据必须另行确认。
