# Inno Setup 打包：per-user 安装 + 随附 embeddable Python

> **状态：已废弃（2026-12-06）** · 取代者：[ADR 0007](0007-portable-zip-distribution.md)（便携 zip）
>
> 本文保留当时的决策与取舍，用来解释「为什么必须随附运行时」。**安装程序部分已移除**：`packaging/`（`.iss`/`.isl`）删除，产物改为 `dist\auto-purchase-<版本>.zip`，解压即用。下文的 per-user 安装目录、`app\` 分层、`..\app` 的 `_pth` 补丁、ISCC 编译步骤均已不再适用。

安装包用 Inno Setup 6 封装,**每用户**安装到 `{localappdata}\Programs\auto-purchase`(`PrivilegesRequired=lowest`,全程无 UAC),并随包分发 Python 3.14 embeddable 运行时(`runtime\`),由 `python314._pth` 追加 `..\app` 把应用目录送进 `sys.path`——embeddable 包处于 isolated 模式,`PYTHONPATH` 会被忽略,所以必须改 `_pth` 而不是设环境变量。

这样做而不是别的,原因有三条,都直接对着本项目的形状:项目零第三方依赖(`README`),所以不需要 pip / venv / 依赖锁,一个 12 MB 的解释器目录就是全部运行时;`server.py:24` 的 `ROOT` 基于 `__file__`,装到任意目录都能找到 `core\` 与 `web\`;per-user 安装让 `server.py:35` 的 `DATA_DIR = ROOT\data` 天然可写,`data\browser-profile` 给 Chrome 当 `--user-data-dir` 也不需要额外授权——**这是整条路线唯一零代码改动的解**。

**考虑过的方案**:
- *PyInstaller onedir 再套 Inno*:能自动收 Qt/隐式导入,但 onefile 会把 `ROOT` 指到 `%TEMP%\_MEIxxxx`,`data\` 跟着进临时目录、退出即丢 Cookie;onedir 则要加 `sys.frozen` 分支改 `ROOT`。为了 55 KB 的源码引入一个打包器,不划算。
- *安装到 `Program Files` + 管理员权限*:必须把 `DATA_DIR` 迁到 `%LOCALAPPDATA%` 并写迁移逻辑,还会撞 UAC。
- *要求目标机预装 Python*:继续撞 Microsoft Store 的 `python.exe` 别名、PATH 缺失、版本低于 3.10 三种故障,`run.bat` 那套 `where python` 探测的失败模式一个不少。
- *PySide6 桌面壳*:曾评估并放弃——LGPL 之外,`pyside6-addons` 会把安装包推到 350–450 MB,与"轻量免安装"的动机直接冲突,且要把 `web/app.js` 的 670+ 行前端逻辑重写成控件。

**后果**:
- 卸载**整目录删除** `{app}\app\data`(含 `state.json` 的 `SESSDATA`/`bili_jct` 与 28 MB 的 `browser-profile`),重装需重新登录——这是明确选择的,不是疏漏。
- `[Run]` 必须 `nowait`(`server.py` 是 `serve_forever()`,否则安装器永久等待);`[Files]` 是白名单,`data\`、`__pycache__\`、`.git\` 绝不进包。
- 安装包无数字签名,首次运行会出现 SmartScreen「未知发布者」;`.iss` 里留了 `SignTool` 的位置,将来加证书只改一处。
- 构建入口是 `build.ps1`:下载并校验 embeddable 包 SHA-256 → 打 `_pth` 补丁 → 白名单 stage → 调 `ISCC.exe`(缺失时用 `winget install JRSoftware.InnoSetup` 装),产物落 `dist\`。

**实现备注**:
- embeddable 包本身 12.0 MB,`lzma2/max` 压缩后的安装器 11.1 MB(含应用、文档与中文语言文件)。
- ISCC 需 6.5 以上(`x64compatible` 要 6.3、`ChineseSimplified.isl` 要 6.5),`build.ps1` 会先校验版本再编译;装 Inno Setup 时先用 `--scope user`,失败再退回默认 scope,避免非管理员会话触发 UAC。
- `.iss` 里的 `#ifdef TestMode` 只管本地端到端验证:传 `-DTestMode=1` 会产出 `auto-purchase-setup-test.exe`、不写开始菜单、不注册卸载项(用于在受限环境里核对 payload 与运行时)。日常构建不要传这个开关。
- 日志镜像不走逐行追加,而是启动时把 `sys.stdout` / `sys.stderr` 换成 Tee 写 `data/app.log`(超过 2 MB 在启动时轮转一次),这样启动横幅、端口占用、异常栈都会进日志。
