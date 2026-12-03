# ForgeAgent 评估样本

运行 `make eval` 会先执行 `datasets/m3_demo_routing.json` 中的 4 个固定样本。它调用当前模拟模型和已注册的只读 Tool，检查工具路由、参数、是否找到数据、审批门槛及回答中的关键事实。随后执行 M4.2 的 5 个上下文样本；任何偏离都会让命令返回非零状态。

这是确定性演示链路回归评估，不是对真实 LLM 的准确率、鲁棒性、引用、成本或延迟的评估。真实模型接入后要另建人工审核过的样本集和基线，记录模型与 Prompt 版本，并让真实运行结果与基线比较。

M4.2 另有 `datasets/m4_context_demo.json`，由 `run_m4_context.py` 核对同会话来源、失败轮次排除及精确“那昨天呢？”追问。`make eval` 连续运行 M3 和 M4.2 两组样本；上下文样本仍是确定性规则评估，不能视为真实模型多轮质量证明。

更新黄金样本前先在 docs/PRD.md 确认业务口径，再检查对应业务服务、Tool 和审批条件；不能为了让失败变绿而直接改期望值。

## M5.4 真实模型评估入口

`datasets/m5_real_model_provisional.json` 是待人工审阅的模拟制造样本。它给出自然语言问题、同会话历史、期望 Tool/参数、业务结果和关键事实；目前不能称为已建立的真实模型质量基线。

从项目根目录运行以下命令，只校验样本结构、来源、工具名称与参数，不调用外部模型：

```bash
.venv/bin/python evals/run_m5_model.py --validate
```

设置本地 `DEEPSEEK_API_KEY` 后，显式运行 `make eval-model` 才会调用 DeepSeek。模型名读取 `MODEL_NAME`，默认值与 Worker 的 `ModelSettings` 一致。该命令逐例验证首次工具选择、参数、只读业务结果和最终回答中的客观数字；不会执行意外路由的 Tool。命令行只输出样本 ID 和检查结果。详细报告写入 Git 忽略的 `evals/reports/`，文件权限为当前用户可读写，其中包含模拟数据的模型回答，供人工检查表达、来源和遗漏。报告记录模型名、Prompt 版本、数据集 SHA-256、耗时和待人工审核状态，不包含 API Key。

`make eval-model` 是单独的在线命令，不由 `make eval`、`make test` 或 CI 自动触发。自动检查通过仍不代表实际生产数据、授权、鲁棒性或成本达标；审阅者需依据每例 `review_focus` 记录人工结论后才能建立正式基线。
