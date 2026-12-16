$ErrorActionPreference = 'Stop'
$RepoRoot = Split-Path -Parent $PSScriptRoot
$webRoot = Join-Path $RepoRoot 'web'
$logRoot = Join-Path $RepoRoot '.local_data\logs'
$null = New-Item -ItemType Directory -Path $logRoot -Force

$listeners = @(Get-NetTCPConnection -LocalPort 8000,3088 -State Listen -ErrorAction SilentlyContinue)
foreach ($listener in $listeners) {
    $owner = Get-Process -Id $listener.OwningProcess -ErrorAction SilentlyContinue
    if (-not $owner) { continue }

    $expectedName = if ($listener.LocalPort -eq 8000) { 'python' } else { 'node' }
    if ($owner.ProcessName -ne $expectedName) {
        throw "Port $($listener.LocalPort) is in use by $($owner.ProcessName) (PID $($owner.Id))."
    }
    $commandLine = (Get-CimInstance Win32_Process -Filter "ProcessId = $($owner.Id)").CommandLine
    $servicePattern = if ($expectedName -eq 'python') { '\buvicorn\s+app\.server:app\b' } else { '[\\/]next[\\/]dist[\\/]bin[\\/]next"?\s+start\b' }
    if ($commandLine -notmatch $servicePattern -or -not $commandLine) {
        throw "Could not identify the service on port $($listener.LocalPort) (PID $($owner.Id))."
    }
    Stop-Process -InputObject $owner -Force
    $owner.WaitForExit()
}

if (-not (Test-Path -LiteralPath (Join-Path $webRoot '.next') -PathType Container)) {
    Push-Location -LiteralPath $webRoot
    try {
        & npm.cmd run build
        if ($LASTEXITCODE -ne 0) { throw "Frontend build failed (exit $LASTEXITCODE)." }
    } finally {
        Pop-Location
    }
}

$python = Join-Path $RepoRoot '.venv\Scripts\python.exe'
$node = (Get-Command node.exe -CommandType Application | Select-Object -First 1).Source
Start-Process -FilePath $python -ArgumentList '-m uvicorn app.server:app --host 127.0.0.1 --port 8000 --no-access-log' -WorkingDirectory $RepoRoot -WindowStyle Hidden -RedirectStandardOutput (Join-Path $logRoot 'backend.log') -RedirectStandardError (Join-Path $logRoot 'backend.err.log')
Start-Process -FilePath $node -ArgumentList 'node_modules\next\dist\bin\next start -H 0.0.0.0 -p 3088' -WorkingDirectory $webRoot -WindowStyle Hidden -RedirectStandardOutput (Join-Path $logRoot 'frontend.log') -RedirectStandardError (Join-Path $logRoot 'frontend.err.log')

Write-Host 'Local URL: http://localhost:3088'
$lanAddress = Get-NetIPAddress -AddressFamily IPv4 -AddressState Preferred |
    Where-Object { -not $_.SkipAsSource -and $_.IPAddress -notmatch '^(127\.|169\.254\.|198\.18\.|172\.(1[6-9]|2[0-9]|3[01])\.)' } |
    Sort-Object @{Expression = { if ($_.IPAddress -match '^(192\.168\.|10\.)') { 0 } else { 1 } }}, InterfaceMetric |
    Select-Object -First 1 -ExpandProperty IPAddress
if ($lanAddress) {
    Write-Host "LAN URL: http://$($lanAddress):3088"
} else {
    Write-Warning 'No LAN IPv4 address was found.'
}
