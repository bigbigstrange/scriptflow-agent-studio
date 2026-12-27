param(
    [switch]$IncludeHistory
)

$ErrorActionPreference = 'Stop'
$DevRoot = Split-Path -Parent $PSScriptRoot
$ParentRoot = Split-Path -Parent $DevRoot
$ProdDataDir = Join-Path $ParentRoot 'code\.local_data'
$DevDataDir = Join-Path $DevRoot '.local_data'

if (-not (Test-Path -LiteralPath $ProdDataDir -PathType Container)) {
    throw "Production data directory not found: $ProdDataDir"
}
$null = New-Item -ItemType Directory -Path $DevDataDir -Force

# 仅做“生产 -> 开发”单向只读拷贝，绝不反向写入生产目录
$filesToCopy = @('member_accounts.json', 'dynamic_rules.json')
if ($IncludeHistory) {
    $filesToCopy += 'history_scripts.json'
}

foreach ($fileName in $filesToCopy) {
    $src = Join-Path $ProdDataDir $fileName
    $dst = Join-Path $DevDataDir $fileName
    if (Test-Path -LiteralPath $src -PathType Leaf) {
        Copy-Item -LiteralPath $src -Destination $dst -Force
        Write-Host "Copied snapshot (read-only): $fileName -> code-dev/.local_data/"
    } else {
        Write-Warning "Skipped missing file in prod: $fileName"
    }
}

Write-Host "Done. audit_logs.json and rule_proposals.json stay isolated in code-dev."
