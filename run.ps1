<#
.SYNOPSIS
    Convenience launcher for fb-list-optout CLI on Windows.
.EXAMPLE
    .\run.ps1 launch
    .\run.ps1 probe
    .\run.ps1 scan
    .\run.ps1 apply --dry-run --limit 5
    .\run.ps1 apply --limit 20
    .\run.ps1 status
#>
param(
    [Parameter(ValueFromRemainingArguments = $true)]
    [string[]]$CliArgs
)

$ErrorActionPreference = "Stop"
$RepoRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
$VenvPython = Join-Path $RepoRoot ".venv\Scripts\python.exe"

if (-not (Test-Path $VenvPython)) {
    Write-Host "Creating virtual environment in $RepoRoot\.venv ..." -ForegroundColor Cyan
    python -m venv (Join-Path $RepoRoot ".venv")
    & $VenvPython -m pip install --upgrade pip
    & $VenvPython -m pip install -e $RepoRoot
}

Push-Location $RepoRoot
try {
    & $VenvPython -m fb_list_optout @CliArgs
    exit $LASTEXITCODE
}
finally {
    Pop-Location
}
