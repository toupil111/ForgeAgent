# M9.2 恢复与容量验收

状态：Done（本地验收）

## 目标与范围

- PostgreSQL、知识原件和签发报告形成带摘要清单的本地备份包。
- 恢复到一次性隔离数据库，不覆盖主库或对象卷。
- 验证 Redis 消息丢失后的 PostgreSQL Run 扫描恢复。
- 验证 PostgreSQL 故障时就绪探针 503，恢复后 200。
- 采集本机只读请求延迟基线，形成发布门禁证据。

## 非目标

- 本地数字不是生产容量、SLO 或 RPO/RTO 承诺。
- 不替代云快照、跨区域对象复制、KMS 和正式告警平台。
- 不在脚本中保存账号密码、Cookie、CSRF 或数据库密钥。

## 验收

- [x] 备份包摘要、迁移版本和 Git commit 可核对。
- [x] `pg_restore` 在隔离库成功，关键表可查询，脚本清理隔离库。
- [x] queued Run 经 Worker 停止和 Redis 重启后完成。
- [x] `/ready` 在数据库暂停/恢复时为 503/200。
- [x] 本地容量探针 0 错误并输出 p50/p95/p99。
- [x] 发布门禁使用真实演练 JSON 通过。

## 开发报告

### 实际演练

- 备份 `20261203T041613Z`：PostgreSQL custom dump 211,491 字节；知识归档 1,136 字节；报告归档 331 字节。Manifest 保存三个 SHA-256、迁移 `0016_m8_governance_completion` 和起始提交 `5809ea2`。
- 恢复到一次性数据库，验证 36 张 public 表、80 条 Run、全部租户治理审计哈希链和对象归档；成功后隔离数据库已删除，主库/对象卷未覆盖。
- Run `cbe56401-698c-4380-bb54-001ce58e1dcd` 在 Worker 停止时入队，Redis 重启后由 PostgreSQL 恢复扫描完成。数据库暂停时 `/ready=503`，恢复后 `/ready=200`。临时 Run、用户和会话已精确删除。
- 本机只读基线：100 请求、并发 10、100/100 成功、0 错误；吞吐 136.034 req/s，平均 71.007 ms，p50 55.829 ms、p95 140.856 ms、p99 145.772 ms。
- `release_gate.sh` 使用真实 deployment/restore/recovery/capacity JSON 通过；证据保存在被 Git 忽略的 `.forgeagent-data`。

### 全量质量结果

- `make lint`、`make typecheck`、`make test`、`make test-integration`、`make eval` 通过。
- 后端 264 项普通测试、55 项 PostgreSQL 集成、前端 60 项测试通过。
- 固定评估为 M3 4/4、M4.2 5/5、M7.4 3/3；不代表在线 LLM 或语义 RAG 质量。
- 前端生产构建、Python Wheel、本地和生产参考 Compose 解析、四个应用镜像及 `git diff --check` 通过。

### 边界

本地恢复和延迟不是生产 RPO/RTO、SLO 或容量承诺。云数据库快照、对象存储版本/KMS、跨区域恢复、长时压测和真实告警渠道仍需目标环境验收。
