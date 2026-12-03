# ForgeAgent AI 开发指令

## 项目目标

ForgeAgent 是企业级智能生产运营 Agent 平台。平台层提供 Harness Core，制造场景提供生产、质量、设备、报表、知识库和审批能力。

## 当前阶段

M0–M10 已完成工程骨架、Harness 闭环、制造分析/Excel、LangGraph 审批恢复、会话与 Context、身份租户、观测、平台版本配置、制造范围与只读测试源、知识导入检索、企业治理、生产运行准备，以及设备知识与证据绑定教程的本地验收。M10 教程采用固定命令和持久状态机，高风险步骤由代码强制 PPE、停机、上锁挂牌与一次性人工确认；确认不代表检测到现场状态，平台仍无设备控制能力。M5.4 已有 DeepSeek 适配器和离线契约，但真实模型在线质量仍未验收；真实 IdP、MinerU、Langfuse、MES/ERP、生产证书、云备份和告警也不能用本地替身结论代替。范围见 `docs/DEVELOPMENT_PLAN.md` 与 `tasks/M10_EQUIPMENT_TUTOR_QA.md`。

## 必读文件

1. `AI_ENGINEERING_PRACTICES.md`
2. `docs/PROJECT_STRUCTURE.md`
3. 与任务相关的 `docs/` 文档
4. 当前 Issue 或任务记录

写 ForgeAgent 课程或技术博客时，核对所引用的提交、源码和测试记录；本地作者工作流与研究资料不属于公开发布内容。

## 技术边界

- 前端 Vue 3 和 TypeScript
- 后端 Python 和 FastAPI
- PostgreSQL、Redis
- 自研 Harness Core 加 LangGraph Workflow
- OpenTelemetry 和 Langfuse
- 业务服务与 Agent Runtime 分离
- 确定性计算、校验、权限和状态流转使用代码实现

## 开发要求

- 修改前检查 `git status` 和相关文档。
- 开发前写计划，说明文件、依赖、风险和测试。
- 小批量修改，保持 Diff 可读。
- 不修改无关文件，不擅自升级依赖。
- 不写入密钥、生产数据或敏感信息。
- 不把 Prompt 当作权限系统。
- 不让模型直接执行真实设备控制。
- 不删除现有功能和测试。
- 交付时填写开发报告并记录实际验证结果。

## 质量命令

依赖安装完成后，从根目录执行：

```text
make lint
make typecheck
make test
make eval
```

如果命令尚未实现，必须在报告中明确记录，不得声称检查通过。

