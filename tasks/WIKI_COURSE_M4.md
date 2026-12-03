# GitHub 工程课程的 M4 续篇

状态：Done

## 目标与范围

在已发布的 M0–M4.1 五课上，基于完整 M4 实现提交 `6c5a8cc` 增加两课：Context Builder 的历史选择与受限追问，以及全局审批、报告和只读配置工作台。让读者在 GitHub 仓库直接阅读，并能亲自比较 M4.1 与完整 M4 的运行结果。

## 验收标准

1. 首页、课程地图、目录和第 04 课可进入第 05–06 课；两课均可回到地图或前后课程。课程入口使用 GitHub 仓库链接，分别标出 M4.1 与完整 M4 实验分支。
2. 每课有问题、目标、最小准备、源码/测试固定提交证据、可复制的实验、预期现象和自检答案。真实模型、正式身份、持久 Report 与配置写入不得写成已实现。
3. 第 05 课验证跨轮来源、预算和隔离；第 06 课验证审批前后下载门槛、报告资格与只读目录。示例命令及输出由 `code-example-verifier` 核对；`tutorial-reviewer` 检查教学清晰度与事实。
4. 发布后在已登录的 GitHub 页面打开远端首页和新课程，点击导航与固定提交源码链接；在开发报告中记录实际验证与未执行项。

## 文件、依赖、风险

- 教案：`academy/wiki/05-Context-Builder.md`、`06-Operations-Workspace.md`。导航：`README.md`、`Home.md`、`Course-Map.md`、`_Sidebar.md`，以及第 04 课结尾。仓库根 README 和学习路径指向完整课程入口。
- 固定源码基线：`6c5a8cc`。旧第 00–04 课的实验基线仍为 `codex/course-wiki-v1`；切换时需重新安装后端包、重建容器，避免旧 Worker 消费新版 Run。
- 课程继续以主仓库 Markdown 页面交付，独立 GitHub Wiki 不是课程的必要依赖。

## 开发报告

- 课程内容提交：`a689556`，已推送到 `origin/codex/m4-workspace-completion`。GitHub 阅读入口：[课程首页](https://github.com/toupil111/ForgeAgent/blob/codex/m4-workspace-completion/academy/wiki/Home.md)。新增第 05 课讲受限历史选择、来源和确定性追问，第 06 课讲审批分页、报告门槛与只读目录；同步更新课程地图、导航、README、学习路径和阶段说明。
- 事实与示例审核：对照实现提交 `6c5a8cc` 的 Context Builder、Worker、运营查询、API、前端视图、模拟数据、单元和集成测试修订课程。12 月 1 日及前一天的 A 产线预期数值与模拟数据一致；审批前 409、跨筛选游标 422、批准后 200 的依据见 M4 实现报告和测试。两课的新建会话与批准操作留给读者复现，本轮没有重新执行这两段完整浏览器实验。
- 本轮验证：`make lint`、`make typecheck`、`make test`、`make eval` 均通过；后端 116 项与前端 29 项测试通过，默认测试命令按配置跳过 23 项 PostgreSQL 集成测试；确定性评估为 M3 `4/4`、M4.2 `5/5`。11 个课程 Markdown 页面共检查 61 个相对链接、69 个固定提交源码链接、31 段 Bash 代码块，均无错误；`git diff --check` 通过。M4 实现时的 23 项真实 PostgreSQL 集成结果见 `tasks/M4_COMPLETION.md`，本轮文档修改未重新执行集成测试。
- GitHub 页面核对：在已登录浏览器打开七课首页，从首页进入第 05 课，经课程地图进入第 06 课，并点击第 05 课的 `ContextBuilder` 固定提交源码链接，均显示对应远端页面。最终提交推送后，又从第 05 课点击“下一课：运营工作台”，确认第 06 课远端正文正常打开。
- 限制：课程以仓库 `academy/wiki/` 页面提供，读者需使用对应分支入口。课程实验仍是本地模拟系统，未接入真实 LLM 或正式身份、租户授权。
