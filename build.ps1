<#
    build.ps1 - produce dist\auto-purchase-<version>.zip

    便携布局（解压即用：不安装、不写注册表、目标机无需预装 Python）：
        auto-purchase-<version>\
            run.bat             双击启动，旁边就是 runtime\
            server.py  core\*.py  web\*
            docs\               README.md, CHANGELOG.md, LICENSE.txt
            LICENSE.txt         使用条款
            runtime\            Python 3.14 embeddable，_pth 追加 ".." 指回实例根

    白名单打包：data\、__pycache__\、.git\、tests\ 永不进 zip。
#>
[CmdletBinding()]
param(
    [string]$EmbedVersion = '3.14.2',
    [string]$EmbedUrl     = 'https://www.python.org/ftp/python/3.14.2/python-3.14.2-embed-amd64.zip',
    [string]$EmbedSha256  = 'f05e28d161c6b15af64a7cb7f08b4a22b3a6b03eee71baee24ea557b3bdd5798',
    [switch]$Clean,
    [Alias('SkipArchive')]
    [switch]$SkipCompile
)

$ErrorActionPreference = 'Stop'

$Root  = $PSScriptRoot
$Build = Join-Path $Root 'build'
$Cache = Join-Path $Build 'cache'
$Stage = Join-Path $Build 'stage'
$Dist  = Join-Path $Root 'dist'
$RuntimeZip = Join-Path $Cache "python-$EmbedVersion-embed-amd64.zip"

function Write-Step([string]$Message) {
    Write-Host "[build] $Message" -ForegroundColor Cyan
}

# ---------------------------------------------------------------- 1. version
$initPy = Join-Path $Root 'core\__init__.py'
$hit = Select-String -Path $initPy -Pattern '__version__\s*=\s*[''"]([^''"]+)[''"]' | Select-Object -First 1
if (-not $hit) { throw 'cannot read __version__ from ' + $initPy + ' (expect: __version__ = "1.0.0")' }
$Version = $hit.Matches[0].Groups[1].Value
Write-Step "app version: $Version"

# ---------------------------------------------------------------- 1.5 tests
# 发布门禁：任何测试失败都不允许继续 staging/打包。
$pyCmd = Get-Command python -ErrorAction SilentlyContinue
if ($pyCmd) {
    $PythonExe = $pyCmd.Source
    $PythonArgs = @()
} else {
    $pyCmd = Get-Command py -ErrorAction SilentlyContinue
    if (-not $pyCmd) {
        throw 'python not found in PATH (Python 3.10+ is required to run tests)'
    }
    $PythonExe = $pyCmd.Source
    $PythonArgs = @('-3')
}
Write-Step 'running unit tests (release gate)'
$TestsDir = Join-Path $Root 'tests'
& $PythonExe @PythonArgs -m unittest discover -s $TestsDir -t $Root
if ($LASTEXITCODE -ne 0) {
    throw "unit tests failed (exit $LASTEXITCODE); build aborted before staging/archive"
}
Write-Step 'unit tests passed'

