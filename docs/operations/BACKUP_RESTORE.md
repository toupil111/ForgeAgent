# 备份、恢复与故障演练

## 数据权威

PostgreSQL 是 Run、审批、会话、配置、身份、审计和治理事件的权威存储。知识原件与签发报告位于文件对象存储。Redis 只保存可重建的临时队列和登录限流状态，不作为业务恢复源。

## 本地备份包

确保 Compose 的 PostgreSQL 与 API 正在运行：

```bash
make backup
```

`infra/scripts/backup.sh` 使用 PostgreSQL custom-format dump，并从 API 挂载卷复制知识和报告对象。最终压缩包包含：

- `postgres.dump`
- `knowledge.tar.gz`
- `reports.tar.gz`
- `manifest.json`：UTC 时间、Alembic revision、Git commit、大小和 SHA-256

输出默认在 `.forgeagent-data/backups/`，已被 Git 忽略。脚本不复制 `.env` 或 secret。备份包本身含业务数据，必须由部署环境加密、限制访问并按保留策略清理。

## 隔离恢复

```bash
./infra/scripts/restore_drill.sh .forgeagent-data/backups/forgeagent-backup-....tar.gz
```

脚本先核对全部摘要和对象归档可读性，再创建唯一的 `forgeagent_restore_*` 数据库，执行 `pg_restore`，核对迁移版本、公开表、Run 数量，并重算全部租户治理审计事件的哈希和前序链接，最后删除隔离数据库。它不会覆盖主数据库或对象卷。JSON 证据写到 `.forgeagent-data/recovery/`。

本地脚本验证的是逻辑可恢复性，不包含生产 RPO/RTO、加密恢复密钥、跨区域复制或云对象存储版本恢复。生产应使用提供商快照加逻辑导出，并定期在隔离账号/网络中恢复。

## 队列与数据库故障

故障演练需要专用本地账号，且会创建一个普通 echo Run：

```bash
FORGEAGENT_DRILL_EMAIL='drill@example.test' \
FORGEAGENT_DRILL_PASSWORD='read-from-password-manager' \
./infra/scripts/recovery_drill.sh
```

脚本停止 Worker 后创建 queued Run，再重启 Redis 使队列消息丢失；Worker 启动后必须通过 PostgreSQL 恢复扫描完成该 Run。随后暂停 PostgreSQL，`/ready` 必须返回 503；恢复数据库后必须回到 200。凭据只从调用环境读取，不写入报告。

## 生产运行指标

至少告警以下状态：

- `/ready` 连续失败、数据库连接池耗尽、Redis 不可达；
- queued/processing Run 最老年龄、Worker 恢复扫描量与租约过期量；
- 登录 429/503 速率异常；
- 备份失败、最近成功备份年龄、恢复演练失败；
- 治理审计链验证失败、对象摘要不匹配；
- p95/p99 延迟和 5xx 比例超过经过容量测试确定的阈值。

仓库当前没有绑定具体 PagerDuty、邮件或云告警供应商，因此不能声称真实告警通知已验收。
