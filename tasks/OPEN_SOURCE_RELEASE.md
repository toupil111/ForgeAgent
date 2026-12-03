# ForgeAgent 开源发布报告

## 任务

- 目标：以不包含私有研究资料和密钥的单提交快照发布 ForgeAgent M0–M10。
- 公开仓库：`https://github.com/toupil111/ForgeAgent`
- 私有开发仓库：`https://github.com/toupil111/ForgeAgent-private`
- 许可证：Apache License 2.0。

## 发布边界

- 公开产品源码、测试、迁移、基础设施示例、正式项目文档和任务记录。
- 不公开 `.agents/`、本地写作方法研究和写作语料。
- 不公开 `.env`、API Key、生产数据、私有证书或本地运行数据。
- 公开仓库只保留干净的 `main` 快照；完整开发历史和实验分支继续保存在私有仓库。

## 修改

- 增加 Apache-2.0 `LICENSE`、`CONTRIBUTING.md` 和 `SECURITY.md`。
- README 增加许可证、贡献和安全报告入口。
- `.gitignore` 固定排除本地 Skill 与写作研究资料。
- 修复公开 CI 使用 Mypy 1.20 时发现的 13 个严格类型错误，不改变业务行为或放宽全局类型规则。

## 验证

- `make lint`：通过。
- `make typecheck`：通过，Python 135 个源码文件和 Vue TypeScript 检查无错误。
- `make test`：后端 269 项通过、57 项需外部 PostgreSQL 的集成测试按默认配置跳过；前端 64 项通过。
- `make eval`：M3 4/4、M4.2 5/5、M7.4 3/3、M10 6/6，共 18/18 个确定性样本通过；不代表在线模型质量验收。
- `npm run build`：通过，Vite 生产构建成功。
- 公开快照和原开发历史已检查常见 API Key、环境文件及私钥文件；未发现应公开的有效凭据。

## 风险和后续

- 默认测试没有连接外部 PostgreSQL，因此数据库集成用例在公开 CI 中仍会跳过；项目历史阶段已在本地 PostgreSQL 上执行过对应集成验收。
- 真实 DeepSeek、MinerU、OIDC、MES/ERP 和公网生产部署仍需由部署者使用自己的凭据与环境独立验收。
- ForgeAgent 不提供真实设备控制能力；设备教程回答不能替代现场 SOP、锁定挂牌或授权人员判断。
