param(
    [string]$PythonExe = '',
    [switch]$SkipPyInstaller,
    [switch]$SkipInstaller
)

$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

if (-not $PythonExe) {
    $VenvPy = Join-Path $Root '.venv\Scripts\python.exe'
    if (Test-Path $VenvPy) {
        $PythonExe = $VenvPy
    } else {
        $PythonExe = 'python'
    }
}

$VersionLine = Get-Content (Join-Path $Root 'app_version.py') -Raw
if ($VersionLine -notmatch "APP_VERSION\s*=\s*'([^']+)'") {
    throw 'Failed to read APP_VERSION from app_version.py'
}
$AppVersion = $Matches[1]
Write-Host "Building AutoDL + Colab GPU Monitor v$AppVersion..."

$DistRoot = Join-Path $Root 'dist-release'
$WorkRoot = Join-Path $Root 'build-release'
$ReleaseDir = Join-Path $Root 'release'
$AppDist = Join-Path $DistRoot 'AutoDL-Monitor'

if (-not $SkipPyInstaller) {
    foreach ($dir in @($DistRoot, $WorkRoot)) {
        if (Test-Path $dir) { Remove-Item $dir -Recurse -Force }
    }
    # 1. Build multi-EXE bundle (AutoDL-Monitor.exe GUI tray + colab-cli.exe console)
    & $PythonExe -m PyInstaller --noconfirm --clean --distpath $DistRoot --workpath $WorkRoot (Join-Path $Root 'AutoDL-Monitor.spec')
    if ($LASTEXITCODE -ne 0) {
        throw "PyInstaller build failed with exit code $LASTEXITCODE"
    }
}
New-Item -ItemType Directory -Path $ReleaseDir -Force | Out-Null

# 2. Bundle helper CLI wrapper and docs (never include .local or config.local.json)
Copy-Item (Join-Path $Root 'scripts\colab.cmd') (Join-Path $AppDist 'colab.cmd') -Force
Copy-Item (Join-Path $Root 'README.md') (Join-Path $AppDist 'README.md') -Force
$LauncherBat = Join-Path $Root '启动控制台.bat'
if (Test-Path $LauncherBat) {
    Copy-Item $LauncherBat (Join-Path $AppDist '启动控制台.bat') -Force
}

foreach ($sensitive in @('.local', 'config.local.json')) {
    $p = Join-Path $AppDist $sensitive
    if (Test-Path $p) {
        throw "Refusing to package sensitive local file: $p"
    }
}

# 3. Package portable ZIP (matches update_checker.py naming convention)
$ZipName = "AutoDL-GPU-Monitor-Windows-v$AppVersion.zip"
$ZipPath = Join-Path $ReleaseDir $ZipName
if (Test-Path $ZipPath) { Remove-Item $ZipPath -Force }
Add-Type -AssemblyName System.IO.Compression.FileSystem
[System.IO.Compression.ZipFile]::CreateFromDirectory(
    $AppDist,
    $ZipPath,
    [System.IO.Compression.CompressionLevel]::Optimal,
    $false
)
Write-Host "[OK] Portable ZIP: $ZipPath"

# 4. Build Windows Setup.exe via Inno Setup
$SetupPath = $null
if (-not $SkipInstaller) {
    $IsccCandidates = @(
        (Get-Command iscc -ErrorAction SilentlyContinue | Select-Object -ExpandProperty Source -ErrorAction SilentlyContinue),
        "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe",
        'C:\Program Files (x86)\Inno Setup 6\ISCC.exe',
        'C:\Program Files\Inno Setup 6\ISCC.exe'
    ) | Where-Object { $_ -and (Test-Path $_) }

    $Iscc = $IsccCandidates | Select-Object -First 1
    if (-not $Iscc) {
        throw 'Inno Setup (ISCC.exe) not found. Install Inno Setup 6 or pass -SkipInstaller.'
    }

    $IssPath = Join-Path $Root 'installer\AutoDL-Monitor.iss'
    & $Iscc "/DAppVersion=$AppVersion" "/DSourceDir=$AppDist" "/DOutputDir=$ReleaseDir" $IssPath
    if ($LASTEXITCODE -ne 0) {
        throw "Inno Setup failed with exit code $LASTEXITCODE"
    }
    $SetupPath = Join-Path $ReleaseDir "AutoDL-GPU-Monitor-Setup-v$AppVersion.exe"
    Write-Host "[OK] Windows Installer: $SetupPath"
}

# 5. Write SHA256SUMS.txt
$Artifacts = @($ZipPath)
if ($SetupPath -and (Test-Path $SetupPath)) {
    $Artifacts += $SetupPath
}
$SumLines = foreach ($file in $Artifacts) {
    $h = (Get-FileHash -Path $file -Algorithm SHA256).Hash.ToLowerInvariant()
    "$h  $(Split-Path -Leaf $file)"
}
$SumPath = Join-Path $ReleaseDir 'SHA256SUMS.txt'
[System.IO.File]::WriteAllText($SumPath, ($SumLines -join "`n") + "`n", [System.Text.UTF8Encoding]::new($false))
Write-Host "[OK] Checksums: $SumPath"
Get-Content $SumPath
