# M8.2 Langfuse、模型用量与预算

状态：Done（本地验收）

- 只接收供应商响应中的真实 Token；规则模型不估算 Token。
- 外部调用前按租户月度累计检查预算，`(run_id, sequence)` 幂等记账。
- 价格为 0 时成本保持 `NULL`，不伪造成本。
- PostgreSQL 是权威账本；Langfuse v3 仅接收不含 Prompt/回答的可选镜像，失败不阻断 Run。

预算按调用前已知累计值检查，因此单个在途请求可能越过上限。真实 DeepSeek 和真实 Langfuse 在线链路尚未验收。本地已验证用量幂等、成本汇总和预算阻断。
