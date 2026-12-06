<#
    build.ps1 - produce dist\auto-purchase-setup-<version>.exe

    Stage layout (consumed by packaging\auto-purchase.iss):
        build\stage\runtime  Python 3.14 embeddable (python.exe + python314.zip + _ssl.pyd)
        build\stage\app      server.py, run.bat, core\*.py, web\*
        build\stage\docs     README.md, CHANGELOG.md, LICENSE.txt

    Whitelist only: data\, __pycache__\, .git\ and *.md (except the two docs) never reach the installer.
#>
[CmdletBinding()]
param(
    [string]$EmbedVersion = '3.14.2',
    [string]$EmbedUrl     = 'https://www.python.org/ftp/python/3.14.2/python-3.14.2-embed-amd64.zip',
    [string]$EmbedSha256  = 'f05e28d161c6b15af64a7cb7f08b4a22b3a6b03eee71baee24ea557b3bdd5798',
    [switch]$Clean,
    [switch]$SkipCompile
)

$ErrorActionPreference = 'Stop'

$Root  = $PSScriptRoot
$Cache = Join-Path $Root 'build\cache'
$Stage = Join-Path $Root 'build\stage'
$Dist  = Join-Path $Root 'dist'
$Zip   = Join-Path $Cache "python-$EmbedVersion-embed-amd64.zip"

function Write-Step([string]$Message) {
    Write-Host "[build] $Message" -ForegroundColor Cyan
}

function Find-Iscc {
    $candidates = @(
        (Join-Path $env:ProgramFiles 'Inno Setup 6\ISCC.exe'),
        (Join-Path $env:LOCALAPPDATA 'Programs\Inno Setup 6\ISCC.exe')
    )
    if ($env:ProgramFiles -and ${env:ProgramFiles(x86)}) {
        $candidates += (Join-Path ${env:ProgramFiles(x86)} 'Inno Setup 6\ISCC.exe')
    }
    foreach ($candidate in $candidates) {
        if ($candidate -and (Test-Path $candidate)) { return $candidate }
    }
    $cmd = Get-Command ISCC.exe -ErrorAction SilentlyContinue
    if ($cmd) { return $cmd.Source }
    return $null
}

# ---------------------------------------------------------------- 1. version
$initPy = Join-Path $Root 'core\__init__.py'
$hit = Select-String -Path $initPy -Pattern '__version__\s*=\s*[''"]([^''"]+)[''"]' | Select-Object -First 1
if (-not $hit) { throw 'cannot read __version__ from ' + $initPy + ' (expect: __version__ = "1.0.0")' }
$Version = $hit.Matches[0].Groups[1].Value
Write-Step "app version: $Version"

# ---------------------------------------------------------------- 1.5 tests
# 发布门禁：任何测试失败都不允许继续 staging/编译。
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
    throw "unit tests failed (exit $LASTEXITCODE); build aborted before staging/compile"
}
Write-Step 'unit tests passed'

# ---------------------------------------------------------------- 2. compiler
$iscc = Find-Iscc
if (-not $iscc) {
    Write-Step 'Inno Setup 6 not found, installing with winget'
    winget install --id JRSoftware.InnoSetup -e --silent --scope user `
        --accept-package-agreements --accept-source-agreements --disable-interactivity
    if ($LASTEXITCODE -ne 0) {
        Write-Warning "per-user install exited with $LASTEXITCODE, retrying with default scope"
        winget install --id JRSoftware.InnoSetup -e --silent `
            --accept-package-agreements --accept-source-agreements --disable-interactivity
    }
    $iscc = Find-Iscc
    if (-not $iscc) { throw 'ISCC.exe not found; install Inno Setup 6 and re-run' }
}
# ISCC.exe 没有版本资源，能读到就校验，读不到只提示要求，让 ISCC 自己的报错说话
$isccVer = [version]'0.0' 
try { $isccVer = [version]((Get-Item $iscc).VersionInfo.FileVersion) } catch { }
if ($isccVer.Major -gt 0 -and $isccVer -lt [version]'6.5') {
    throw "Inno Setup $isccVer is too old; 6.5+ is required (x64compatible + ChineseSimplified.isl)"
}
Write-Step 'compiler requires Inno Setup 6.5+'

