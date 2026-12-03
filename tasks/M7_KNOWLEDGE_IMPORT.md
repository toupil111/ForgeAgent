# M7.3 租户知识文档导入与 MinerU 解析

状态：Completed（本地协议与文本闭环验收；真实 MinerU 质量待验收）

## 背景与范围

ForgeAgent 已有制造查询、审批和报告能力，但还没有可管理的企业知识数据。M7.3 建立知识文档进入平台的受控边界：用户在当前租户上传文件，平台保存不可变文档版本并异步解析，最终形成可追溯到版本、页码或块序号的文本片段。M7.4 才使用这些片段做检索、引用和回答评估。

第一版支持直接读取 UTF-8 的 `.txt`、`.md`、`.markdown`，并为 `.pdf`、`.doc`、`.docx`、`.ppt`、`.pptx` 预留部署固定的 MinerU HTTP 适配器。默认本地模式不安装或启动 MinerU 模型；没有显式配置解析服务时，复杂文档受控失败，不能伪装成已解析。

本切片不支持用户提交 URL、不从互联网抓取文档、不接向量数据库、不实现知识问答、不允许模型选择文件路径或解析服务地址，也不解析宏、脚本或嵌入对象。

## 验收标准

1. 登录用户可在本租户创建文档、上传新版本、查看列表和版本详情；租户外 ID 返回 404，Viewer 只读，Operator、Approver 和 Admin 可上传及重试。
2. 文件名、扩展名、MIME、大小和 SHA-256 由服务端检查；内容保存到随机内部路径，数据库不保存绝对路径，下载或 API 不暴露主机文件系统位置。
3. PostgreSQL 保存文档、不可变版本、解析状态、尝试次数、受控错误码和片段。数据库外键同时携带租户 ID，阻止跨租户版本或片段关联。
4. 文档版本状态至少覆盖 `queued`、`parsing`、`completed`、`failed`；Worker 使用租约领取任务，崩溃后可回收。只有失败版本可重试，同一版本不能并发解析。
5. UTF-8 文本解析器生成顺序稳定、非空且有最大长度的片段，保存字符范围和内容哈希；片段只来自该版本的保存内容。
6. MinerU 适配器按官方 V1 Tasks 协议创建任务、上传原始字节、轮询逐文件状态和下载结果 ZIP；连接地址和凭据只来自 Worker 环境，严格限制同源结果 URL、ZIP 条目、解压大小和需要的 Markdown 文件。
7. MinerU 网络、认证、超时、任务失败、协议损坏、ZIP 路径穿越和输出超限映射为受控错误，不把远端正文、凭据、完整 URL 或文档内容写入日志和用户错误。
8. 单元测试覆盖上传合同、文本切片、状态流转、MinerU 生命周期和 ZIP 安全；PostgreSQL 集成测试覆盖租户边界、领取、完成、失败、重试及 API 权限。
9. 同步 README、PRD、架构、数据库、ADR、开发计划、目录、API 文档、任务清单和开发日志；执行完整质量命令、迁移、前端构建、wheel、Compose 与本地上传闭环。

## 实施计划

| 区域 | 文件与依赖 |
| --- | --- |
| 领域合同 | `domain_services/knowledge/` 定义文档类型、解析结果、片段和确定性文本切分；不依赖 FastAPI、SQLAlchemy 或 MinerU。 |
| 持久化 | `platform_services/knowledge/` 保存文档、版本、片段和租约；`0013` 迁移建立复合租户约束与状态检查。 |
| 文件边界 | `platform_services/files/` 使用随机对象键和原子写入保存本地开发文件；API 只传流，不接受路径。 |
| MinerU | `adapters/mineru_http/` 实现部署固定的 V1 Tasks 客户端、轮询和 ZIP 验证；默认不开启。 |
| Worker | 新增独立 `knowledge_worker` 进程，按 PostgreSQL 租约扫描任务；不复用 Agent Run 队列和状态机。 |
| API / Web | 新增 `/knowledge/documents` 上传、列表、详情与重试接口，以及租户知识文档页面。 |
| 证据 | 单元、HTTP、PostgreSQL 和 Compose 闭环；更新正式文档和开发报告。 |

