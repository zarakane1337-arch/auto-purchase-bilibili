# 交接：请求层拟真 v2（SPEC-014/015/017）待提交

> 写于 2026-12-09 22:40 ｜ 会话 `ses_db9207142ffeJ5Gu9yquFNnOh9` ｜ 仓库 `auto-purchase` ｜ 分支 `feat/testability-refactor` ｜ 状态 **已完成待验收（未提交）**

## 一句话现状

SPEC-014（节奏抖动）、SPEC-015（clickPosition 随机化 + 浏览顺序）、SPEC-017（标准库请求头画像 + gzip/deflate）已在工作区实现，全量 **241 个用例通过**；但整批代码、测试和文档尚未提交，且 `tests/engine/test_engine_timing.py` 被保存成 CRLF，导致 `git diff --check` 报 trailing whitespace。SPEC-013/016 已标记 `superseded`，v1.0.0 发布说明已存在，但还没有覆盖这批拟真行为。

## 下一步第一件事

1. 把 `tests/engine/test_engine_timing.py` 恢复为 LF 行尾，然后跑门禁与全量测试：

   ```powershell
   $p = 'tests/engine/test_engine_timing.py'
   $t = [IO.File]::ReadAllText($p) -replace "`r`n", "`n"
   [IO.File]::WriteAllText($p, $t, (New-Object System.Text.UTF8Encoding($false)))
   git diff --check
   python -m unittest discover -s tests -t .
   ```

2. 复核 `git diff` / 新增文件后，按用户确认再提交（不要自动 commit）；提交前先决定 v1.0.0 发布说明是否要同步 241 用例与拟真行为。

## 已完成（含证据）

| # | 做了什么 | 证据 |
| --- | --- | --- |
| 1 | SPEC-014 重试/蹲票抖动，风控退避保持确定性 | `core/engine.py:39` `DEFAULT_JITTER`、`:414` `_jitter`、`:505` monitor、`:690` retry；`tests/engine/test_pacing_jitter.py` |
| 2 | SPEC-015 `clickPosition` 坐标随机化 | `core/bili.py:31` 区间常量、`:398` 可注入 `_rng`、`:618` `_click_position`；`tests/protocol/test_click_position.py` |
| 3 | SPEC-015 浏览顺序 detail → buyer/list → prepare | `tests/engine/test_browse_order.py`（1 个用例） |
| 4 | SPEC-017 请求头画像与 gzip/deflate 解码 | `core/httpc.py:22` `CHROME_VERSION`、`:37` `DEFAULT_BROWSER_HEADERS`、`:53` `_decode_body`、`:252` 响应解码；`tests/protocol/test_header_profile.py`（9 个） |
| 5 | 拟真票据与决策文档 | `docs/specs/SPEC-014/015/017`、`docs/specs/index-anti-detection.md`、`docs/adr/0008`（已撤销）、`docs/adr/0009`、`docs/requirements/anti-detection.md` |
| 6 | 全量回归 | `python -m unittest discover -s tests -t .` → **Ran 241 tests ... OK**（约 36s，2026-12-09 22:37） |
| 7 | 上一轮 1.0.0 工作已提交 | `git log`：`4e39001 进行了架构优化，修复了一些小BUG`；发布说明 `docs/releases/v1.0.0.md` 已由 `830caef`/`4addcd9` 更新 |

## 待办

- [ ] **修复 `test_engine_timing.py` 行尾** — 入口 `tests/engine/test_engine_timing.py`；预期：CRLF → LF，只保留 14 行语义改动；验证：`git diff --check`。
- [ ] **提交拟真 v2 批次** — 入口：5 个已修改文件 + 12 个未跟踪文件；先 `git diff` 复核，再按用户意愿 commit；验证：`python -m unittest discover -s tests -t .`。
- [ ] **对齐 v1.0.0 发布说明** — `docs/releases/v1.0.0.md` 当前写 222 个用例，且未描述 jitter/clickPosition/header 画像；决定是更新 1.0.0 说明还是升版本后另写。
- [ ] **需求状态复核** — `docs/requirements/anti-detection.md` 仍标“草案（待评审）”，但 SPEC-014/015/017 已 done；用户确认后更新状态。
- [ ] **非阻断未决项** — 抖动默认 ±30% 是否合适；`clickPosition` 区间是否按目标分辨率调整；头顺序/大小写无法对齐 Chrome（ADR 0009 已接受）。

## 关键决策

- **维持零第三方依赖**：撤回 `curl_cffi`（ADR 0008 已撤销），接受标准库无法伪造 Chrome TLS/JA3/JA4、HTTP/2、完整头顺序的短板（ADR 0009）。
- **抖动只作用于重试与蹲票轮询**：风控指数退避保持确定性；开抢时刻不加抖动，保护既有的 ±100ms 精度契约（SPEC-014 记录中有偏差说明）。
- **clickPosition 只随机 x/y**：`origin`/`now` 相对偏移保持不变，避免破坏既有协议断言。
- **Accept-Encoding 只声明 gzip/deflate**：标准库解不了 br/zstd，声明了反而会让 JSON 解析失败。

## 坑（不要重踩）

- `tests/engine/test_engine_timing.py` 当前是 **CRLF**（HEAD 是 LF）。直接用会改行尾的编辑器保存会再次触发 `git diff --check` 的 trailing whitespace；改完必须确认 `CRLF=0`。
- `git diff --check` **不检查未跟踪文件**；新增的 4 个测试文件与文档需在 `git add` 后再做一次 whitespace/行尾检查。
- 不要把抖动加到 `_sleep_until` 的最终开抢时刻：`tests/engine/test_engine_time_base.py` 断言首次 `submit_order` 落在目标 ±100ms。
- `.gitignore` 末尾有 `# >>> clear >>>` 托管段，自定义规则应写在该段外。
- 现有 release log 的测试数（222）已经落后于当前 241；直接发布会导致文档与构建不一致。
- 本批改动文件里 **没有** `TODO/FIXME/HACK/XXX` 标记；上面的待办来自票据未决项、提交卫生与发布说明对齐，不是代码 TODO。