# ---------------------------------------------------------------- 2. runtime
New-Item -ItemType Directory -Force -Path $Cache | Out-Null
if (-not (Test-Path $RuntimeZip)) {
    Write-Step "downloading $EmbedUrl"
    # Windows PowerShell 5.1 默认可能禁用 TLS 1.2，python.org 只接受 1.2+
    try { [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12 } catch { }
    Invoke-WebRequest -Uri $EmbedUrl -OutFile $RuntimeZip -UseBasicParsing
}
$actual = (Get-FileHash -Path $RuntimeZip -Algorithm SHA256).Hash.ToLower()
if ($actual -ne $EmbedSha256.ToLower()) {
    Write-Warning "sha256 mismatch, re-downloading once: $RuntimeZip"
    Remove-Item $RuntimeZip -Force
    Invoke-WebRequest -Uri $EmbedUrl -OutFile $RuntimeZip -UseBasicParsing
    $actual = (Get-FileHash -Path $RuntimeZip -Algorithm SHA256).Hash.ToLower()
    if ($actual -ne $EmbedSha256.ToLower()) {
        throw "sha256 mismatch for $RuntimeZip`n  expected $EmbedSha256`n  actual   $actual"
    }
}
Write-Step "runtime archive verified ($EmbedVersion)"

# ---------------------------------------------------------------- 3. stage
if ($Clean -and (Test-Path $Stage)) { Remove-Item -Recurse -Force $Stage }
foreach ($stale in @('core', 'web', 'docs', 'runtime', 'data')) {
    $stalePath = Join-Path $Stage $stale
    if (Test-Path $stalePath) { Remove-Item -Recurse -Force $stalePath }
}
foreach ($staleFile in @('server.py', 'run.bat', 'LICENSE.txt')) {
    $stalePath = Join-Path $Stage $staleFile
    if (Test-Path $stalePath) { Remove-Item $stalePath -Force }
}
foreach ($sub in @('core', 'web', 'docs')) {
    New-Item -ItemType Directory -Force -Path (Join-Path $Stage $sub) | Out-Null
}

Add-Type -AssemblyName System.IO.Compression.FileSystem
[System.IO.Compression.ZipFile]::ExtractToDirectory($RuntimeZip, (Join-Path $Stage 'runtime'))

$pth = Get-ChildItem -Path (Join-Path $Stage 'runtime') -Filter 'python*._pth' | Select-Object -First 1
if (-not $pth) { throw 'python*._pth not found in the embeddable runtime' }
$lines = @(Get-Content -Path $pth.FullName)
if ($lines -notcontains '..') {
    # embeddable 运行时是 isolated 模式：PYTHONPATH 被忽略，sys.path 只来自这个文件。
    # 布局是 <实例根>\runtime\python.exe，所以 ".." 就是实例根（server.py / core\ / web\ 所在处）。
    $lines += '..'
    Set-Content -Path $pth.FullName -Value $lines -Encoding ASCII
    Write-Step "patched $($pth.Name): added .."
}

Copy-Item (Join-Path $Root 'server.py') (Join-Path $Stage 'server.py') -Force
Copy-Item (Join-Path $Root 'run.bat')   (Join-Path $Stage 'run.bat')   -Force
# cmd.exe 遇到只有 LF 的 .bat 会报「命令语法不正确」，落盘前统一成 CRLF（无 BOM）
$bat = Join-Path $Stage 'run.bat'
$batText = [IO.File]::ReadAllText($bat, [Text.Encoding]::UTF8) -replace "`r`n", "`n"
[System.IO.File]::WriteAllText($bat, ($batText -replace "`n", "`r`n"), (New-Object System.Text.UTF8Encoding($false)))
if (-not ([IO.File]::ReadAllText($bat, [Text.Encoding]::UTF8)).Contains('自动抢票')) {
    throw "run.bat 中文写入后损坏，检查 build.ps1 的编码处理"
}
Get-ChildItem (Join-Path $Root 'core') -Filter '*.py' -File |
    Copy-Item -Destination (Join-Path $Stage 'core') -Force
Get-ChildItem (Join-Path $Root 'web') -File |
    Copy-Item -Destination (Join-Path $Stage 'web') -Force
Copy-Item (Join-Path $Root 'README.md')    (Join-Path $Stage 'docs\README.md')    -Force
Copy-Item (Join-Path $Root 'CHANGELOG.md') (Join-Path $Stage 'docs\CHANGELOG.md') -Force
Copy-Item (Join-Path $Root 'LICENSE.txt')  (Join-Path $Stage 'LICENSE.txt')        -Force
Copy-Item (Join-Path $Root 'LICENSE.txt')  (Join-Path $Stage 'docs\LICENSE.txt')   -Force

$leak = Get-ChildItem -Path $Stage -Recurse -Directory |
    Where-Object { $_.Name -in @('data', '__pycache__', '.git', 'tests') }
if ($leak) { throw "stage contains forbidden directory: $($leak.FullName -join ', ')" }
Write-Step "staged: $((Get-ChildItem $Stage -Recurse -File).Count) files"

# ---------------------------------------------------------------- 3.5 smoke
# 用随附运行时导入 server.py（--help 只解析参数，不启动服务）。
# 先检查关键文件，确保缺 core\ 或 web\ 时在打包前就失败。
$required = @(
    'server.py',
    'run.bat',
    'core\__init__.py',
    'web\index.html',
    'web\app.js',
    'web\style.css',
    'runtime\python.exe',
    'LICENSE.txt',
    'docs\README.md'
)
foreach ($rel in $required) {
    if (-not (Test-Path (Join-Path $Stage $rel))) {
        throw "stage smoke failed: missing $rel"
    }
}
Write-Step 'stage smoke: required files present'
$smokeOut = & (Join-Path $Stage 'runtime\python.exe') (Join-Path $Stage 'server.py') --help 2>&1
if ($LASTEXITCODE -ne 0) {
    throw "stage smoke failed: server.py --help exited $LASTEXITCODE`n$smokeOut"
}
Write-Step 'stage smoke passed: server.py --help'

# 冒烟会留下痕迹：导入 server.py 会构造全局 Store（可能建出空 data\），
# 字节码缓存则会在 core\ 下生成 __pycache__\。打包前统一清掉。
$smokeData = Join-Path $Stage 'data'
if (Test-Path $smokeData) {
    Remove-Item -Recurse -Force $smokeData
    Write-Step 'removed data\ created by the smoke run'
}
$pycache = Get-ChildItem -Path $Stage -Recurse -Directory -Filter '__pycache__'
if ($pycache) {
    $pycache | Remove-Item -Recurse -Force
    Write-Step "removed $($pycache.Count) __pycache__ dir(s) created by the smoke run"
}
$leak = Get-ChildItem -Path $Stage -Recurse -Directory |
    Where-Object { $_.Name -in @('data', '__pycache__', '.git', 'tests') }
if ($leak) { throw "stage contains forbidden directory after smoke: $($leak.FullName -join ', ')" }

# ---------------------------------------------------------------- 4. archive
if ($SkipCompile) {
    Write-Step 'skipped archive (-SkipCompile): build\stage is ready'
    return
}

$PayloadRoot = Join-Path $Build 'payload'
$PayloadDir  = Join-Path $PayloadRoot ("auto-purchase-" + $Version)
if (Test-Path $PayloadDir) { Remove-Item -Recurse -Force $PayloadDir }
New-Item -ItemType Directory -Force -Path $PayloadDir | Out-Null
Copy-Item -Path (Join-Path $Stage '*') -Destination $PayloadDir -Recurse -Force

New-Item -ItemType Directory -Force -Path $Dist | Out-Null
$DistZip = Join-Path $Dist ("auto-purchase-" + $Version + ".zip")
if (Test-Path $DistZip) { Remove-Item $DistZip -Force }
[System.IO.Compression.ZipFile]::CreateFromDirectory(
    $PayloadDir,
    $DistZip,
    [System.IO.Compression.CompressionLevel]::Optimal,
    $true
)

$info = Get-Item $DistZip
Write-Step ("portable zip: {0} ({1:N2} MB)" -f $info.FullName, ($info.Length / 1MB))
Write-Step ("usage: 解压后进入 auto-purchase-{0}\ 双击 run.bat；目标机无需预装 Python" -f $Version)
