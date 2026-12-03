# 身份与企业 OIDC API

本协议用于本地开发。API 端点以 `/auth` 开头；Vue 开发服务器和 Compose Web 通过同源 `/api/auth` 代理调用。浏览器凭据由 HttpOnly Cookie 承载，租户和角色以服务端解析的会话为准。

M8.1 增加三种部署模式：`local` 只显示密码登录，`hybrid` 同时允许本地与 OIDC，`oidc` 关闭密码入口。`GET /auth/capabilities` 返回可展示入口。OIDC 使用部署固定的 discovery URL、client、回调和目标租户；登录入口为 `GET /auth/oidc/login`，回调为 `GET /auth/oidc/callback`。登录 state 既以摘要形式在服务端单次消费，也通过短期 HttpOnly、SameSite=Lax Cookie 绑定到发起登录的浏览器；回调缺失或不匹配该绑定时不会交换授权码。

OIDC 采用 Authorization Code + PKCE，短期一次性 state、nonce 和 verifier 保存于 PostgreSQL；回调先消费 state，再由 Authlib 按发现元数据与 JWKS 校验 ID Token。外部身份以 `(issuer, subject)` 唯一绑定，email 只作展示和碰撞拒绝，不会自动链接现有账号。组声明只接受字符串数组，并按部署白名单映射角色；未匹配时为 `viewer`。

## 初始化与登录

运行迁移后，在交互式终端执行 `./.venv/bin/python -m platform_services.identity.bootstrap`。依次输入租户短标识、名称、管理员邮箱和密码；密码使用隐藏输入，不放在命令参数、仓库或日志。该命令建立一个租户及其首个 `admin`，不会接管旧匿名会话或 Run。

`POST /auth/login` 接收 `{"email":"...","password":"..."}`。成功时返回当前用户、租户、角色与 CSRF Token，设置 `forgeagent_session` Cookie，默认 12 小时有效；未知账号、密码错误或停用账号均返回 401。`GET /auth/me` 返回同一主体信息；`POST /auth/logout` 需要 Cookie 和 `X-CSRF-Token`，成功返回 204、撤销服务端会话并清除 Cookie。

成功响应的字段为 `user_id`、`email`、`tenant_id`、`tenant_name`、`role`、`auth_method` 和 `csrf_token`。服务端数据库只保存 Cookie 随机令牌的摘要；CSRF Token 不作为身份凭据，不得放入 URL。浏览器写请求把登录或 `/auth/me` 返回的 CSRF Token 放入 `X-CSRF-Token`。登录请求本身无需此 Header。

管理员可通过 `GET /identity/users` 查看本租户账号，并以 `PATCH /identity/users/{id}` 提交 `role` 与 `active`；更新会撤销目标用户全部会话，且不能移除租户最后一名活跃管理员。

## 授权与错误语义

| 条件 | HTTP 结果 |
| --- | --- |
| 未登录、Cookie 无效或过期、账号停用 | `401` |
| 写请求缺少或错用 CSRF Token | `403` |
| 本租户对象上的角色不足 | `403` |
| 外租户或历史无归属对象 ID | `404` |

`viewer` 只读；`operator` 可创建会话和 Run、取消 Run；`approver` 可批准或拒绝；`admin` 可执行全部操作。对于带 ID 的写接口，先确认对象在当前租户可见，再判断角色。列表在 SQL 查询中先按租户过滤再分页；分页游标绑定租户范围。前端的按钮可见性只是提示，HTTP 授权仍由服务端执行。

OIDC 本身没有通用账号停用推送。本切片使用较短企业会话、每次请求本地 `active` 重验以及管理员会话撤销；SCIM、目录同步、单点注销和真实 IdP 联调不在当前验收范围。

`GET /runs/{id}/events` 的 EventSource 和 `GET /runs/{id}/report.xlsx` 的浏览器下载沿用同源 Cookie。SSE 在建立前确认 Run 可见，连接期间重验会话；登出后下一次检查终止流。文件下载会追加 `report_generated` 审计，记录请求用户 ID，但该事件只证明服务端生成了文件。Cookie 在本地环境允许 HTTP；正式网络部署仍需 TLS、身份源、限流及运维策略。

## 数据归属范围

新 API 创建的 Session 和 Run 写入 `tenant_id` 与 `created_by`。`GET /sessions`、会话轮次、Run、审批、报告、审计、历史事件、SSE 和运营列表均以当前主体的租户范围读取。迁移前两个字段为 NULL 的记录继续保存在数据库，但所有新登录用户不可见。业务服务目前仍读取全租户共用的固定模拟制造数据；真实业务数据授权和细粒度 ABAC 属后续设计。
