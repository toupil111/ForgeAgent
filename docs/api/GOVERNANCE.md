# Governance API

所有接口使用 Cookie 身份；治理接口仅管理员可用，PUT 还要求 `X-CSRF-Token`。

- `GET/PUT /governance/budget`：月 Token/成本上限和当月真实用量。
- `GET/PUT /governance/retention`：审计、报告保留天数和 legal hold。
- `GET /governance/audit`：倒序分页，并返回 `chain_valid`。
- `GET /governance/audit/export`：导出最近 100 条 CSV。

规则模型不会出现在用量统计中。未配置价格时成本未知，不解释为 0 成本。
