# 制造数据范围 API

状态：M7.1 本地验收

所有端点要求登录，租户只从服务端 Cookie 会话解析。写操作仅允许 `admin`，并要求 `X-CSRF-Token`。外租户用户或产线统一表现为不可见。

## 端点

- `GET /manufacturing/access/me`：读取当前用户的工厂、产线代码与有效日期。
- `GET /manufacturing/access/catalog`：管理员读取本租户工厂、产线数据库 ID 和用户列表。
- `GET /manufacturing/access/users/{user_id}`：管理员读取本租户指定用户授权。
- `PUT /manufacturing/access/users/{user_id}`：管理员原子替换该用户全部制造授权。

替换请求使用目录返回的产线数据库 ID：

```json
{
  "grants": [
    {
      "line_id": "tenant-id:line:A",
      "valid_from": "2026-12-01",
      "valid_to": "2026-12-31"
    }
  ]
}
```

空数组表示撤销该用户全部制造数据授权。重复产线、结束日期早于开始日期、外租户产线或用户会被拒绝。API 不接受租户 ID、工厂代码、SQL、连接串、数据源凭据或任意权限表达式。

Worker 每次初始执行按 Run 保存的创建者加载当前授权。显式请求未授权产线或日期会让 Run 以 `ManufacturingAccessDenied` 失败；省略产线只查询当日有效授权子集。当前接口管理的是本地模拟目录，不建立 MES/ERP 连接。
