# ForgeAgent 部署与入口安全

## 结论

仓库提供本地 Compose 和生产边界参考，但不把 Compose 当作完整生产平台。生产部署至少需要受管证书、独立密钥存储、私有网络、数据库备份、日志/指标采集和变更审批。

## 入口链路

```text
Browser -- HTTPS --> Nginx/Web -- private HTTP --> FastAPI
                                          |--> Worker / Knowledge Worker
FastAPI / Workers -- private network --> PostgreSQL / Redis
```

- `infra/deploy/nginx-tls.conf.template` 只接受 TLS 1.2/1.3，HTTP 永久跳转 HTTPS，并设置 HSTS 和基础安全响应头。
- API、PostgreSQL、Redis 在生产覆盖文件中没有宿主机端口；只有 Web 入口暴露 80/443。
- FastAPI 使用明确的 `TRUSTED_HOSTS`，非本地环境要求 `REQUIRE_HTTPS=true`，OIDC 回调也必须是 HTTPS。
- 只有内部 Web 代理能访问 API 时才允许 Uvicorn 信任转发头。若部署拓扑不同，必须把 `FORWARDED_ALLOW_IPS` 改为实际代理网段，不能直接照抄 `*`。

## 密钥

生产覆盖文件使用 Docker secrets 挂载文件。ForgeAgent 明确支持：

- `DATABASE_URL_FILE`
- `OIDC_CLIENT_SECRET_FILE`
- `DEEPSEEK_API_KEY_FILE`
- `MANUFACTURING_SOURCE_API_KEY_FILE`
- `MINERU_API_KEY_FILE`
- `LANGFUSE_SECRET_KEY_FILE`

应用会拒绝目录、空文件、NUL 字节和超过 64 KiB 的密钥文件。密钥值不应进入 `.env`、镜像层、Git、备份包或运维报告。轮换时应由密钥系统更新挂载，再滚动重启使用者；数据库凭据轮换要先建立兼容窗口。

## 登录限流

本地密码登录使用 Redis 原子计数：默认 5 次失败/5 分钟后锁定 15 分钟。键只包含规范化邮箱和连接来源地址的 SHA-256，不含明文邮箱或密码。正确登录清除该主体计数；Redis 不可用时登录返回 503，不绕过保护。OIDC 身份提供方仍需配置自己的暴力破解和 MFA 策略。

可通过以下变量调整，但上线前必须按风险评审：

```text
LOGIN_RATE_LIMIT_ATTEMPTS=5
LOGIN_RATE_LIMIT_WINDOW_SECONDS=300
LOGIN_RATE_LIMIT_LOCK_SECONDS=900
```

## 发布前检查

```bash
make deployment-check
docker compose --profile app config --quiet
make lint
make typecheck
make test
make test-integration
make eval
npm --prefix frontend run build
```

生产覆盖文件需要部署者提供全部 secret 文件和 `PUBLIC_HOST`；只检查模板可运行 `make deployment-check`。完整发布门禁还要求最近一次恢复、故障恢复和容量证据，见 `docs/operations/RELEASE_ROLLBACK.md`。

本地可用一次性自签证书核对 TLS 握手、HSTS 和 HTTP 308；证书与容器在命令退出时删除：

```bash
make tls-smoke
```

这个结果只说明模板可运行，不能代替 CA 证书、域名和续期验收。

## 尚需目标环境验收

- CA 签发证书、续期和吊销；仓库不生成“生产证书”。
- WAF、负载均衡器、可信代理网段和公网 DNS。
- 企业 IdP、DeepSeek、MinerU、Langfuse 和真实 MES/ERP。
- 托管数据库、对象存储、KMS、跨可用区与真实告警渠道。
