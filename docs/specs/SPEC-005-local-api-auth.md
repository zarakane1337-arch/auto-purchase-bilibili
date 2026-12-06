---
id: SPEC-005
title: 本地 API Cookie 鉴权与跨站防护
status: done
priority: P0
depends-on: []
source:
  - docs/requirements.md#FR-5
  - docs/requirements.md#NFR-3
  - docs/requirements.md#NFR-4
  - docs/requirements.md#NFR-8
  - docs/adr/0006-local-api-auth.md
owner: unassigned
---

# SPEC-005: 本地 API Cookie 鉴权与跨站防护

## 背景

服务只绑 `127.0.0.1`，但任何网页都能向本机发简单 POST（`text/plain` 不触发预检），即使读不到响应也能停止任务、退出登录、拉起浏览器；DNS rebinding 还能读响应。当前 `server.py` 不校验 token、Host、Origin 或 Content-Type。本票实现 ADR 0006：SameSite Cookie 鉴权、Host/Origin 校验、token 文件、匿名 health 收敛。

## 范围

- 包含：
  - 启动生成/复用 `data/api-token`；首次静态 HTML 响应下发 `ap_session` Cookie。
  - 除 `GET /api/health` 外，所有 `/api/*` 要求匹配 Cookie。
  - Host/Origin 允许列表；POST 强制 `application/json`。
  - 匿名 health 只返回 `ok`、`version`、`server_time`。
  - 静态路径 `commonpath` 校验。
  - 403/415 JSON 错误；鉴权失败日志（不含 token）。
  - 文档说明脚本如何读取 token。
- 不包含：
  - HTTPS、远程访问、`--no-auth` 开关。
  - Cookie 加密、DPAPI、token 轮换 UI。
  - 修改 `/api/session`、`/api/buyers` 的业务字段。
  - 前端登录态 UI 重构。

## 验收标准

- [x] AC-1：无 Cookie 调 `POST /api/task/stop` 返回 403，任务状态不变。
- [x] AC-2：正确 Cookie + 正确 Host/Origin 调控制类 API 正常返回。
- [x] AC-3：错误 Host 或跨站 Origin 返回 403。
- [x] AC-4：`Content-Type: text/plain` 的 POST 返回 415，handler 不执行。
- [x] AC-5：无 Cookie 的 `GET /api/health` 返回 200，响应不含 `user`/`logged_in`；只含 `ok`、`version`、`server_time`。
- [x] AC-6：首次打开 `/` 的响应带 `Set-Cookie: ap_session=...; Path=/; HttpOnly; SameSite=Strict`；后续 API 请求自动携带。
- [x] AC-7：`data/api-token` 存在且为当前用户可读写；启动日志只打印路径或短前缀，不打印完整 token。
- [x] AC-8：`../web2/...` 或编码变体不能读取 `web/` 之外的文件；正常静态资源仍可访问。
- [x] AC-9：`GET /api/events`（SSE）在带 Cookie 时可正常建立；无 Cookie 返回 403。
- [x] AC-10：现有路由表、业务 handler 与响应结构（除 health）保持兼容。

## 技术说明

- 使用 `secrets.token_urlsafe(32)`；token 文件原子写；启动时读取/生成；不要放进 `state.json`。
- Cookie 解析可用 `http.cookies.SimpleCookie`；常量时间比较用 `hmac.compare_digest`。
- Host 允许列表由启动参数 `--host/--port` 生成：`127.0.0.1:<port>`、`localhost:<port>`、`[::1]:<port>`；显式 host 另加。`0.0.0.0` 不作为可访问 Host。
- Origin 允许：`http://127.0.0.1:<port>`、`http://localhost:<port>`；缺失 Origin 允许（脚本/curl），但 Cookie 必需。
- 在 `Handler._dispatch` 路由匹配前做鉴权与 Content-Type 检查；health 与静态文件例外。静态文件仍需设置 Cookie。
- `static` 使用 `os.path.commonpath([WEB_DIR, path]) == WEB_DIR`（注意大小写/驱动器）。
- 鉴权失败返回 `{"ok": false, "error": "..."}`；不要泄露 token 前缀以外的信息。
- 启动日志：`api token: data/api-token`（或短前缀），不打印完整值。
- README 增加：`curl -H "Cookie: ap_session=$(cat data/api-token)" ...` 示例（Windows 下给 PowerShell 版本）。

## 依赖与风险

- 依赖：无。
- 风险：现有无 Cookie 脚本会 403；文档必须同步。
- 风险：匿名 health 响应收窄；依赖旧字段的脚本需改用 `/api/session`。
- 风险：Windows ACL 只能尽力；token 文件仍在用户目录。
- 风险：SSE/EventSource 同源会自动带 Cookie；若用户用反向代理，需重新评估 Origin/Host。

## 验证方式

- 新增 `tests/service/test_api_auth.py`：用真实 `ThreadingHTTPServer` + 临时端口/临时 data 目录，覆盖 AC-1～AC-10。
- 静态路径测试可用临时目录或 `WEB_DIR` 下的临时文件；测试后清理。
- 全量 unittest；手工用 curl/PowerShell 验证 token 文件用法。

## 实现记录

- `server.py`：
  - 新增 `load_or_create_token()`：`data/api-token` 不存在/为空时用 `secrets.token_urlsafe(32)` 生成并原子替换；POSIX 尽力设 600。
  - 新增 `configure_security()`：按监听端口生成 `127.0.0.1/localhost/[::1]` 的 Host 与 Origin 允许列表；显式非通配 host 追加到 Host 列表；`0.0.0.0/::/*` 不作为可访问 Host。
  - `Handler._dispatch` 在路由前统一校验：Host → Origin（缺失允许）→ API Cookie（health 例外）→ POST JSON Content-Type。
  - 403/415 返回 `{"ok": false, "error": ...}`；拒绝时关闭连接，日志只记录方法/路径/原因，不记录 Cookie 或 token。
  - 静态 HTML 响应下发 `ap_session` Cookie：`Path=/; HttpOnly; SameSite=Strict`，HTTP 下不加 `Secure`。
  - 匿名 `/api/health` 收窄为 `ok`、`version`、`server_time`。
  - 新增 `resolve_static_path()`：`realpath + commonpath` 防 `../`、编码穿越和同前缀目录；正常静态资源不变。
  - `main()` 启动时调用 `configure_security()`，只打印 token 文件路径。
- 文档：README 增加鉴权说明、PowerShell/curl 读取 `data/api-token` 的示例，以及 `data/api-token` 文件条目。
- 测试：新增 `tests/service/test_api_auth.py`，11 个用例用真实回环 HTTP 服务覆盖 AC-1～AC-10；不读真实 `data/`、不联网。
- 验证命令：
  - `python -m unittest tests.service.test_api_auth -v` → 11 passed
  - `python -m unittest discover -s tests -t .` → 165 passed
  - `git diff --check` → 通过

## 未决问题

- 无阻断问题。`--host` 非回环时只把显式 host 加入 Host 允许列表，Origin 仍只允许回环；远程浏览器会被拒绝，README 继续标注不推荐远程绑定。
- 真实浏览器从页面自动携带 Cookie 的行为未做浏览器 E2E；本轮用真实 HTTP + Cookie 头验证，发布前建议手工打开页面冒烟。
