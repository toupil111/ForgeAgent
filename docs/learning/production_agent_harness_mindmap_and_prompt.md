# 生产级 Agent Harness 知识体系

> 用途：作为 Agent / AI 应用 FDE 的学习地图，也可作为 XMind
> 思维导图的导入源。 核心定义：Harness 是围绕 Agent
> 的运行时控制系统，负责组织模型、上下文、工具、工作流、权限、状态、可靠性、观测与运维。

## 生产级 Agent Harness

### 1. 决策与编排层：决定任务怎么做

#### 意图识别（Intent Recognition）

-   识别用户目标、业务类型、约束条件
-   判断信息是否充分，必要时追问
-   区分查询、分析、生成、执行等任务 \#### 路由与调度（Routing &
    Dispatch）
-   选择 Agent、Tool 或 Workflow
-   基于意图、能力、权限、成本和负载路由
-   支持规则路由与模型辅助路由 \#### 任务规划（Planning）
-   将复杂目标拆解为可执行步骤
-   明确依赖关系、输入、输出和完成条件
-   处理动态计划与计划修订 \#### 工作流与协作（Workflow & Coordination）
-   顺序、并行、条件分支、循环
-   多 Agent 协作与结果汇总
-   明确哪些步骤由确定性代码执行，哪些步骤需要 LLM 推理

### 2. 运行与上下文层：决定 Agent 如何持续运行

#### Agent Runtime / Loop

-   Model → Tool Call → Tool Result → Model 的执行循环
-   终止条件、最大步数、超时和中断
-   单 Agent 与多 Agent Runtime \#### Context Engineering
-   系统指令、用户输入、工具结果、业务资料的组装
-   上下文窗口预算、裁剪、压缩和优先级
-   防止无关内容污染上下文 \#### Memory Management
-   短期记忆：当前任务内的信息
-   长期记忆：跨会话保留的用户或业务知识
-   记忆写入、检索、更新、过期与删除策略 \#### State / Session
    Management
-   Session：持续交互会话
-   State：任务当前状态和中间结果
-   Checkpoint：关键节点持久化
-   恢复任务、跨请求续跑和并发隔离

### 3. 工具与执行层：决定 Agent 能做什么、在哪里做

#### Tool Registry

-   工具注册、发现、描述和 Schema
-   Function Calling、MCP、REST API
-   工具版本、超时、输入输出校验 \#### Execution Environment / Sandbox
-   进程、容器或受限执行环境
-   文件系统、网络、命令执行隔离
-   资源配额、执行时限和环境清理 \#### Permission & Policy
-   RBAC：基于角色的访问控制
-   ABAC：基于属性的访问控制
-   工具级、数据级、操作级授权
-   最小权限原则与策略校验 \#### Human-in-the-loop
-   高风险动作审批
-   人工确认、接管、拒绝和补充信息
-   审批结果回写状态并恢复工作流
-   人工审批不能替代设备安全联锁

### 4. 安全与可靠性层：决定系统是否可控、可恢复

#### Security & Guardrails

-   Prompt Injection 防护
-   输入校验、输出校验和敏感信息过滤
-   工具调用参数校验与越权防护
-   不可信文档、网页和工具结果隔离 \#### Reliability & Recovery
-   Timeout：超时控制
-   Retry：重试与退避
-   Circuit Breaker：熔断
-   Idempotency：幂等，避免重复写入
-   Checkpoint / Resume：断点恢复
-   Compensation：补偿操作与事务边界 \#### Data Governance
-   多租户、部门和用户数据隔离
-   数据脱敏、加密、保留和删除
-   数据来源、版本与血缘追踪
-   模型上下文中的数据合规控制

### 5. 观测与质量层：决定如何定位问题、证明效果

#### Observability & Tracing

-   Trace：一次任务的端到端链路
-   Span：模型调用、工具调用和工作流步骤
-   Logs：结构化日志与错误上下文
-   Metrics：成功率、延迟、失败率、人工接管率 \#### Evaluation & Testing
-   离线评估集与黄金样本
-   工具调用正确性、答案准确性、任务完成率
-   RAG 检索质量与引用正确性
-   回归测试、对抗测试和端到端测试
-   人工评估与线上反馈 \#### Cost & Performance
-   Token、模型调用次数、工具调用成本
-   单任务成本、预算上限和成本告警
-   模型路由、缓存、批处理和并发控制
-   延迟、吞吐量和资源利用率

