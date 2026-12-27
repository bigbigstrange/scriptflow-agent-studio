param(
    [switch]$HotReload,
    [switch]$Rebuild,
    [switch]$Lan,
    [int]$BackendPort = 8010,
    [int]$FrontendPort = 3090
)

$ErrorActionPreference = 'Stop'
$RepoRoot = Split-Path -Parent $PSScriptRoot
$RepoLeaf = Split-Path -Leaf $RepoRoot

# 安全红线：严禁在生产目录或生产端口(8000/3088)运行开发脚本
if ($RepoLeaf -eq 'code') {
    throw "Refusing to run start_dev.ps1 inside production directory '$RepoRoot'. Use code-dev instead."
}
if ($BackendPort -eq 8000 -or $FrontendPort -eq 3088) {
    throw "Refusing to use production ports (8000/3088). Dev ports must stay isolated (default 8010/3090)."
}

$webRoot = Join-Path $RepoRoot 'web'
$logRoot = Join-Path $RepoRoot '.local_data\logs'
$null = New-Item -ItemType Directory -Path $logRoot -Force

# 仅停止本开发环境的旧进程（绝不触碰生产 8000 / 3088）
$stopScript = Join-Path $PSScriptRoot 'stop_dev.ps1'
if (Test-Path -LiteralPath $stopScript) {
    & $stopScript -BackendPort $BackendPort -FrontendPort $FrontendPort -Quiet
}

$python = Join-Path $RepoRoot '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $python)) {
    throw "Dev Python venv not found at '$python'. Run 'uv pip install -e .[dev]' in code-dev first."
}
$node = (Get-Command node.exe -CommandType Application | Select-Object -First 1).Source
if (-not $node) {
    throw "node.exe not found in PATH."
}

$bindHost = if ($Lan) { '0.0.0.0' } else { '127.0.0.1' }
$apiOrigin = "http://127.0.0.1:$BackendPort"

$backendArgs = if ($HotReload) {
    "-m uvicorn app.server:app --host 127.0.0.1 --port $BackendPort --reload"
} else {
    "-m uvicorn app.server:app --host 127.0.0.1 --port $BackendPort --no-access-log"
}

$backendOut = Join-Path $logRoot 'dev_backend.log'
$backendErr = Join-Path $logRoot 'dev_backend.err.log'
$frontendOut = Join-Path $logRoot 'dev_frontend.log'
$frontendErr = Join-Path $logRoot 'dev_frontend.err.log'

# 启动独立开发环境后端 (WorkingDirectory 固定在 code-dev，确保 .local_data 与 .env 完全隔离)
$env:APP_ENV = 'dev'
$env:SCRIPTGEN_API_ORIGIN = $apiOrigin
Start-Process -FilePath $python `
    -ArgumentList $backendArgs `
    -WorkingDirectory $RepoRoot `
    -WindowStyle Hidden `
    -RedirectStandardOutput $backendOut `
    -RedirectStandardError $backendErr

if ($HotReload) {
    $nextCli = Join-Path $webRoot 'node_modules\next\dist\bin\next'
    if (-not (Test-Path -LiteralPath $nextCli)) {
        throw "Next.js CLI not found at '$nextCli'. Run 'npm ci' in code-dev/web first."
    }
    $env:PORT = "$FrontendPort"
    $env:HOST = $bindHost
    $env:SCRIPTGEN_API_ORIGIN = $apiOrigin
    Start-Process -FilePath $node `
        -ArgumentList "`"$nextCli`" dev --port $FrontendPort --hostname $bindHost" `
        -WorkingDirectory $webRoot `
        -WindowStyle Hidden `
        -RedirectStandardOutput $frontendOut `
        -RedirectStandardError $frontendErr
} else {
    $nextBuildDir = Join-Path $webRoot '.next'
    if ($Rebuild -or -not (Test-Path -LiteralPath $nextBuildDir -PathType Container)) {
        Write-Host 'Building code-dev frontend (.next)...'
        Push-Location -LiteralPath $webRoot
        try {
            $env:SCRIPTGEN_API_ORIGIN = $apiOrigin
            & npm.cmd run build
            if ($LASTEXITCODE -ne 0) { throw "Dev frontend build failed (exit $LASTEXITCODE)." }
        } finally {
            Pop-Location
        }
    }
    $env:PORT = "$FrontendPort"
    $env:HOST = $bindHost
    $env:SCRIPTGEN_API_ORIGIN = $apiOrigin
    Start-Process -FilePath $node `
        -ArgumentList 'server.mjs' `
        -WorkingDirectory $webRoot `
        -WindowStyle Hidden `
        -RedirectStandardOutput $frontendOut `
        -RedirectStandardError $frontendErr
}

# 等待服务就绪（最多 20 秒）
$deadline = (Get-Date).AddSeconds(20)
$backendReady = $false
$frontendReady = $false
while ((Get-Date) -lt $deadline) {
    if (-not $backendReady) {
        $backendReady = [bool](Get-NetTCPConnection -LocalPort $BackendPort -State Listen -ErrorAction SilentlyContinue)
    }
    if (-not $frontendReady) {
        $frontendReady = [bool](Get-NetTCPConnection -LocalPort $FrontendPort -State Listen -ErrorAction SilentlyContinue)
    }
    if ($backendReady -and $frontendReady) { break }
    Start-Sleep -Milliseconds 500
}

$modeLabel = if ($HotReload) { 'HotReload (next dev + uvicorn --reload)' } else { 'Preview (built server.mjs + uvicorn)' }
Write-Host "=================================================="
Write-Host "DEV Environment Started [$modeLabel]"
Write-Host "Workspace   : $RepoRoot"
Write-Host "Data Dir    : $(Join-Path $RepoRoot '.local_data')"
Write-Host "Backend API : http://127.0.0.1:$BackendPort (Ready: $backendReady)"
Write-Host "Frontend UI : http://127.0.0.1:$FrontendPort (Ready: $frontendReady)"
if ($Lan) {
    $lanAddress = Get-NetIPAddress -AddressFamily IPv4 -AddressState Preferred |
        Where-Object { -not $_.SkipAsSource -and $_.IPAddress -notmatch '^(127\.|169\.254\.|198\.18\.|172\.(1[6-9]|2[0-9]|3[01])\.)' } |
        Sort-Object @{Expression = { if ($_.IPAddress -match '^(192\.168\.|10\.)') { 0 } else { 1 } }}, InterfaceMetric |
        Select-Object -First 1 -ExpandProperty IPAddress
    if ($lanAddress) {
        Write-Host "LAN Preview : http://$($lanAddress):$FrontendPort"
    }
}
Write-Host "Production  : UNTOUCHED (ports 3088 / 8000)"
Write-Host "=================================================="

if (-not ($backendReady -and $frontendReady)) {
    Write-Warning "One or more dev services did not finish starting within 20s. Check logs in $logRoot"
    exit 1
}
