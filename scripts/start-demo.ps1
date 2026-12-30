#Requires -Version 5.1
<#
.SYNOPSIS
Start LedgerLens in isolated exhibition demo mode on 127.0.0.1 only.
#>
param(
    [int]$Port = 8000,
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

$CliArgs = @($DemoScript, "start", "--port", "$Port")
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
