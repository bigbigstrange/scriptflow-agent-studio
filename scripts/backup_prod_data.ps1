$ErrorActionPreference = 'Stop'
$DevRoot = Split-Path -Parent $PSScriptRoot
$ParentRoot = Split-Path -Parent $DevRoot
$ProdDataDir = Join-Path $ParentRoot 'code\.local_data'
$BackupRoot = Join-Path $ParentRoot 'code_data_backups'

if (-not (Test-Path -LiteralPath $ProdDataDir -PathType Container)) {
    throw "Production data directory not found: $ProdDataDir"
}

$timestamp = Get-Date -Format 'yyyyMMdd_HHmmss'
$targetDir = Join-Path $BackupRoot "local_data_$timestamp"
$null = New-Item -ItemType Directory -Path $targetDir -Force

Copy-Item -Path (Join-Path $ProdDataDir '*') -Destination $targetDir -Recurse -Force
Write-Host "Production .local_data backed up safely to: $targetDir"
