# M5.2 练习：一条 Run 的身份从哪里来

状态：开发阶段练习。对应 [M5.2 任务](../../tasks/M5_IDENTITY_TENANCY.md)，实现提交 `bb9fbe9`。本练习依据该提交的源码和测试；旧版 M5.1 的匿名 Curl 示例不适用于现行 API。

## 学完要能解释

1. 为什么登录 Cookie、CSRF Token、角色与租户范围分别解决不同问题。
2. 为什么外租户 Run 返回 404，而本租户角色不足返回 403。
3. 为什么迁移前无归属的 Run 留在数据库，却不会出现在新账号的工作台。
4. 浏览器退出、收到 401 或切换账号时，怎样避免展示上一账号的会话内容。

前置知识：完成 [M4 会话练习](m4_session_workspace_lab.md)，知道 Session 与 Run 的关系；本地已安装依赖、Docker Desktop 可运行。先读 [身份协议](../api/AUTH.md)、[认证路由](../../backend/apps/api/forgeagent_api/auth.py)、[租户边界集成测试](../../backend/tests/integration/test_tenant_api_boundary.py)和 [前端身份状态](../../frontend/src/api/auth.ts)。

## 先预测四种响应

在笔记里先写下预期状态码，再实验核对：未登录读取会话；已登录但缺少 CSRF Token 创建会话；`viewer` 取消**本租户** Run；`viewer` 取消**外租户** Run。再说明最后两种情况为什么不能仅靠前端隐藏按钮区分。

## 实验一：观察匿名入口与登录状态

从仓库根目录运行；已经安装依赖和创建管理员的本地环境，可以跳过对应步骤。初始化命令会交互式读取密码，不要将密码写入 `.env`、命令参数或这份练习笔记。

```bash
test -f .env || cp .env.example .env
make compose-up
make migrate
./.venv/bin/python -m platform_services.identity.bootstrap
docker compose --profile app up -d --build --wait
curl -sS -o /dev/null -w '%{http_code}\n' http://127.0.0.1:18080/api/ready
curl -sS -o /dev/null -w '%{http_code}\n' http://127.0.0.1:18080/api/sessions
```

预期最后两行依次为 **200** 和 **401**：健康检查说明依赖就绪，业务接口要求服务端验证会话。管理员已存在时不要重复执行初始化命令；如果你用本机开发进程而非容器页面，分别启动 `make api`、`make worker`、`make web`，地址改为 `http://127.0.0.1:5173`。

打开 `http://127.0.0.1:18080`，使用刚才在交互式终端创建的本地管理员登录。浏览器开发者工具的 Network 面板中，观察登录响应的 `Set-Cookie` 含 `HttpOnly`、`SameSite=Strict`；随后创建一个会话，观察 `POST /api/sessions` 带 `X-CSRF-Token`。Cookie 承载身份，CSRF Token 保护带 Cookie 的写请求；两者都不决定能看哪个租户，租户来自服务端查询的登录主体。不要复制 Cookie 或 Token 到截图、终端历史和仓库。

在工作台提交 `生产日报 2026-12-01 A`，查看会话和 Run；再点击“退出”。预期页面回到登录入口，之前选中的会话和 Run 内容消失。若在另一个标签用不同账号登录，返回旧标签并让窗口获得焦点后，页面会重验 `/api/auth/me` 并重建相应工作台。前端行为可对照 [App 测试](../../frontend/src/App.test.ts)。

## 实验二：用真实 PostgreSQL 核对租户边界

不必手工创建第二个账号或把测试密码写入命令。集成测试会临时建立两个租户及不同角色，完成后清理测试行：

```bash
(cd backend && FORGEAGENT_INTEGRATION=1 ../.venv/bin/pytest tests/integration/test_tenant_api_boundary.py -q)
```

预期测试通过。阅读 [测试中的状态码断言](../../backend/tests/integration/test_tenant_api_boundary.py)：A 登录后创建的 Session、会话 Run 和独立 Run 都写入 A 的 `tenant_id` 与 `created_by`；B 的列表看不到它们，猜测 A 的 ID 也得到 404。测试还伪造 `X-Tenant-ID`，结果仍为 404，说明客户端 Header 不能改写服务端租户范围。`viewer` 对本租户取消/审批得到 403，对外租户同类 ID 得到 404。审批者的用户 ID 与报告请求者的用户 ID 分别进入审计记录。

请沿代码追踪一次读取：在 [Run 路由](../../backend/apps/api/forgeagent_api/runs.py)找 `current_principal`，再看它如何把 `principal.tenant_id` 传给 [Run 存储](../../backend/packages/harness_core/infrastructure/postgres_runs.py)。对会话列表重复这个追踪，比较 [会话仓库](../../backend/packages/platform_services/conversations/repository.py)中租户过滤与游标分页的顺序。权限必须由这些服务端边界执行，不能只靠 Prompt 或前端按钮。

## 实验三：核对历史 NULL 与浏览器清理

迁移 `0006_identity_tenants` 给原有 Session 和 Run 增加可空归属字段，不自动把匿名演示记录分给新租户。上面的集成测试还创建一条无归属 Run，分别用 A、B 的 Cookie 访问，预期均为 404；可到 [迁移文件](../../backend/migrations/versions/0006_identity_tenants.py)核对成对归属 CHECK 与复合外键。内部存储端口仍保留显式无归属创建路径以兼容历史测试，所以“新记录必有归属”目前由三个公开创建 API 的传参与集成断言保证，不是数据库对所有内部调用的绝对禁止。

运行前端身份相关测试，观察 401、退出和跨账号切换时旧内容的清理：

```bash
(cd frontend && npm run test -- src/App.test.ts src/api/auth.test.ts)
```

`App.vue` 在窗口重新聚焦或页面可见时重验身份；`auth.ts` 在认证请求返回 401 时清除主体和本地会话选择。旧账号工作台随主体变化卸载，避免与新账号数据混在一起。测试验证的是前端呈现；真正的租户拒绝仍由后端负责。

## 自检答案

1. **四个状态码是什么？** 依次是 401、403、403、404。最后一项先按当前租户查对象，外租户对象不可见，再谈角色。
2. **有 Cookie 就能写吗？** 不能。服务端还要确认角色、目标对象租户，并校验会话绑定的 CSRF Token。`X-Tenant-ID` 不能取代任何一项。
3. **为什么旧 Run 不被认领？** 迁移无法证明匿名记录属于哪个新租户。保留 NULL 供历史兼容，公开 API 以非 NULL 的当前租户 ID 查询，自然排除它。
4. **这是否完成了生产数据隔离？** 没有。M5.2 隔离平台的会话、Run 与相关记录；生产、质量和设备仍是共用的固定模拟样本。真实 MES 数据范围、企业 SSO、登录限流和审计留存需要后续设计。

把你预测与实际看到的 401/403/404、一个租户 SQL 条件，以及前端清理触发点写入个人笔记。记录时不要保存真实 Cookie、CSRF Token 或密码。
