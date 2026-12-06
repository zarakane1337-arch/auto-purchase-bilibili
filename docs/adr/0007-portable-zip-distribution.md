# 分发改为便携 zip：去掉安装程序，保留随附运行时

分发形态从 Inno Setup 安装包改为**便携 zip**：`dist\auto-purchase-<版本>.zip` 解压即用，包里仍随附 Python 3.14 embeddable 运行时。取代 [ADR 0002](0002-inno-setup-embeddable-python.md) 的安装程序部分，保留其中「必须随附运行时」的结论。

这样改的理由有三条：分发对象是一台 Windows 机器上的一次性拷入，不需要开始菜单项、卸载注册项或逐用户路径；安装程序带来的工具链代价（ISCC 6.5+、`winget` 兜底安装、`ChineseSimplified.isl`、`.iss` 里的话术与许可页）远大于它省下的手工步骤；而 zip 保留了「目标机不装 Python」这一核心收益——`runtime\` 目录就是一个完整解释器，零第三方依赖（[ADR 0003](0003-stdlib-only-hard-constraint.md)）让这件事成立。

**决策**：

1. 产物是 `dist\auto-purchase-<版本>.zip`，压缩包内单一顶层目录 `auto-purchase-<版本>\`，解压后直接看到 `run.bat`。
2. 布局扁平化：`run.bat`、`server.py`、`core\`、`web\`、`docs\`、`LICENSE.txt`、`runtime\` 同在实例根；`python*._pth` 追加 `..`（实例根）而不是 `..\app`。
3. 保留 ADR 0002 里仍然成立的构建要素：embeddable 包 SHA-256 校验、白名单 stage、全量 unittest 门禁、`server.py --help` 冒烟（冒烟产生的 `data\` 与 `__pycache__\` 在打包前清掉）。
4. 删除 `packaging/`（`.iss`、`.isl`）；`packaging/LICENSE.txt` 移到仓库根 `LICENSE.txt`，随包分发两份（实例根与 `docs\`）。
5. `-SkipCompile` 保留原参数名（别名 `-SkipArchive`），语义变为「门禁 + stage + 冒烟后返回，不产出 zip」。
6. `.gitattributes` 去掉 `.iss` / `.isl` 的 CRLF 固定项，其余不变。

**考虑过的方案**：
- *纯源码 zip（要求目标机预装 Python）*：会重新撞上 Microsoft Store 的 `python.exe` 别名、PATH 缺失、版本低于 3.10 三种故障，`run.bat` 的三级探测失败模式一个不少——这正是 ADR 0002 当初要消灭的问题。
- *继续用安装程序，只是不签名*：SmartScreen 的「未知发布者」仍在，且用户要过向导、系统要留卸载项，与「解压即用」直接冲突。
- *PyInstaller onedir*：为了 55 KB 的源码引入打包器，还会把 `ROOT` 与 `data\` 的语义搞复杂（见 ADR 0002 的否决理由），不划算。

**后果**：
- 没有开始菜单项、桌面快捷方式与卸载入口；升级 = 解压新版覆盖同名文件（保留 `data\` 即保留登录态），卸载 = 删除目录（`data\` 里的 Cookie 与浏览器配置一并删除）。
- 不再有安装向导里「必须点接受才能继续」的许可页；条款以随包的 `LICENSE.txt` 与 `README.md` 顶部声明为准，约束力靠使用行为而非点击动作。
- 产物体积略增（zip 约 11.3 MB，安装包曾用 lzma2 压到 11.1 MB），换来构建链少一整套外部工具。
- 运行时目录与 `run.bat` 同级，`run.bat` 只剩「同级 `runtime\python.exe`」与「本机 `python` / `py -3`」两种分支；安装向导专用的最小化自举逻辑一并删除。

**实现与验证（2026-12-06，版本 1.0.0）**：
- `build.ps1` 去掉 `Find-Iscc`、`winget` 安装、ISCC 版本校验与调用、语言文件检查，改为 `[System.IO.Compression.ZipFile]::CreateFromDirectory(..., includeBaseDirectory=$true)`。
- `run.bat` 去掉安装布局分支（`..\runtime`）与 `AP_MINIMIZED` 自举，缺少运行时时的提示改为「便携包请确认解压完整」。
- `tests/service/test_build_gate.py` 增加回归断言：`build.ps1` 里不得再出现 `ISCC`、`Inno Setup`、`winget`、`.iss`、`.isl`。
- 全量 223 用例通过；`build.ps1` 产出 `dist\auto-purchase-1.0.0.zip`（11.29 MB），解压到临时目录后 `runtime\python.exe server.py --help` 退出码 0，启动服务后 `GET /api/health` 返回 `{"ok":true,"version":"1.0.0"}`，`data\` 在实例根自动创建，包内无 `data\`、`tests\`、`__pycache__\`。