### 6. 平台与运维层：决定能否规模化运营

#### Multi-tenancy

-   租户、组织、部门、用户隔离
-   每租户独立配置、知识库和权限
-   配额、限流和账单归属 \#### Configuration Management
-   模型、Prompt、工具、策略和参数配置
-   环境配置：开发、测试、生产
-   配置审计、变更记录和安全管理 \#### Version & Release Management
-   Agent、Prompt、Tool、Workflow 版本化
-   评估门禁、灰度发布和回滚
-   变更影响分析与兼容性管理 \#### Deployment & Scaling
-   服务部署、任务队列和异步执行
-   并发控制、水平扩缩容和资源隔离
-   健康检查、故障转移和灾备 \#### Integration & Extensibility
-   ERP、MES、CRM、WMS、数据库和企业 API
-   MCP Server、Webhook、消息队列
-   插件机制、适配器和领域服务集成

## 端到端任务执行链路

### 1. 接收请求

-   身份认证、租户识别、用户权限检查 \### 2. 理解与规划
-   意图识别、缺失信息追问、任务拆解 \### 3. 路由与编排
-   选择 Agent / Tool / Workflow
-   建立执行依赖与完成条件 \### 4. 执行与状态管理
-   查询业务数据、调用工具、记录状态
-   校验结果、保存 Checkpoint \### 5. 推理与生成
-   确定性计算交给代码
-   需要理解和归纳的部分交给 LLM
-   需要企业知识时使用 RAG \### 6. 审批与交付
-   高风险动作进入人工审批
-   生成文件、写回业务系统或返回结果 \### 7. 观测与持续改进
-   记录 Trace、成本、质量和反馈
-   进入评估集，推动 Prompt / Tool / Workflow 迭代

## 生产制造案例：生产日报 Agent

### 用户目标

-   查询昨天生产数据
-   分析异常原因
-   生成 Excel 报表
-   提交主管审核 \### 工具与服务
-   get_production_data：查询 MES / SQL
-   get_machine_alarm：查询设备报警
-   calculate_kpi：Python 计算产量、良品率、设备利用率
-   retrieve_sop：检索维修手册和 SOP
-   generate_excel：生成 Excel
-   submit_for_approval：提交审批 \### 执行流程
-   校验日期、工厂、产线和用户权限
-   查询生产、质量、设备数据
-   校验数据完整性和时间口径
-   使用 Python 计算 KPI
-   使用 LLM 结合报警与 SOP 分析异常
-   生成 Excel 并保存
-   暂停工作流等待主管审批
-   审批通过后交付并记录 Trace \### 关键生产级控制
-   查询工具只读优先
-   写操作使用权限策略和审批
-   工单创建使用幂等键
-   PLC 参数修改不得由普通 LLM 直接执行
-   设备控制必须服从专门控制系统、现场规程和安全联锁

## 技术选型地图

### Runtime

-   Pi：学习轻量 Agent Runtime、Session、Tool、Extension
-   OpenHands：学习 Agent 执行环境、Workspace、事件和 Sandbox \###
    Workflow
-   LangGraph：状态图、Checkpoint、Interrupt、恢复 \### Tools &
    Integration
-   Function Calling
-   MCP
-   REST API、Webhook、消息队列 \### Storage
-   PostgreSQL：业务数据、任务状态、审计记录
-   Redis：缓存、队列和短期状态
-   向量数据库：知识检索场景按需引入 \### Observability & Evaluation
-   Langfuse
-   OpenTelemetry
-   DeepEval / Ragas（按评估目标选用） \### Deployment
-   Docker
-   Kubernetes（规模和运维需求出现后再引入）

## 学习路线

### 第一阶段：做出可运行的 Agent

-   Agent Loop
-   Tool Calling / MCP
-   Context Engineering
-   Session / State
-   Routing
-   Workflow \### 第二阶段：做成可靠的业务系统
-   Permission / Policy
-   Human Approval
-   Checkpoint / Recovery
-   Retry / Timeout / Idempotency
-   Security / Guardrails
-   Observability
-   Evaluation
-   Cost Management \### 第三阶段：做成可运营的平台
-   Multi-tenancy
-   Configuration / Version
-   Deployment / Scaling
-   Data Governance
-   Integration / Extensibility

