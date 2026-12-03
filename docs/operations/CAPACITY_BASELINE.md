# 本地容量与延迟基线

## 用途

`infra/scripts/capacity_baseline.py` 是轻量回归探针，用于发现同一开发机上的明显性能退化，不是生产压测工具，也不能推导并发用户数或硬件规划。

```bash
make capacity-baseline
```

默认并发 10、共 100 次，在 `/health` 与 `/ready` 间轮询，记录成功率、吞吐和 p50/p95/p99。结果写入 `.forgeagent-data/benchmarks/`。

可为已认证只读接口提供 Cookie 和路径：

```bash
.venv/bin/python infra/scripts/capacity_baseline.py \
  --requests 200 --concurrency 20 \
  --path /health --path /ready
```

不要用该脚本高频压测 `/auth/login`：密码哈希和限流应通过专门的安全容量方案测试。正式容量验收应在接近生产的网络、数据库、Redis、对象存储和观测配置中进行，覆盖 Run 创建、SSE、知识搜索、报告下载和 Worker 队列，并记录数据规模、硬件、版本、热身、持续时长及错误预算。

发布门禁只要求本机探针无错误，不设置伪造的通用延迟 SLO。生产 SLO 应由产品流量和基础设施基线共同确定。
