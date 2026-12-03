# M9.1 部署与入口安全

状态：Done（本地验收）

## 目标与范围

- Redis 原子登录失败计数、锁定和 `Retry-After`。
- Redis 不可用时本地登录失败关闭。
- 生产配置拒绝默认数据库凭据、HTTP、通配 Host 和非 HTTPS OIDC 回调。
- API、Worker 和外部适配器支持显式 `*_FILE` 密钥。
- 提供 TLS 入口与生产 Compose 参考、发布和回滚手册。

## 非目标

- 不生成或提交生产证书、密钥和真实凭据。
- 不把本地 Compose 称为高可用生产平台。
- 不在本轮接入真实 IdP、DeepSeek、MinerU、Langfuse 或 MES/ERP。

## 风险

- 代理 scheme/来源地址配置错误可能导致重定向循环或错误聚合限流。
- 限流 Redis 故障会暂时阻止本地密码登录；已有会话仍按数据库状态工作。
- Secret 文件轮换仍需要部署系统协调滚动重启。

## 验收

- [x] 单元测试覆盖锁定、成功清除、故障关闭、摘要键和生产配置。
- [x] Compose 中达到失败阈值返回 429，带 `Retry-After`；正确账号不绕过锁定。
- [x] Redis 停止时登录返回 503，恢复后正常。
- [x] TLS/Compose 模板离线安全检查和本地 HTTPS 演练通过。
- [x] 全量质量门禁、镜像与健康检查通过。

## 开发报告

### 实现

- `RedisLoginRateLimiter` 使用 Lua 原子增加失败次数和创建锁定键；邮箱与连接地址先做 SHA-256。API 正式装配限流器，Redis 异常返回 503。
- `Settings` 在 staging/production 拒绝默认数据库连接、通配 Host、HTTP 和不安全 OIDC 回调；FastAPI 装配 Trusted Host 与按配置启用的 HTTPS redirect。
- 共用密钥读取器支持数据库、OIDC、DeepSeek、MES/ERP、MinerU 和 Langfuse 的 `*_FILE`。
- 生产 Compose 覆盖文件移除 API/数据库/Redis 宿主机端口，TLS 模板设置 1.2/1.3、HSTS 与安全响应头。

### 实际验证

- 认证/配置专项测试 6 项通过；全量后端普通测试 264 项通过、55 项集成按默认配置跳过，前端 60 项通过。
- 容器登录错误序列为 `401, 401, 401, 401, 429`，锁定响应 `Retry-After: 900`；锁定期正确密码仍为 429。一次性账号验证 `401 → 200 → 401`，证明成功登录清除旧计数；账号、会话和 Redis 键已删除。
- 停止 Redis 后登录为 503，恢复后 Redis、API 与 Worker 健康。
- `make deployment-check` 10/10 通过；生产覆盖文件在全部 secret 路径占位时可由 Compose 解析，最终 API/PostgreSQL/Redis 端口为空，Web 只映射 80/443。
- `make tls-smoke` 使用一次性自签证书启动 Nginx，HTTPS `/api/health`、HSTS 和 HTTP 308 通过；证书和容器已删除。
- API、Worker、Knowledge Worker、Web 镜像重建并启动，`/health`、`/ready` 为 200；Wheel 构建成功。

### 边界

没有验证 CA 证书、真实域名/WAF、企业 IdP、真实外部服务或告警通知。`infra/deploy` 是部署边界参考，不是高可用生产平台声明。