## 架构原则

-   不要为了多 Agent 而多 Agent：能用 Tool 或普通服务解决的，不必创建
    LLM Agent。
-   确定性任务交给代码：计算、校验、权限判断、状态流转不应依赖模型猜测。
-   LLM 负责理解与推理：意图理解、模糊信息归纳、非结构化内容分析。
-   Workflow 负责流程约束：关键步骤、分支、审批和恢复应显式建模。
-   权限在系统层执行：不能只靠 Prompt 告诉模型不能做什么。
-   生产系统必须可观测、可评估、可恢复、可审计。

## 可复用提示词：生成 / 扩展生产级 Agent Harness 架构

你是一名资深 Agent 系统架构师和企业级 AI 应用
FDE。请基于以下背景，帮助我设计一个生产级 Agent Harness。

### 目标

设计一套可落地、可扩展、可观测、可恢复、可审计的企业 Agent
系统。不要只罗列 Agent
名词，要说明每个模块的职责、输入输出、调用关系、状态变化和失败处理。

### 设计要求

1.  先明确业务目标、用户角色、业务流程和成功指标。
2.  判断哪些能力应该由普通代码 / Tool 实现，哪些环节确实需要 LLM
    Agent，哪些环节应该由 Workflow 控制。
3.  设计 Intent Recognition、Routing、Planning、Orchestration 和 Agent
    Runtime。
4.  设计 Context、Memory、Session、State、Checkpoint 的边界与数据结构。
5.  设计 Tool Registry、Tool Schema、MCP / API
    集成、执行环境和权限策略。
6.  设计
    Human-in-the-loop：哪些动作需要审批、谁审批、拒绝或超时如何处理。
7.  设计 Security、Guardrails、Prompt Injection
    防护、数据隔离和敏感信息处理。
8.  设计 Timeout、Retry、Idempotency、Circuit Breaker、Compensation 和
    Recovery。
9.  设计 Observability：Trace、Span、结构化日志、业务指标和告警。
10. 设计
    Evaluation：离线评估集、任务成功率、工具调用正确率、回归测试和线上反馈。
11. 设计 Cost & Performance：Token
    预算、模型路由、并发、延迟、缓存和单任务成本。
12. 设计
    Multi-tenancy、Configuration、Versioning、灰度发布、回滚和部署扩缩容。
13. 给出模块边界、架构图、关键时序图、数据模型、API / Tool Schema
    和目录结构。
14. 给出
    MVP、生产化和平台化三个阶段的实施计划，并明确每阶段暂时不做什么。

### 输出结构

-   A. 业务问题与边界
-   B. 总体架构图（Mermaid）
-   C. Harness 分层与模块职责
-   D. Agent / Tool / Workflow 划分依据
-   E. 关键执行时序
-   F. State / Session / Memory / Checkpoint 数据设计
-   G. Tool Schema 与权限矩阵
-   H. 异常处理、幂等和恢复策略
-   I. 安全、审计与数据治理
-   J. 观测、评估和成本指标
-   K. 技术选型及取舍理由
-   L. MVP 到生产级的迭代路线
-   M. 风险清单与验收标准

### 业务背景（由我补充）

-   行业 / 场景：
-   用户角色：
-   主要任务：
-   现有系统与数据源：
-   允许 Agent 执行的操作：
-   禁止 Agent 执行的操作：
-   人工审批要求：
-   并发规模与 SLA：
-   数据安全与合规要求：
-   预算与技术栈限制：

### 特别约束

-   不要为了使用多 Agent 而拆分 Agent。
-   能用确定性代码完成的计算、校验和状态流转，不要交给 LLM。
-   不要把 Prompt 当作权限系统；权限必须由服务端强制执行。
-   不要让 LLM 直接执行高风险设备控制或资金操作。
-   对每项关键设计说明"为什么这样设计、替代方案是什么、代价是什么"。
-   对不确定的信息明确标注假设，不要编造业务规则或性能数据。
