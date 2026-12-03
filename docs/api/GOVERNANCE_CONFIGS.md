# Workflow 与 Policy 配置 API

状态：M6.3 本地验收

所有端点要求登录；写操作仅允许 `admin`，并要求 `X-CSRF-Token`。租户从服务端 Cookie 会话解析，请求不能自报租户。请求模型拒绝额外字段。

## 目录与版本

- `GET /governance-configs/catalog`：服务端已编译合同。
- `GET/POST /governance-configs/workflow-versions`：列出或创建 Workflow 草稿。
- `POST /governance-configs/workflow-versions/{id}/publish|disable`：单向状态流转。
- `GET/POST /governance-configs/policy-versions`：列出或创建 Policy 草稿。
- `POST /governance-configs/policy-versions/{id}/publish|disable`：单向状态流转。
- `PUT /governance-configs/agents/{agent_id}/versions/{version_id}`：替换 Agent 草稿的固定治理绑定。
- `GET /governance-configs/audit?limit=50`：读取本租户最近配置事件。

创建请求只接受目录键：

```json
{"adapter_key":"manufacturing_approval_v1"}
```

```json
{"policy_key":"manufacturing_admin_only_v1"}
```

绑定请求只接受已发布版本 ID：

```json
{
  "workflow_version_id":"00000000-0000-0000-0000-000000000001",
  "policy_version_id":"00000000-0000-0000-0000-000000000002"
}
```

跨租户对象统一表现为不可见。未发布合同、已发布 Agent 改绑或非法状态流转返回冲突。请求不能提交 Python、SQL、图节点、外部 URL、自定义角色或 Prompt 权限规则。