## 外部状态

- 服务：未监听 8765（`Get-NetTCPConnection -LocalPort 8765` 无结果）。
- 后台任务：无。
- 构建产物：当前没有 `build/`、`dist/`（已被清理或未重建）。
- 未提交改动：`git status --porcelain -uall` 显示 5 个 `M`、12 个 `??`；无暂存内容。
- 凭据/数据：`data/`、`data/api-token`、`data/browser-profile` 均未改动，也未纳入本次改动。

## 验证命令

```powershell
# 1. 行尾与空白检查（修完 test_engine_timing.py 后应退出 0）
git diff --check

# 2. 全量回归
python -m unittest discover -s tests -t .

# 3. 看未提交范围（含未跟踪文件）
git status --porcelain -uall
git diff --stat

# 4. 看拟真票据状态
Select-String -Path docs/specs/index-anti-detection.md -Pattern 'SPEC-014|SPEC-015|SPEC-017|状态'
```

## 事实 / 推断 / 未知

- **事实**：全量 241 用例通过；SPEC-014/015/017 状态为 `done`；SPEC-013/016 为 `superseded`；工作区有未提交改动；`test_engine_timing.py` 为 CRLF，`git diff --check` 当前失败。
- **推断**：这批未提交改动就是拟真 v2 的完整实现，等待复核后提交；v1.0.0 发布说明尚未同步这批行为。
- **未知**：用户是否把拟真 v2 并入 1.0.0 还是升版本；是否要在提交前补一次真实站点/真实请求头验证；`docs/requirements/anti-detection.md` 的“待评审”何时能转为已确认。

## 相关文件

- `core/engine.py` — 抖动配置、`_jitter()`、monitor/retry 接入。
- `core/bili.py` — clickPosition 区间、可注入随机源。
- `core/httpc.py` — Chrome 版本常量、浏览器默认头、gzip/deflate 解码。
- `tests/engine/test_pacing_jitter.py`、`tests/engine/test_browse_order.py`、`tests/protocol/test_click_position.py`、`tests/protocol/test_header_profile.py` — 本批新增测试。
- `docs/specs/index-anti-detection.md` — 013～017 状态权威索引。
- `docs/requirements/anti-detection.md` — 拟真需求基线（仍标草案）。
- `docs/releases/v1.0.0.md` — 已存在的 1.0.0 发布说明，需与当前 241 用例对齐。
- `docs/adr/0008-anti-detection-hardening.md`、`docs/adr/0009-stdlib-only-accept-tls-gap.md` — 第三方方案撤回与标准库边界。
