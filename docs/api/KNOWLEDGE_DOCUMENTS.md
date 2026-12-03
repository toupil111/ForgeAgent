# 知识文档导入 API

M7.3 提供租户隔离的原件上传、不可变版本、解析状态和片段查看；M7.4 增加有界词法检索和引用元数据；M10 增加设备资产、设备文档归属、显式发布和证据绑定教程。所有接口需要 Cookie 会话；写操作和教程状态命令还需要 `X-CSRF-Token`。普通文档仍允许 Operator、Approver 和 Admin 创建、上传与重试。设备资产、设备文档、设备版本、发布和教程编排只允许 Admin。

## 文档与版本

- `POST /knowledge/documents`：创建文档容器，JSON 为 `{"title":"A 产线安全规程"}`。
- `GET /knowledge/documents?limit=100`：读取当前租户文档及最新版本摘要。
- `GET /knowledge/documents/{document_id}`：读取文档和全部版本。
- `POST /knowledge/documents/{document_id}/versions?filename=sop.md`：请求体直接发送文件字节，`Content-Type` 与扩展名必须匹配。
- `POST /knowledge/documents/{document_id}/versions/{version_id}/retry`：只有 `failed` 版本可重新排队。
- `GET /knowledge/documents/{document_id}/versions/{version_id}/chunks`：读取保存的顺序片段和字符定位。
- `GET /knowledge/search?q=安全停机&limit=5`：检索当前租户每份文档最近完成版本，`q` 为 2–200 字符，`limit` 为 1–10。

## 设备资产与设备文档

- `GET /knowledge/equipment-assets`：Admin 读取租户全部资产；其他角色只读取当前有效制造授权覆盖的资产。
- `POST /knowledge/equipment-assets`：Admin 登记资产，字段为 `line_id`、`asset_code`、`name`、`manufacturer`、`model`、`equipment_type`。
- `POST /knowledge/documents` 创建设备文档时提交：

```json
{
  "title": "FM-1000 安全停机规程",
  "document_kind": "equipment",
  "equipment": {
    "asset_id": "设备资产 ID",
    "category": "safety",
    "language_code": "zh-CN",
    "business_version": "2026.1",
    "effective_from": "2026-12-03",
    "effective_to": null
  }
}
```

- `POST /knowledge/documents/{document_id}/publish`：Admin 显式批准已有完成版本的设备草稿；缺少完成版本、不是草稿或重复发布返回 409。批准后的设备文档不可再上传或重试版本；修订必须建立新草稿并重新批准，避免未批准内容替换检索证据。

设备文档响应包含资产编码、厂商、型号、设备类型、产线、文档类别、语言、业务版本、有效区间、发布状态和 `validity_status`。Admin 可看到 `draft`、`future`、`effective`、`expired`、`retired`；其他用户的列表、详情、片段和检索只返回已批准、当前有效且其产线授权覆盖的设备文档。Agent Tool 使用 Run 创建者执行相同过滤。普通文档不受设备发布状态影响。

## 设备教程

- `GET /knowledge/tutorials`：Admin 查看租户内全部教程；其他角色只看到 `published`、来源文档当前有效且制造授权覆盖的教程。
- `POST /knowledge/tutorials`：Admin 从一个已批准设备文档的固定完成版本发布教程。每个步骤提交 `title`、`chunk_ordinal`、`risk_level`、`required_ppe`、`requires_shutdown`、`requires_loto` 和 `confirmation_prompt`；正文由服务端从片段复制，客户端不能提交。
- `POST /knowledge/tutorials/{tutorial_id}/retire`：Admin 退役已发布教程，并使其活跃会话失效。
- `POST /knowledge/tutorials/command`：提交 `{"interaction_id":"lesson-1","command":"..."}`。允许的完整命令是 `设备教程 <资产编码> <固定问题>`、`下一步`、`重复`、`为什么`、`返回上一步`、`确认安全条件 <8位令牌>`。

命令响应包含会话状态、动作、是否阻断、当前步骤、可选一次性确认令牌和确定性回答。步骤含原文、`[Tn]` 对应的文档/版本/文件/片段与 SHA-256。高风险或严重步骤在 PPE、停机、LOTO 和确认文案不完整时不能发布；未确认时不能前进。令牌会在新的阻断响应中轮换，旧令牌返回 409。非法命令返回 422，无授权或无匹配教程返回 404。确认只是用户自我声明，不代表系统检测现场状态或授予操作资质。

允许扩展名为 `.txt`、`.md`、`.markdown`、`.pdf`、`.doc`、`.docx`、`.ppt`、`.pptx`，单文件最大 20 MiB。文件名不能包含路径。服务端计算大小和 SHA-256，并保存到随机对象键；API 不接受或返回本机绝对路径。

## 状态与错误

版本状态为 `queued → parsing → completed` 或 `failed`。`attempt_count` 每次领取增加，`parser` 只在成功时保存。`error_code` 是稳定分类，例如 `MinerUNotConfigured`、`MinerUUnavailable`、`MinerUParseFailed` 或 `KnowledgeTextEncodingInvalid`，不包含远端正文、完整 URL 或文档内容。

跨租户文档和版本统一返回 404。非法文件名或空文件返回 422，类型不支持返回 415，超过大小返回 413，非失败版本重试返回 409。

## 解析边界

UTF-8 文本与 Markdown 使用确定性本地解析器。PDF 和 Office 由独立知识 Worker 调用部署固定的 MinerU V1 Tasks 服务；API 请求不能设置该地址或凭据。Worker 校验上传和结果 URL 同源、逐文件终态、ZIP 路径与大小，再从 `markdown.md` 生成片段。

检索结果按稳定词法分数排序，包含 `citation_id`、文档和版本身份、片段序号、字符范围、`content_sha256`、原文及分数。无匹配返回空数组；失败、解析中和旧完成版本不参与检索，跨租户查询不泄漏存在性。

当前不提供 URL 抓取、文档下载、向量检索、语义召回或生成式知识归纳。固定 Agent 命令 `知识查询 <问题>` 会调用同一租户检索，并从保存的引用快照生成回答；这不能被解读为完整 RAG 已完成。
