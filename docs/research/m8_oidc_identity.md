# M8.1 OIDC 企业身份研究

访问日期：2026-12-03

## 问题

ForgeAgent 如何在保留本地租户和授权边界的前提下，接入通用企业 OIDC，并安全管理账号停用、角色变化和本地会话？

## 版本与来源

- 候选客户端：Authlib 1.9.11（PyPI 当前版本查询）。
- [OpenID Connect Core 1.0](https://openid.net/specs/openid-connect-core-1_0.html)：Authorization Code、ID Token、issuer/audience/nonce 验证。
- [RFC 7636 PKCE](https://www.rfc-editor.org/rfc/rfc7636)：使用随机 verifier 与 S256 challenge 绑定授权请求和 token 交换。
- [RFC 8414 Authorization Server Metadata](https://www.rfc-editor.org/rfc/rfc8414)：部署固定 issuer 的发现元数据。
- [Authlib OIDC client documentation](https://docs.authlib.org/en/stable/client/oauth2.html)：发现、授权跳转、token 获取和 OIDC 客户端能力。

## 对 ForgeAgent 的结论

1. 使用 Authorization Code + PKCE；state 防登录 CSRF，nonce 绑定 ID Token。服务端保存 state 摘要，并用短期 HttpOnly、SameSite=Lax Cookie 将其绑定到发起浏览器；回调同时匹配浏览器绑定并消费一次性 state 后才交换 code。
2. ID Token 必须由库按发现文档/JWKS 验证签名、issuer、audience、时间和 nonce；不能只 Base64 解码 claims。
3. `(issuer, sub)` 是外部身份稳定键，email 只作展示和碰撞检查，不能作为自动账号接管键。
4. IdP group 只映射到部署允许的粗粒度角色；制造范围和租户资源权限继续由本地数据库执行。
5. OIDC 没有通用的账号停用推送。第一版用短期企业会话、每请求本地 active 检查和管理员全会话撤销；SCIM/目录同步需独立实现和验收。
6. Token、授权码、PKCE verifier、client secret 和完整远端错误正文不能进入日志、Trace、Run 或审计详情。

## 未决边界

- 尚未选择真实企业 IdP，因此本切片只能用协议替身验证，不能宣称 Entra ID、Okta 或 Keycloak 已完成联调。
- 单点登出、SCIM、密钥轮换和多 IdP/多租户映射需要后续部署设计。
