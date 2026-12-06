# 本地 API 使用 SameSite Cookie 鉴权

服务默认绑定 `127.0.0.1`，但“只监听回环”不等于安全边界。任何网页都可以向本机发简单 POST（例如 `Content-Type: text/plain`，不触发 CORS 预检），即使读不到响应，也能触发 `/api/task/stop`、`/api/logout`、`/api/login/browser` 等控制操作；DNS rebinding 还能进一步读到响应。当前 `server.py` 不校验 token、`Host`、`Origin` 或 `Content-Type`，接口也没有鉴权。考虑到本进程持有 bilibili Cookie 且能真实下单，这属于必须修的安全问题。

## 决策

1. 启动时生成 `secrets.token_urlsafe(32)`，写入 `data/api-token`；文件存在时复用，删除后重启会重新生成。
2. 首次打开页面（GET `/` 或任意静态 HTML）时通过 `Set-Cookie` 下发 `ap_session`：
   - `Path=/`
   - `HttpOnly`
   - `SameSite=Strict`
   - 本地 HTTP 不设置 `Secure`；未来上 HTTPS 再加
3. 除 `GET /api/health` 外，所有 `/api/*` 请求必须携带匹配的 `ap_session` Cookie；缺失或不匹配返回 403 JSON。
4. `GET /api/health` 可匿名，但只返回 `ok`、`version`、`server_time`，不返回 `user`、`logged_in` 等账号信息；账号信息改用带 Cookie 的 `/api/session`。
5. 校验 `Host`：只允许 `127.0.0.1:<port>`、`localhost:<port>`、`[::1]:<port>` 以及显式配置的 host。校验 `Origin`：存在时必须属于允许的本地 origin；不存在（curl/脚本）允许，但仍需 Cookie。
6. POST 必须使用 `application/json`；否则返回 415。
7. 不提供 `--no-auth`。脚本从 `data/api-token` 读取 token，带 `Cookie: ap_session=...` 调用。
8. 静态资源不需要鉴权；`web/` 路径用 `os.path.commonpath` 限制，避免同前缀目录绕过。

## 考虑过的方案

- **只校验 Host/Origin**：能挡浏览器跨站请求，但对本机其他进程和部分 DNS rebinding 场景防护弱；也挡不住用户自己误开的代理/转发。
- **Token 放请求头 `X-API-Token`**：直观，但要改所有 fetch 调用，且 token 会出现在页面源码里；Cookie 方案对浏览器无感。
- **随机端口 + 启动密钥**：更强，但改变固定 8765 端口的使用习惯和文档；本轮不做。
- **保留 `--no-auth` 兼容开关**：脚本最方便，但用户可能开着忘记关，等于把安全边界又拆掉；本轮不做。
- **健康检查也鉴权**：最严格，但探活脚本必须先读 token；保留匿名 health 更实用，只要不返回账号信息。

## 后果

- 现有无 Cookie 的 curl/脚本会收到 403；README 必须给出读取 `data/api-token` 的方式。
- 匿名 `/api/health` 的响应变窄；依赖 `user`/`logged_in` 的外部脚本需要改用带 Cookie 的 `/api/session`。
- token 文件是新的本地秘密；不能提交 Git（`data/` 已忽略），日志只打印路径或短前缀，不打印完整 token。Windows 上依赖用户目录 ACL，不额外加密。
- 这修订了 ADR 0004 的“端点形状与前端零改动”约束：控制类 API 增加鉴权，允许改 `web/app.js` 以自动携带 Cookie。
- 静态路径判断从 `startswith` 改为 `commonpath`，不改变正常静态资源访问。

状态: 已接受(2026-12-06)
