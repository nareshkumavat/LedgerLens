#Requires -Version 5.1
<#
.SYNOPSIS
Safely reset only the isolated LedgerLens demo data directory.
Requires the explicit -ConfirmDemoReset switch.
#>
param(
    [switch]$ConfirmDemoReset,
    [string]$DataDir = ""
)

$ErrorActionPreference = "Stop"
$ProjectRoot = Split-Path -Parent $PSScriptRoot
$PythonExe = Join-Path $ProjectRoot ".venv-backend\Scripts\python.exe"
$DemoScript = Join-Path $ProjectRoot "backend\demo_env.py"

if (-not (Test-Path -LiteralPath $PythonExe)) {
    Write-Error "Backend virtual environment not found at $PythonExe. Follow README.md Windows setup instructions first."
    exit 1
}

$CliArgs = @($DemoScript, "reset")
if ($ConfirmDemoReset) {
    $CliArgs += "--confirm-demo-reset"
}
if ($DataDir -ne "") {
    $CliArgs += @("--data-dir", $DataDir)
}

Push-Location $ProjectRoot
try {
    & $PythonExe @CliArgs
    exit $LASTEXITCODE
}
finally {
    Pop-Location
}
