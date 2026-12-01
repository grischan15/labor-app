# Builds the packaged program: <Ziel>\Labor-App\Labor-App.exe (one folder, no console window).
# Usage (from apps/labor-app): powershell -File packaging\bauen.ps1 -Ziel C:\Temp\labor_build
# Own icon: add -Icon C:\path\program.ico (default: packaging\labor-app.ico)
param([Parameter(Mandatory = $true)][string]$Ziel, [string]$Icon = "")
$ErrorActionPreference = "Stop"
$app = Split-Path -Parent $PSScriptRoot
$uv = Join-Path $env:APPDATA "Python\Python312\Scripts\uv.exe"
if (-not (Test-Path $uv)) { $uv = "uv" }
$arbeit = Join-Path $Ziel "_pyinstaller"
if ($Icon -and -not (Test-Path $Icon)) { throw "Icon fehlt: $Icon" }
$env:LABOR_ICON = if ($Icon) { (Resolve-Path $Icon).Path } else { "" }
Push-Location (Join-Path $app "packaging")
try {
    & $uv run --directory $app pyinstaller --noconfirm --clean `
        --distpath $Ziel --workpath $arbeit (Join-Path $app "packaging\labor_app.spec")
    if ($LASTEXITCODE -ne 0) { throw "PyInstaller ist fehlgeschlagen (Exit $LASTEXITCODE)." }
} finally {
    Pop-Location
    $env:LABOR_ICON = ""
}
$exe = Join-Path $Ziel "Labor-App\Labor-App.exe"
if (-not (Test-Path $exe)) { throw "Labor-App.exe fehlt nach dem Bau." }
Write-Output "Fertig: $exe"
