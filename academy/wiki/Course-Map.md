# 课程地图与本机准备

[回到首页](Home.md) · [开始第 00 课](00-Engineering-Habits.md)

## 学习路线

```mermaid
flowchart LR
    A[00 需求与证据] --> B[01 Agent Run]
    B --> C[02 业务服务与 Tool]
    C --> D[03 审批与恢复]
    D --> E[04 会话与上下文边界]
    E --> F[05 Context Builder]
    F --> G[06 运营工作台]
```

| 完成 | 课程 | 你要亲自证明的结论 |
| --- | --- | --- |
| □ | [00 工程证据闭环](00-Engineering-Habits.md) | 一项功能能追溯到需求、源码、验证和提交 |
| □ | [01 Agent Run 生命周期](01-Run-Lifecycle.md) | Run 状态与事件由服务端保存，Redis 只传递 ID |
| □ | [02 业务服务与 Tool](02-Business-Service-and-Tool.md) | KPI 由确定性服务计算，Tool 负责调用边界 |
| □ | [03 审批与恢复](03-Approval-and-Recovery.md) | 数据库审批记录与 LangGraph Checkpoint 用途不同 |
| □ | [04 会话不等于记忆](04-Session-not-Memory.md) | 持久多轮历史不会自动成为模型输入 |
| □ | [05 Context Builder](05-Context-Builder.md) | 同会话已完成历史经显式选择后才交给模型接口 |
| □ | [06 运营工作台](06-Operations-Workspace.md) | 列表、审批决定和报告下载各自遵守服务端门槛 |

## 先运行第 00–04 课的 M4.1 基线

第 00–04 课的现象固定在 `codex/course-wiki-v1` 分支。需要 Python 3.11+、Node.js 20.19+、npm 与 Docker Desktop；详细依赖见[项目 README](https://github.com/toupil111/ForgeAgent/blob/codex/course-wiki-v1/README.md)。首次从 GitHub 获取课程代码：

```bash
git clone --branch codex/course-wiki-v1 https://github.com/toupil111/ForgeAgent.git
cd ForgeAgent
```

如果已有仓库，请先保存自己的未提交修改，再从仓库根目录切到课程分支：

```bash
git fetch origin
git switch --track origin/codex/course-wiki-v1
```

若本机已经建立该分支，第二条改为 `git switch codex/course-wiki-v1`。初始化本地配置与依赖后，启动当前 M4.1 容器：

```bash
test -f .env || cp .env.example .env
make install
make compose-up
make migrate
make compose-app
curl -fsS http://127.0.0.1:18080/api/ready
```

预期最后一条命令返回包含 `"status":"ready"` 的 JSON。打开 `http://127.0.0.1:18080`。`make install` 只需首次或依赖变化时执行；已配置环境可以从 `make compose-up` 开始。本地 API、Worker 与容器 Worker 共用同一 Redis 时，练习前确认使用的是当前版本，避免旧进程抢走任务。

## 再切换到第 05–06 课的完整 M4 版本

完成第 04 课并记录“那昨天呢？”在 M4.1 的观察结果后，保存自己的未提交修改，从同一个仓库根目录切到完整 M4 分支：

```bash
git fetch origin
git switch --track origin/codex/m4-workspace-completion
```

若本机已经建立该分支，第二条改为 `git switch codex/m4-workspace-completion`。此分支增加 Python 打包路径，刷新本地安装并重建容器，确保 API、Worker、Web 使用同一版代码：

```bash
make install
make migrate
make compose-app
curl -fsS http://127.0.0.1:18080/api/ready
```

打开 `http://127.0.0.1:18080`，顶部会出现“工作台、审批、报告、配置”。完整 M4 的 `make eval` 执行 M3 的 4 条加 M4.2 的 5 条确定性样本；它不检验真实 LLM 质量。只运行一套 Worker，避免旧版 Worker 消费新版 Run。

第 05–06 课会再让你切到固定实现提交 `6c5a8cc`，以免后续分支更新改变实验结果。该提交早于新课文档；切换后仍在 GitHub 的课程分支阅读课文即可。

## 每课留一份实验记录

可以复制这张小表到自己的笔记：

| 我预测 | 我执行的命令或页面操作 | 实际状态、Run ID、事件 | 对应源码/测试 | 我修正的理解 |
| --- | --- | --- | --- | --- |
|  |  |  |  |  |

源码链接指向固定提交，便于核对“这节课依据哪一版实现”。第 00–04 课运行 **M4.1 容器**，第 05–06 课运行**完整 M4 容器**。遇到输出差异时先看所用分支、迁移版本、运行中的容器和当前 Run 状态。

完成七课后，拿着实验记录读[完整 M4 架构文档](https://github.com/toupil111/ForgeAgent/blob/6c5a8cc/docs/ARCHITECTURE.md)与[数据库设计](https://github.com/toupil111/ForgeAgent/blob/6c5a8cc/docs/DATABASE.md)，尝试自己解释一个请求从输入到报告的路径，并指出哪些能力仍需 M5 的身份、租户和治理支撑。
