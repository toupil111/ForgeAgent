# M8.1 企业身份与账号生命周期

状态：Done（本地协议替身验收）

## 目标

在保留本地开发登录的前提下，增加部署固定的 OpenID Connect Authorization Code + PKCE 企业登录。外部身份源只证明主体和提供组声明；租户、角色、制造范围、审批及知识权限仍由 ForgeAgent 服务端保存和执行。

## 验收标准

1. 默认 `local` 模式行为不变；`hybrid` 可同时显示本地登录和企业登录，`oidc` 可关闭密码入口。
2. OIDC 端点、client ID/secret、目标租户和组映射只来自部署配置，浏览器、Prompt 和模型不能提供。
3. 登录开始生成一次性 state、nonce 和 PKCE verifier，只保存摘要/必要密文；state 还需用短期 HttpOnly Cookie 绑定发起浏览器。回调核对浏览器绑定、state、过期、issuer、audience、nonce、授权码和已验证 ID Token。
4. 外部身份以 `(issuer, subject)` 唯一绑定；相同邮箱不能接管已有本地或其他外部账号。首次登录可在配置租户内 JIT 建立用户，默认最小 `viewer` 角色。
5. 组声明只映射到预配置角色；本地数据范围不从 IdP 自动扩大。角色变化立即撤销该用户其他会话。
6. 管理员可列出租户用户、修改角色、启停账号并撤销全部会话；不能停用或降权最后一个活跃管理员，也不能跨租户操作。
7. 企业会话采用较短有效期并在每次请求重验本地账号状态。当前不宣称支持 SCIM 或 IdP 停用实时推送。
8. 更新 API、数据库、架构、ADR、README、前端登录页、测试和开发报告。

## 风险

- 不同 IdP 的组声明形态和注销能力不同，第一版只接受字符串数组并使用本地会话注销。
- JIT 创建必须防止邮箱碰撞导致账号接管。
- OIDC 发现、JWKS 和 token 交换需要网络；故障时必须失败关闭且不记录 token、code 或 client secret。

## 开发报告

### 修改

- 增加 `local`、`hybrid`、`oidc` 三种部署模式和通用 OIDC Authorization Code + PKCE 客户端；discovery、client、回调、目标租户和组映射只从服务端配置读取。一次性 state 通过短期 HttpOnly Cookie 绑定发起浏览器，拒绝跨浏览器回调。
- 数据库增加一次性 OIDC state、稳定的 `(issuer, subject)` 外部身份、身份来源、同步时间和会话认证方式。邮箱碰撞拒绝自动关联，停用账号不能继续使用已有会话。
- 管理员 API 与“账号生命周期”页面支持本租户用户列表、角色修改、启停和会话撤销；数据库事务保护最后一名活跃管理员。
- 登录页根据服务端 capability 展示允许的入口；企业会话和本地会话在工作台明确标识，默认 `local` 行为保持不变。
- 修复 Web 容器构建对混合 npm registry 的不稳定依赖，构建阶段固定官方 registry 并显式安装开发依赖。

### 验证

- `make migrate`：数据库升级至 `0015_enterprise_identity`。
- `make lint`、`make typecheck`：通过；Mypy 检查 123 个源码文件，Vue 类型检查通过。
- `make test`：后端 258 项通过、54 项按配置跳过；前端 59 项通过。
- `make test-integration`：PostgreSQL 54 项通过，包含 OIDC JIT、碰撞、角色同步、停用、最后管理员和会话撤销。
- `make eval`：M3 4/4、M4.2 5/5、M7.4 3/3；这些结果不代表真实企业 IdP 或在线模型质量。
- 前端生产构建、本地 `forgeagent_backend-0.1.0` wheel、Compose 配置和 API/Web 镜像构建通过；`/health`、`/ready` 和默认 local capability 通过。
- 浏览器使用临时管理员验证登录、管理员导航、账号列表、来源/状态、角色与停用入口；退出后精确删除临时账号。未修改真实管理员。

### 未验收范围

- 尚未连接 Entra ID、Okta、Keycloak 等真实企业 IdP，不宣称供应商兼容性通过。
- SCIM、目录同步、单点注销和 IdP 停用实时推送未实现；当前依靠短期 OIDC 会话及本地状态重验。
- TLS、登录限流、密钥管理和正式部署入口属于 M9。
