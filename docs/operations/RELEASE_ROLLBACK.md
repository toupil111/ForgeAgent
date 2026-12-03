# 发布、门禁与回滚

## 发布原则

数据库迁移、读取方和写入方必须按兼容顺序发布。M7.2 曾因 Worker 先写新快照而旧 API 无法读取，说明滚动发布必须遵循“先部署兼容读取方，再部署新写入方，最后清理旧格式”。

## 门禁证据

准备同一目录下四个 JSON：

- `deployment-check.json`
- `restore.json`
- `capacity.json`
- `recovery.json`

其中 `status` 都必须为 `passed`。再执行：

```bash
./infra/scripts/release_gate.sh .forgeagent-data/release-evidence
```

门禁还检查 Compose 解析、Git Diff、`/health` 和 `/ready`。它不替代 CI 的 lint、类型、测试、评估、镜像扫描和人工变更审批。

## 回滚顺序

1. 停止新的写流量和新 Run；不要先删除数据库或对象。
2. 判断迁移是否向后兼容。兼容时只回滚 API/Worker/Web 镜像；不兼容时必须使用预先评审的 downgrade 或前向修复。
3. Worker 回滚前确认旧版本能读取已保存的 Agent/Tool/Workflow/Policy 和 Step 快照。
4. 回滚后执行 `/health`、`/ready`、登录、只读查询和一条规则模型 Run。
5. 核对 queued/processing Run、审批、治理链和报告摘要，再恢复流量。
6. 保存事件时间线、版本、操作者、验证结果和后续行动。

Alembic downgrade 不是默认回滚按钮。涉及数据删除、列收窄或触发器变化时优先前向修复；只有在隔离恢复演练证明安全后才执行数据层回退。

## 失败处置

- 新版本不健康：停止滚动，恢复上一镜像，数据库保持不动。
- Redis 故障：Run 仍以 PostgreSQL 为权威；恢复 Redis/Worker 后由扫描补投。
- PostgreSQL 故障：停止写入，使用已验证快照恢复；不要用 Redis 重建业务状态。
- 对象摘要不匹配：停止交付该对象，从受控备份恢复并保留审计证据。
- 审计链失败：冻结保留清理和治理变更，先调查，不自动“修复”历史事件。