# ---------------------------------------------------------------- 3. runtime
New-Item -ItemType Directory -Force -Path $Cache | Out-Null
if (-not (Test-Path $Zip)) {
    Write-Step "downloading $EmbedUrl"
    # Windows PowerShell 5.1 默认可能禁用 TLS 1.2，python.org 只接受 1.2+
    try { [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12 } catch { }
    Invoke-WebRequest -Uri $EmbedUrl -OutFile $Zip -UseBasicParsing
}
$actual = (Get-FileHash -Path $Zip -Algorithm SHA256).Hash.ToLower()
if ($actual -ne $EmbedSha256.ToLower()) {
    Write-Warning "sha256 mismatch, re-downloading once: $Zip"
    Remove-Item $Zip -Force
    Invoke-WebRequest -Uri $EmbedUrl -OutFile $Zip -UseBasicParsing
    $actual = (Get-FileHash -Path $Zip -Algorithm SHA256).Hash.ToLower()
    if ($actual -ne $EmbedSha256.ToLower()) {
        throw "sha256 mismatch for $Zip`n  expected $EmbedSha256`n  actual   $actual"
    }
}
Write-Step "runtime archive verified ($EmbedVersion)"

# ---------------------------------------------------------------- 4. stage
if ($Clean -and (Test-Path $Stage)) { Remove-Item -Recurse -Force $Stage }
foreach ($stale in @('app', 'docs')) {
    $stalePath = Join-Path $Stage $stale
    if (Test-Path $stalePath) { Remove-Item -Recurse -Force $stalePath }
}
foreach ($sub in @('app', 'app\core', 'app\web', 'docs')) {
    New-Item -ItemType Directory -Force -Path (Join-Path $Stage $sub) | Out-Null
}
if (Test-Path (Join-Path $Stage 'runtime')) { Remove-Item -Recurse -Force (Join-Path $Stage 'runtime') }
Add-Type -AssemblyName System.IO.Compression.FileSystem
[System.IO.Compression.ZipFile]::ExtractToDirectory($Zip, (Join-Path $Stage 'runtime'))

$pth = Get-ChildItem -Path (Join-Path $Stage 'runtime') -Filter 'python*._pth' | Select-Object -First 1
if (-not $pth) { throw 'python*._pth not found in the embeddable runtime' }
$lines = @(Get-Content -Path $pth.FullName)
if ($lines -notcontains '..\app') {
    # embeddable runtime runs in isolated mode: PYTHONPATH is ignored, sys.path comes from here
    $lines += '..\app'
    Set-Content -Path $pth.FullName -Value $lines -Encoding ASCII
    Write-Step "patched $($pth.Name): added ..\app"
}

Copy-Item (Join-Path $Root 'server.py') (Join-Path $Stage 'app\server.py') -Force
Copy-Item (Join-Path $Root 'run.bat')   (Join-Path $Stage 'app\run.bat')   -Force
# cmd.exe 遇到只有 LF 的 .bat 会报「命令语法不正确」，落盘前统一成 CRLF（无 BOM）
$bat = Join-Path $Stage 'app\run.bat'
$batText = [IO.File]::ReadAllText($bat, [Text.Encoding]::UTF8) -replace "`r`n", "`n"
[System.IO.File]::WriteAllText($bat, ($batText -replace "`n", "`r`n"), (New-Object System.Text.UTF8Encoding($false)))
if (-not ([IO.File]::ReadAllText($bat, [Text.Encoding]::UTF8)).Contains('自动抢票')) {
    throw "run.bat 中文写入后损坏，检查 build.ps1 的编码处理"
}
Get-ChildItem (Join-Path $Root 'core') -Filter '*.py' -File |
    Copy-Item -Destination (Join-Path $Stage 'app\core') -Force
Get-ChildItem (Join-Path $Root 'web') -File |
    Copy-Item -Destination (Join-Path $Stage 'app\web') -Force
Copy-Item (Join-Path $Root 'README.md')    (Join-Path $Stage 'docs\README.md')    -Force
Copy-Item (Join-Path $Root 'CHANGELOG.md') (Join-Path $Stage 'docs\CHANGELOG.md') -Force
Copy-Item (Join-Path $Root 'packaging\LICENSE.txt') (Join-Path $Stage 'docs\LICENSE.txt') -Force

$leak = Get-ChildItem -Path $Stage -Recurse -Directory |
    Where-Object { $_.Name -in @('data', '__pycache__', '.git') }
if ($leak) { throw "stage contains forbidden directory: $($leak.FullName -join ', ')" }
Write-Step "staged: $((Get-ChildItem $Stage -Recurse -File).Count) files"

# ---------------------------------------------------------------- 4.5 smoke
# 用随附运行时导入 server.py（--help 只解析参数，不启动服务）。
# 先检查关键目录/文件，确保缺 core/ 或 web/ 时在编译前就失败。
$required = @(
    'app\server.py',
    'app\core\__init__.py',
    'app\web\index.html',
    'app\web\app.js',
    'app\web\style.css',
    'runtime\python.exe'
)
foreach ($rel in $required) {
    if (-not (Test-Path (Join-Path $Stage $rel))) {
        throw "stage smoke failed: missing $rel"
    }
}
Write-Step 'stage smoke: required files present'
$smokeOut = & (Join-Path $Stage 'runtime\python.exe') (Join-Path $Stage 'app\server.py') --help 2>&1
if ($LASTEXITCODE -ne 0) {
    throw "stage smoke failed: server.py --help exited $LASTEXITCODE`n$smokeOut"
}
Write-Step 'stage smoke passed: server.py --help'

# ---------------------------------------------------------------- 5. compile
if ($SkipCompile) {
    Write-Step 'skipped compilation (-SkipCompile)'
    return
}

New-Item -ItemType Directory -Force -Path $Dist | Out-Null
$iss  = Join-Path $Root 'packaging\auto-purchase.iss'
$lang = Join-Path $Root 'packaging\ChineseSimplified.isl'
if (-not (Test-Path $lang)) { throw "missing language file: $lang" }

& $iscc "/DAppVersion=$Version" "/DLangFileZh=$lang" $iss
if ($LASTEXITCODE -ne 0) { throw "ISCC failed with exit code $LASTEXITCODE" }

$setup = Get-ChildItem $Dist -Filter '*.exe' | Sort-Object LastWriteTime | Select-Object -Last 1
Write-Step ("installer: {0} ({1:N2} MB)" -f $setup.FullName, ($setup.Length / 1MB))
