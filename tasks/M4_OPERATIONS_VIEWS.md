# M4 全局运营视图

状态：Done

## 目标

在 M4.1 会话工作台上增加全局审批、可下载报告和 Agent/Tool 配置三个视图，让本地演示用户不必逐个打开会话寻找待办。配置仅展示当前已实现的运行能力；正式配置写入和身份授权属于后续治理阶段。

## 验收标准

1. 顶部导航能进入工作台、审批、报告、配置，并允许直接打开对应 URL hash。已有会话工作台操作仍可用。
2. 审批视图按服务端状态过滤和分页，能加载 Run 详情供核对，只有待审批且服务端确认的 Run 显示决定操作；批准或拒绝后刷新权威状态与列表。
3. 报告视图只显示服务端确认可下载的分析 Run，下载地址由服务端返回；空列表、加载失败和分页有明确反馈。
4. 配置视图展示当前 Agent 与 Tool 的只读元数据及参数 Schema，明确没有正式配置修改与授权能力。
5. 桌面和手机可阅读；键盘可访问导航、筛选、复核和下载；前端测试覆盖关键交互和错误路径。

## 文件与依赖

- `frontend/src/api/operations.ts`：`/api/operations/approvals`、`reports`、`catalog` 查询契约。
- `frontend/src/views/OperationsView.vue`：三个运营视图；审批决定复用 `runs.ts`，服务端仍负责状态机与授权。
- `frontend/src/App.vue`：新增轻量 hash 导航并装配视图，不引入新路由依赖。
- `frontend/src/views/OperationsView.test.ts`：API 与用户动作的交互测试。
- 后端依赖：`/operations/approvals`、`/reports`、`/catalog` 由同阶段后端任务提供，列表以 `items`、`next_cursor` 返回。

## 顺序、风险与验证计划

先固定 API 字段和状态筛选语义，再实现页面、测试与响应式样式。审批列表是查询入口，不能凭列表项独自发决定；复核时重新读取 Run，服务端提交审批时再次校验。没有身份系统，页面须标注“本地演示”，不能暗示正式主管签发。

运行 `npm run lint --prefix frontend`、`npm run type-check --prefix frontend`、`npm run test --prefix frontend`、`npm run build --prefix frontend`；整体 `make lint`、`make typecheck`、`make test`、`make eval` 和浏览器验收由主任务整合后执行。开发报告只记录实际完成的检查。

## 开发报告

### 实现与取舍

- 新增全局审批、报告、配置三个视图，顶部 hash 导航可直接打开对应入口，不新增路由依赖。
- 审批列表在服务端按状态筛选和分页；复核时读取最新 Run 详情，只有 `waiting_approval` 且审批为 `pending` 才展示决定按钮。提交后再次读取服务端状态并刷新列表。列表只作发现和复核入口，不复制审批状态机。
- 报告列表使用后端给出的已完成分析 Run；下载地址须精确匹配本应用 `/api/runs/{id}/report.xlsx`，否则页面显示地址无效。列表显示 `updated_at` 为“最后更新”，不将其误称为完成时刻。
- 配置页只读展示 Agent、Tool 与真实声明的参数 Schema。页面和页脚明确本地模拟数据、尚无正式身份与租户权限。工作台文案已跟 M4.2 受限追问规则对齐。

### 实际验证

| 命令或场景 | 结果 |
| --- | --- |
| `npm run lint --prefix frontend` | ESLint 通过 |
| `npm run type-check --prefix frontend` | vue-tsc 通过 |
| `npm run test --prefix frontend` | 29/29 通过，含直接导航、审批复核、筛选分页、报告下载地址、分页重试和只读目录 |
| `npm run build --prefix frontend` | Vite 生产构建通过 |
| `git diff --check` | 通过 |
| 浏览器桌面和 390px 手机布局 | 本地 Vite 页面可打开新导航和报告视图；手机 `scrollWidth=390` 与视口相等，无横向溢出。此时容器仍为旧镜像，`/api/operations/catalog` 返回 404，因此未把页面的数据加载或端到端审批声明为通过 |
| 新版 Compose 浏览器复核 | 容器重建后，报告页展示实际已批准 Run 与历史未审批报告；审批页筛选出新建待办 `9c6acaf1-6705-4041-b6bd-715863b7a903`，复核草稿与两步后在页面批准，待办消失，报告页随即出现该 Run 的下载入口；配置页读取真实三个 Tool 的只读清单 |
| 390px 容器页面 | 配置和报告视图的 `innerWidth=390`、`document.scrollWidth=380`，无横向溢出；浏览器日志未见应用源码报错，检测到的警告来自无关浏览器扩展 |

### 追踪与剩余验证

- 修改文件：`frontend/src/App.vue`、`frontend/src/App.test.ts`、`frontend/src/api/operations.ts`、`frontend/src/views/OperationsView.vue`、`frontend/src/views/OperationsView.test.ts`、本任务记录。
- Commit、PR：由主任务整合后记录。
- 整体 `make` 质量命令与报告文件内容核对见 [M4 收尾报告](M4_COMPLETION.md)。正式身份和租户权限、配置写入仍在 M5 范围。
