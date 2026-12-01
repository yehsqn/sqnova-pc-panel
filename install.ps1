param(
    [string]$InstallDir = ""
)

$ErrorActionPreference = "Stop"

if (-not $InstallDir) {
    $InstallDir = Join-Path $env:LOCALAPPDATA "sqnova-pc-panel"
}

$RepoZipUrl = "https://github.com/yehsqn/sqnova-pc-panel/archive/refs/heads/main.zip"
$TempRoot = Join-Path ([System.IO.Path]::GetTempPath()) ("sqnova-install-" + [Guid]::NewGuid().ToString("N"))
$ZipPath = Join-Path $TempRoot "sqnova-pc-panel.zip"
$ExtractDir = Join-Path $TempRoot "src"

Write-Host "==========================================================" -ForegroundColor Cyan
Write-Host "  sqnova PC Kontrol Paneli - Otomatik Kurulum" -ForegroundColor Cyan
Write-Host "==========================================================" -ForegroundColor Cyan
Write-Host "[1/5] Kaynak kod indiriliyor..."

try {
    New-Item -ItemType Directory -Path $TempRoot -Force | Out-Null
    [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
    Invoke-WebRequest -Uri $RepoZipUrl -OutFile $ZipPath -UseBasicParsing

    Write-Host "[2/5] Arsiv aciliyor ve kurulum klasorune kopyalaniyor: $InstallDir"
    Expand-Archive -Path $ZipPath -DestinationPath $ExtractDir -Force
    $SourceDir = Get-ChildItem -Path $ExtractDir -Directory | Select-Object -First 1
    if (-not $SourceDir) {
        throw "Indirilen arsiv icerigi bos."
    }

    $ConfigBackup = $null
    $ExistingConfig = Join-Path $InstallDir "panel_config.json"
    if (Test-Path $ExistingConfig) {
        $ConfigBackup = Join-Path $TempRoot "panel_config.backup.json"
        Copy-Item -Path $ExistingConfig -Destination $ConfigBackup -Force
    }

    New-Item -ItemType Directory -Path $InstallDir -Force | Out-Null
    Get-ChildItem -Path $SourceDir.FullName -Force | ForEach-Object {
        if ($_.Name -eq ".venv") { return }
        $TargetPath = Join-Path $InstallDir $_.Name
        Copy-Item -Path $_.FullName -Destination $TargetPath -Recurse -Force
    }

    if ($ConfigBackup -and (Test-Path $ConfigBackup)) {
        Copy-Item -Path $ConfigBackup -Destination $ExistingConfig -Force
        Write-Host "      Mevcut panel_config.json korundu." -ForegroundColor Green
    }

    Write-Host "[3/5] Python ortami ve bagimliliklar kuruluyor..."
    Push-Location $InstallDir
    try {
        $cmdRes = Start-Process -FilePath "cmd.exe" -ArgumentList "/c `"Start-Panel.bat --setup-only`"" -WorkingDirectory $InstallDir -Wait -PassThru
        if ($cmdRes.ExitCode -ne 0) {
            throw "Start-Panel.bat --setup-only hata kodu: $($cmdRes.ExitCode)"
        }

        Write-Host "[4/5] Masaustu, Baslat Menusu ve Oto-Baslat kisayollari olusturuluyor..."
        $VenvPython = Join-Path $InstallDir ".venv\Scripts\python.exe"
        $VenvPythonW = Join-Path $InstallDir ".venv\Scripts\pythonw.exe"
        & $VenvPython (Join-Path $InstallDir "install_app.py")
        if ($LASTEXITCODE -ne 0) {
            throw "install_app.py basarisiz oldu."
        }

        try {
            Start-Process netsh -ArgumentList "advfirewall firewall delete rule name=PCKontrolPaneli8765" -Verb RunAs -Wait -ErrorAction Stop
            Start-Process netsh -ArgumentList "advfirewall firewall add rule name=PCKontrolPaneli8765 dir=in action=allow protocol=TCP localport=8765 profile=any" -Verb RunAs -Wait -ErrorAction Stop
        } catch {
            Write-Host "[Bilgi] Guvenlik duvari izni atlandi (istege bagli)." -ForegroundColor Yellow
        }

        Write-Host "[5/5] Uygulama sistem tepsisinde baslatiliyor..."
        if (Test-Path $VenvPythonW) {
            Start-Process -FilePath $VenvPythonW -ArgumentList "tray_app.py --open" -WorkingDirectory $InstallDir
        } else {
            Start-Process -FilePath $VenvPython -ArgumentList "tray_app.py --open" -WorkingDirectory $InstallDir
        }
    } finally {
        Pop-Location
    }

    Write-Host ""
    Write-Host "Kurulum basariyla tamamlandi!" -ForegroundColor Green
    Write-Host "Kurulum dizini : $InstallDir"
    Write-Host "Kisa yollar    : Masaustu & Baslat Menusu -> 'sqnova PC Kontrol'"
    Write-Host "Sistem tepsisi : Saat yanindaki sqnova simgesinden QR kodu acabilirsiniz."
} finally {
    if (Test-Path $TempRoot) {
        Remove-Item -Path $TempRoot -Recurse -Force -ErrorAction SilentlyContinue
    }
}
