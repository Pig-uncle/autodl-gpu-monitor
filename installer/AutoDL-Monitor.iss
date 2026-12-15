#ifndef AppVersion
  #define AppVersion "0.4.0"
#endif
#ifndef SourceDir
  #define SourceDir "..\dist-release\AutoDL-Monitor"
#endif
#ifndef OutputDir
  #define OutputDir "..\release"
#endif

[Setup]
AppId={{9B72C1A8-4F6E-4D13-91D5-7E4B9E3A6C01}
AppName=AutoDL + Colab GPU Monitor
AppVersion={#AppVersion}
AppVerName=AutoDL + Colab GPU Monitor v{#AppVersion}
AppPublisher=Pig-uncle
AppPublisherURL=https://github.com/Pig-uncle/autodl-gpu-monitor
AppSupportURL=https://github.com/Pig-uncle/autodl-gpu-monitor/issues
AppUpdatesURL=https://github.com/Pig-uncle/autodl-gpu-monitor/releases
DefaultDirName={localappdata}\AutoDL-GPU-Monitor
DefaultGroupName=AutoDL + Colab GPU Monitor
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir={#OutputDir}
OutputBaseFilename=AutoDL-GPU-Monitor-Setup-v{#AppVersion}
SetupIconFile=..\assets\app.ico
UninstallDisplayIcon={app}\AutoDL-Monitor.exe
Compression=lzma2/ultra64
SolidCompression=yes
WizardStyle=modern
AppMutex=Local\AutoDLGPUMonitorV1
CloseApplications=yes
RestartApplications=no

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "Create a desktop shortcut"; GroupDescription: "Additional shortcuts:"

[Files]
Source: "{#SourceDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\AutoDL + Colab GPU Monitor"; Filename: "{app}\AutoDL-Monitor.exe"; IconFilename: "{app}\AutoDL-Monitor.exe"
Name: "{group}\Colab CLI Terminal"; Filename: "{sys}\cmd.exe"; Parameters: "/k cd /d ""{app}"" && echo Bundled Google Colab CLI ready. Try: colab usage"; WorkingDir: "{app}"; IconFilename: "{app}\AutoDL-Monitor.exe"
Name: "{group}\Uninstall AutoDL + Colab GPU Monitor"; Filename: "{uninstallexe}"
Name: "{autodesktop}\AutoDL + Colab GPU Monitor"; Filename: "{app}\AutoDL-Monitor.exe"; IconFilename: "{app}\AutoDL-Monitor.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\AutoDL-Monitor.exe"; Description: "Launch AutoDL + Colab GPU Monitor now"; Flags: nowait postinstall skipifsilent

[Code]
procedure StopRunningMonitor();
var
  ResultCode: Integer;
begin
  Exec(
    ExpandConstant('{sys}\WindowsPowerShell\v1.0\powershell.exe'),
    '-NoProfile -WindowStyle Hidden -Command "try { Invoke-RestMethod -Uri ''http://127.0.0.1:18765/api/shutdown'' -Method Post -ContentType ''application/json'' -Body ''{}'' -TimeoutSec 2 | Out-Null } catch {}"',
    '',
    SW_HIDE,
    ewWaitUntilTerminated,
    ResultCode
  );
  Sleep(1000);
end;

function InitializeSetup(): Boolean;
begin
  StopRunningMonitor();
  Result := True;
end;

function InitializeUninstall(): Boolean;
begin
  StopRunningMonitor();
  Result := True;
end;
