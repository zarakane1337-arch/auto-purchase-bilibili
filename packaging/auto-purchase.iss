; bilibili 会员购 · 自动抢票 —— Inno Setup 安装脚本
; 设计依据：docs/adr/0002-inno-setup-embeddable-python.md
; 构建入口：build.ps1（会传入 AppVersion 与 LangFileZh 两个定义）

#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif

#ifndef LangFileZh
  #define LangFileZh "ChineseSimplified.isl"
#endif

#define AppName "bilibili 会员购 · 自动抢票"
#define AppShortName "auto-purchase"
#define AppPublisher "auto-purchase"
#define StageDir "..\build\stage"

[Setup]
; 固定 AppId：升级时原地覆盖，绝不产生第二个安装实例
AppId={{5F4E2C71-9C3A-4E8B-8A1D-2B7C6D0E9A31}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher={#AppPublisher}
DefaultDirName={localappdata}\Programs\{#AppShortName}
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
; 每用户安装：全程无 UAC，data\ 天然可写（见 ADR 0002）
PrivilegesRequired=lowest
UsedUserAreasWarning=no
OutputDir=..\dist
#ifdef TestMode
; 仅用于本地端到端验证：不写开始菜单、不注册卸载项，正常构建不要传 -DTestMode
OutputBaseFilename={#AppShortName}-setup-test
Uninstallable=no
#else
OutputBaseFilename={#AppShortName}-setup-{#AppVersion}
#endif
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
; Python 3.14 只支持 Windows 10 及以上
MinVersion=10.0
LicenseFile=LICENSE.txt
UninstallDisplayName={#AppName}
UninstallDisplayIcon={app}\runtime\python.exe
CloseApplications=yes
RestartApplications=no
SetupLogging=yes
VersionInfoVersion={#AppVersion}
VersionInfoDescription={#AppName} 安装程序
VersionInfoProductName={#AppName}
VersionInfoProductVersion={#AppVersion}
; 签名位：拿到代码签名证书后取消下面一行注释，并在编译时用 /S<name>=... 指定签名工具（见 ADR 0002）
;SignTool=signtool

[Languages]
Name: "en"; MessagesFile: "compiler:Default.isl"
Name: "zh"; MessagesFile: "{#LangFileZh}"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[Files]
; 随附的 Python 3.14 embeddable 运行时（python.exe / python314.zip / _ssl.pyd / vcruntime）
Source: "{#StageDir}\runtime\*"; DestDir: "{app}\runtime"; Flags: ignoreversion recursesubdirs createallsubdirs
; 应用代码白名单：绝不包含 data\、__pycache__\
Source: "{#StageDir}\app\server.py"; DestDir: "{app}\app"; Flags: ignoreversion
Source: "{#StageDir}\app\run.bat"; DestDir: "{app}\app"; Flags: ignoreversion
Source: "{#StageDir}\app\core\*.py"; DestDir: "{app}\app\core"; Flags: ignoreversion
Source: "{#StageDir}\app\web\*"; DestDir: "{app}\app\web"; Flags: ignoreversion
Source: "{#StageDir}\docs\*"; DestDir: "{app}\docs"; Flags: ignoreversion

[Dirs]
; 首次运行前就把数据目录建好，权限归当前用户
Name: "{app}\app\data"

[Icons]
#ifndef TestMode
Name: "{group}\{#AppName}"; Filename: "{app}\app\run.bat"; WorkingDir: "{app}\app"
Name: "{group}\{cm:UninstallProgram,{#AppName}}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\app\run.bat"; WorkingDir: "{app}\app"; Tasks: desktopicon
#endif

[Run]
; nowait 必须写：server.py 是 serve_forever()，否则安装器会一直等它退出
#ifndef TestMode
Filename: "{app}\app\run.bat"; Description: "{cm:LaunchProgram,{#AppName}}"; Flags: nowait postinstall skipifsilent shellexec
#endif

[UninstallDelete]
; 卸载即清空用户数据（state.json 里的 Cookie 与 browser-profile 一并删除）
Type: filesandordirs; Name: "{app}\app\data"
Type: filesandordirs; Name: "{app}\runtime\__pycache__"
Type: filesandordirs; Name: "{app}\app\core\__pycache__"
