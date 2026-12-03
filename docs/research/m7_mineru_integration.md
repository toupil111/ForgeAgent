# M7.3 MinerU 解析服务接入研究

研究日期：2026-12-03

目标版本：MinerU 4.2.3 官方开源接口

问题：ForgeAgent 如何在不把文件路径、解析地址或凭据交给模型和用户的前提下，异步解析租户文档并保存可追溯结果？

## 官方接口事实

MinerU 官方仓库列出 PDF、图片、Office、OpenDocument、EPUB、OFD、HTML、MHTML、CSV/TSV 等输入；纯文本和 Markdown 不需要解析器，适合由应用直接读取。解析结果可包含 Markdown、`middle_json`、结构化内容和图片。

MinerU 4.2.3 自托管服务由 `mineru-kit api-server` 启动，可配置 Bearer API Key、并发、任务超时、结果保留时间和质量 tier。ForgeAgent 采用它的 V1 Tasks 协议，而不依赖进程内 Python 实现：

1. `POST /v1/tasks` 创建任务，服务端返回稳定 `task_id`、`file_id` 和上传动作。
2. `PUT /v1/tasks/{task_id}/uploads/{file_id}` 以 `application/octet-stream` 上传原始字节；这不是 multipart。
3. `GET /v1/tasks/{task_id}` 轮询顶层和逐文件状态。HTTP 200 不代表解析成功，必须检查每个 `files[].status` 与 `files[].error`。
4. 成功文件给出 `result_url`，默认结果 ZIP 包含 Markdown、Middle JSON、结构化内容和图片。
5. `POST /v1/tasks/{task_id}/cancel` 可取消未完成文件；已完成文件保留。

请求级错误使用非 2xx 和 `error.code`；异步解析错误通常出现在轮询响应的逐文件字段。客户端应按 HTTP 状态与错误码分类，不能解析错误消息文本决定流程。

## ForgeAgent 决策

- MinerU 作为 Worker-only、部署固定的 HTTP 适配器。API、Vue、Prompt、Tool 参数和数据库记录都不能设置解析基址或凭据，避免 SSRF 和凭据泄露。
- API 只接收本地上传，不支持 URL source；MinerU 返回的 `result_url` 必须与配置基址同源且路径满足固定前缀，禁止重定向到其他主机。
- 文档原件先保存到 ForgeAgent 的受控对象键，再由知识 Worker 读取并上传 MinerU。数据库保存对象键和哈希，不保存用户文件路径或绝对路径。
- ZIP 只读取允许的相对文件，拒绝绝对路径、`..`、符号链接、重复目标、过多条目和总解压大小超限。第一版只把 Markdown 用于切片，结构化 JSON 作为未来增强，不提前进入检索协议。
- `.txt` 与 Markdown 由确定性本地解析器处理，避免为简单输入引入模型依赖。PDF 和 Office 只有显式启用 MinerU 时才解析；未配置时版本受控失败并可重试。
- 每次上传形成不可变版本。解析重试复用相同版本和内容哈希，不新建文档版本；上传不同字节才创建下一版本。

## 小型验证设计

使用本地 FastAPI 假服务实现官方四步协议：创建任务、原始字节上传、状态轮询、ZIP 下载。测试客户端必须验证 Bearer Header、稳定 ID、逐文件失败、同源 URL、Markdown 提取和 ZIP 安全；这验证 ForgeAgent 的协议适配，不等于真实 MinerU 模型质量。

真实 MinerU 验收至少需要代表性扫描 PDF、表格、公式和 Office 样本，记录解析耗时、峰值资源、Markdown/结构化内容差异与人工质量评分。本切片没有这些证据时只标记“适配器合同完成”。

## 来源

- MinerU 官方仓库 README（支持格式与能力），访问日期 2026-12-03：<https://github.com/opendatalab/MinerU>
- MinerU 输出文件参考，访问日期 2026-12-03：<https://github.com/opendatalab/MinerU/blob/master/docs/en/reference/output_files.md>
- MinerU V1 HTTP API，访问日期 2026-12-03：<https://github.com/opendatalab/MinerU/blob/master/docs/en/usage/http_api.md>
- MinerU Tasks 合同与错误，访问日期 2026-12-03：<https://github.com/opendatalab/MinerU/blob/master/docs/en/usage/tasks.md>
- MinerU API Server 4.2.3 命令实现，访问日期 2026-12-03：<https://github.com/opendatalab/MinerU/blob/master/mineru/kit/commands/api_server.py>

## 未决事项

- 当前仓库不安装 MinerU，也不固定其模型权重和 GPU/CPU 运行规格；真实服务镜像、资源基线和模型缓存策略待单独验收。
- M7.4 需要决定检索索引、Embedding、切片重叠和引用粒度；M7.3 只保证片段可追溯，不声称适合任何特定检索模型。
