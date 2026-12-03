# Durable Reports API

- `GET /runs/{run_id}/report.xlsx`：兼容入口；首次合格下载签发 v1，后续交付已保存版本。
- `GET /reports/{report_id}/download`：按 Report ID 下载，重新执行租户授权和摘要校验。

响应包含 `X-ForgeAgent-Report-Id`、`X-ForgeAgent-Report-Version` 和 SHA-256 `ETag`。存储缺失或摘要不一致返回 503，不重新生成不同字节冒充原版本。
