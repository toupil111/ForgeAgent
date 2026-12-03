# Tool 版本配置 API

状态：M6.2 本地验收完成。本文描述服务端当前的管理协议；`/docs` 可查看实际 OpenAPI 请求和响应模型。所有接口需要登录 Cookie，变更操作还需要本次会话的 `X-CSRF-Token`。租户 ID 从服务端会话读取，客户端请求不能自报租户。

## 配置对象与操作顺序

管理员先查看内置适配器，再创建 Tool 草稿版本并发布。创建 Agent 草稿版本时，服务端已绑定当前可用的内置 Tool 版本；需要缩小或调整集合时，在发布 Agent 前替换绑定。最后发布 Agent 版本，新 Run 才可指定其 `agent_version_id`。一个 Agent 版本允许绑定 1–3 个 Tool 版本，每种适配器最多一个。已经发布的 Agent 版本不能修改工具集合。

| 方法与路径 | 作用 | 身份 |
| --- | --- | --- |
| `GET /tool-configs/adapters` | 查看 `echo`、`production_daily_kpis`、`manufacturing_daily_analysis` 的服务端参数 Schema、默认和最大超时 | 任意已登录用户 |
| `GET /tool-configs/versions` | 列出当前租户 Tool 版本 | 管理员 |
| `GET /tool-configs/versions/{version_id}` | 查看当前租户单个 Tool 版本 | 管理员 |
| `POST /tool-configs/versions` | 创建不可变的草稿版本 | 管理员 + CSRF |
| `POST /tool-configs/versions/{version_id}/publish` | 发布草稿 | 管理员 + CSRF |
| `POST /tool-configs/versions/{version_id}/disable` | 停用已发布版本 | 管理员 + CSRF |
| `PUT /agent-configs/{agent_id}/versions/{version_id}/tools` | 替换 Agent 草稿的整个 Tool 集合 | 管理员 + CSRF |
| `GET /agent-configs/{agent_id}` | 查看 Agent、Prompt、版本和每个版本已绑定的 Tool 元数据 | 管理员 |

创建 Tool 版本的 JSON 正文示例：

```json
{"adapter_key":"production_daily_kpis","timeout_seconds":2.0}
```

替换 Agent 草稿工具集的 JSON 正文示例：

```json
{"tool_version_ids":["11111111-1111-4111-8111-111111111111"]}
```

示例 UUID 仅说明格式，应使用 `GET /tool-configs/versions` 返回的本租户已发布版本 ID。创建请求不接受 `arguments_schema`、`description`、可执行代码、URL 或密钥；Schema 和说明由服务端已编译适配器生成。超时允许 0.1–10 秒，实际上限以适配器目录为准。相同适配器的多个版本不能同时绑定到一个 Agent 版本。

## 状态与运行行为

Tool 版本只能 `draft → published → disabled`。新 Agent 草稿只绑定当前可用的版本；Tool 停用后，依赖它的已发布 Agent 版本不能创建新 Run。已经创建的 Run 保留固定的 Agent 版本和工具绑定，Worker 恢复时读取原 Tool 合同。M6.1 及更早的 Agent 版本标为 `legacy`，历史 Run 保持三个内置工具；没有 Agent 版本引用的 Run 也走该兼容路径。

模型只能看到该 Run 的 Registry 中装载的工具，调用时仍执行工具名、Pydantic 参数和超时校验。规则模型根据固定命令选工具；如果该工具已从 Agent 版本中排除，该 Run 会受控失败。制造数据目前仍是共享模拟样本，配置的租户边界不是产线数据权限。

现有 `/operations/catalog` 是 M4 的内置能力参考，不查询租户内的已发布 Tool 版本或 Agent 绑定；管理员应使用上述配置 API 核对实际版本。管理界面计划在 M6.3 接入。

## 错误约定

| 状态码 | 典型原因 |
| --- | --- |
| `401` | 未登录或会话失效 |
| `403` | 当前角色不是管理员，或写请求缺少有效 CSRF |
| `404` | Tool 或 Agent 版本不存在，或属于其他租户 |
| `409` | 发布状态不允许转换，或尝试改写已发布 Agent 的工具绑定 |
| `422` | 请求格式、适配器键或超时不合法；新 Run 选择了停用或不可用的配置 |

详细需求、状态关系和数据库约束分别见 [M6.2 任务](../../tasks/M6_TOOL_ADAPTERS.md)、[架构](../ARCHITECTURE.md)和[数据库](../DATABASE.md)。
