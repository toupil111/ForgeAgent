# 测试目录规划

测试代码随功能逐步建立，目录按验证目标划分：

- `unit/`：单元测试
- `integration/`：数据库、Redis、API 和 LangGraph 集成测试
- `e2e/`：完整业务流程测试
- `evaluation/`：Agent 和 RAG 黄金样本评估
- `fixtures/`：测试数据和模拟外部服务

当前尚未开始业务代码开发，因此这里先保存测试约定。每个测试文件应能关联到 Issue 或验收标准。