## 依赖、风险与测试

- 依赖 M5.2 的服务端租户身份；知识授权第一版以租户成员可读、角色控制写入，细粒度文档 ACL 留给后续明确切片。
- API 与解析 Worker 必须共享同一受控文件根目录；本地 Compose 使用命名卷，正式对象存储适配器留待生产部署阶段。
- 上传请求可能在网络中断后留下临时文件；只有数据库事务成功后才发布最终对象，失败清理不能删除其他版本。
- MinerU 属于高资源外部解析器，必须限制单文件大小、并发、任务超时和输出体积。当前只验证协议替身；没有运行真实 MinerU 模型时不得声称复杂 PDF 质量已验收。
- 执行 `make migrate`、`make lint`、`make typecheck`、`make test`、`make test-integration`、`make eval`、前端构建、wheel、镜像、Compose 配置、本地文本上传闭环和 `git diff --check`。

## 开发报告

### 已交付

- 新增 `knowledge_documents`、`knowledge_document_versions` 和 `knowledge_chunks`，使用复合租户外键、不可变版本号、状态检查、租约、心跳和 token fencing。
- API 提供文档创建、列表、详情、原始字节上传、失败重试和片段查看；Viewer 只读，Operator、Approver、Admin 可写，跨租户对象返回 404。
- 原件由本地对象存储使用随机键和原子替换保存；API 不接受路径。Worker 读取后重新核对数据库 SHA-256，摘要不符以 `KnowledgeObjectDigestMismatch` 失败。
- `.txt`、`.md`、`.markdown` 使用 UTF-8 确定性切片；PDF 和 Office 通过部署固定的 MinerU V1 Tasks 客户端创建任务、上传、轮询逐文件状态并安全读取同源 ZIP。
- 新增独立 `knowledge-worker`、共享 Compose 命名卷、Vue 知识页面及 API/架构/数据库/ADR/研究文档。M7.4 的检索、引用和问答未提前实现。

### 实际验证

- `make lint`、`make typecheck`、`make test`、`make test-integration`、`make eval` 通过。
- `make test`：后端 233 passed、53 skipped；前端 55 passed。`make test-integration`：真实 PostgreSQL 53 passed。
- 定向知识测试 16 项通过：13 项单元/协议测试与 3 项 PostgreSQL/API 集成测试。覆盖文本切片、对象键、摘要篡改、MinerU 生命周期、逐文件失败、同源 URL、ZIP 路径、租户范围、上传合同、角色和失败重试。
- 前端生产构建、`pip wheel --no-deps backend`、API/Web/knowledge-worker 镜像构建、`docker compose config --quiet` 和 `git diff --check` 通过。环境未安装 `build` 模块，因此 wheel 改用项目现有 `pip wheel` 构建路径完成。
- Compose Markdown 上传在 1 次尝试后以 `utf8_text_v1` 完成，生成 3 个片段；默认 `MINERU_MODE=disabled` 的 PDF 以 `MinerUNotConfigured` 失败，重试后尝试数从 1 增至 2 且继续安全失败。
- Compose 首次验收发现空 `MINERU_BASE_URL` 被解析为非法 URL并使 Worker 重启；已把 disabled 模式的空可选变量归一化为 `None`，增加回归测试并重建验证。

### 未完成与限制

- 未连接或运行真实 MinerU 模型，不能宣称 PDF、Office、OCR、表格和版面质量通过。当前只验证官方 V1 Tasks 协议替身和默认故障关闭行为。
- 细粒度文档 ACL、恶意文件扫描、正式对象存储、原件下载、向量索引、检索、引用和回答评估属于后续切片。
