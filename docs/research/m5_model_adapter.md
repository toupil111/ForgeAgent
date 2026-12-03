# M5.4 Responses API 模型适配研究

访问日期：2026-12-02。本文核对的是官方接口文档和本仓库代码，**没有调用付费模型，也没有使用用户提供的密钥**。

## 问题与项目版本

M5.4 开始前，ForgeAgent 的 `Model.decide(prompt, observations, context)` 只由固定规则 `ManufacturingDemoModel` 实现，返回一个 `ToolCall` 或一个 `FinalAnswer`。本文对照 DeepSeek 和 OpenAI 的 Responses 契约，M5.4 实现范围先限于 DeepSeek，并保留 Tool Registry 的本地校验、既有 Run 状态与隐私边界。

项目使用 Python `>=3.11`；M5.4 将 `httpx>=0.27,<1.0` 加入 Worker 运行时依赖，没有引入 LLM SDK。本文不固定服务端模型快照；提供方模型能力需以实际账号的 `/models` 与在线契约测试复核。

## 官方文档结论

| 主题 | 证据与结论 | 对 ForgeAgent 的约束 |
| --- | --- | --- |
| 端点与模型 | DeepSeek [Create a response](https://api-docs.deepseek.com/api/create-response/) 给出 `POST https://api.deepseek.com/responses`，模型 ID 为 `deepseek-flash`、`deepseek-v4-pro`；[List models](https://api-docs.deepseek.com/api/list-models/) 示例列出 Flash 的文本与图像输入、Pro 的文本输入。OpenAI [Create a response](https://developers.openai.com/api/reference/resources/responses/methods/create) 使用 `/v1/responses`。 | 提供方、基础 URL、模型名必须由受控配置给出；本切片只接文本，不宣称已交付视觉能力。 |
| 请求与函数工具 | 两家 Responses API 的函数工具在 `tools` 中使用顶层 `type: "function"`、`name`、`description`、`parameters`。DeepSeek [Responses API Guide](https://api-docs.deepseek.com/guides/responses_api/) 说明 `tool_choice` 支持 `none`、`auto`、`required` 和指定函数；其他内置工具只有部分支持。 | 只暴露 Worker 显式注册的只读函数工具及其 Schema。不要把旧 Chat Completions 的嵌套 `function` 结构误用到 Responses API；不要默认启用服务端搜索或自定义执行工具。 |
| 输出与校验 | [DeepSeek 响应结构](https://api-docs.deepseek.com/api/create-response/) 和 [OpenAI 示例](https://developers.openai.com/api/reference/resources/responses/methods/create) 中，`output` 可包含 `message` 与 `function_call`；函数 `arguments` 是 JSON 字符串。DeepSeek 明确警告参数可能是非法 JSON 或含不存在字段。 | 只接受 `status=completed` 的完整响应；将函数参数解析为对象，并由本地 Registry 的 Pydantic Schema 再校验。拒绝未知工具、多个函数调用、函数调用与终答混杂、空终答或不支持的输出类型。 |
| 单调用端口与并行 | DeepSeek [兼容性表](https://api-docs.deepseek.com/guides/responses_api/) 明确 `parallel_tool_calls` 和 `max_tool_calls` 会被忽略，前者总为启用。 | 现有 `Model.decide` 只能返回一个动作。适配器必须在收到多个 `function_call` 时安全失败；不能依赖请求参数阻止并行调用。 |
| 会话与工具观察 | DeepSeek [Responses API Guide](https://api-docs.deepseek.com/guides/responses_api/) 明确该接口无状态，不支持 `previous_response_id`、`conversation` 或服务端 `store`；每次请求要提交相关历史。[输入项定义](https://api-docs.deepseek.com/api/create-response/) 使用带 `call_id` 的 `function_call` 与 `function_call_output` 配对。 | 当前 `ToolObservation` 只有名称和结果，没有 `call_id`。要么给端口增加可恢复的调用标识，要么用已保存的 Tool Step 重建有配对标识的完整输入；不得假设 DeepSeek 保存先前响应。尤其要核对 Worker 崩溃后的重放。 |
| 推理与预算 | DeepSeek [Create a response](https://api-docs.deepseek.com/api/create-response/) 支持 `reasoning.effort` 的 `none`、`low`、`high`、`max`；`max_output_tokens` 包含可见输出与推理 Token。 | 推理级别和输出上限应为部署配置；不能把 Context Builder 的 1600 字符预算当成 Token 上限。不能把供应商的推理内容写入 Step、事件、日志或 Trace。 |
| 状态、用量与错误 | DeepSeek [响应结构](https://api-docs.deepseek.com/api/create-response/) 列出 `completed`、`incomplete`、`failed` 及 `usage.input_tokens`、`output_tokens`、`total_tokens`、缓存/推理细项。[错误码](https://api-docs.deepseek.com/quick_start/error_codes/) 列出 400、401、402、422、429、500、503。 | 对非完整响应和网络超时给出无原始正文的失败类型；429/5xx 可作为以后有界重试候选，401/402/422 应报配置或请求问题。按提供方/模型记录真实用量时需标注来源，不能以字符数伪装 Token。 |
| 模型别名变化 | DeepSeek [2026-09-10 公告](https://api-docs.deepseek.com/news/news260910/) 写明 2026-09-14 起 `deepseek-v4-pro` 临时路由至 V4.1 Flash，直到 V4.1 Pro 上线；[更新页](https://api-docs.deepseek.com/updates/) 又提到继续提供 V4 Pro 且计费方式保持不变。 | 这两份官方文字对当前 Pro 身份的解读存在张力。不能仅凭请求模型名承诺独立的 Pro 推理或固定价格；上线前核对账号实际模型响应、公告和计费页。 |

以上外部资料均于 **2026-12-02** 通过 Context7 的官方文档索引读取；本机直接 HTTPS 抓取因证书链校验失败，未关闭 TLS 校验来绕过该错误。

## 建议的最小验证实验

先用 `httpx.MockTransport` 给适配器提供四类离线响应：正常终答、单函数调用、非法/未知/并行函数调用、`incomplete` 或 429。检查 HTTP 请求只有允许的模型、工具 Schema、受限输出上限和服务端认证头；错误、日志与 Trace 不包含密钥、Prompt、Tool 原始结果。再用一个已授权的本地环境变量进行**可选**在线烟雾测试，记录实际模型 ID、响应状态和 Token 用量；未运行时明确写“未验证”。

## 尚待验证

- DeepSeek Responses 在工具调用后的具体推理项回传顺序，特别是开启 `reasoning.effort` 后；仅靠文档不能证明现有 Step 重放必然兼容。
- 真实模型对 ForgeAgent 中文制造命令的选择与参数准确率，以及与现有固定规则评估的差异。
- 提供方对系统提示、Schema、输出上限的当前兼容细节和账户侧费率。旧 [Tool Calls strict Beta 文档](https://api-docs.deepseek.com/guides/tool_calls/) 主要描述 Chat Completions 的 `/beta` 路径，不能直接当作 Responses 接口的保证；服务端仍需自行校验。
