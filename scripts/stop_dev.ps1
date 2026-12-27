param(
    [int]$BackendPort = 8010,
    [int]$FrontendPort = 3090,
    [switch]$Quiet
)

$ErrorActionPreference = 'Stop'

# 安全红线：严禁停止生产端口 8000 / 3088
if ($BackendPort -eq 8000 -or $FrontendPort -eq 3088) {
    throw "Refusing to stop production ports (8000/3088) from stop_dev.ps1."
}

$listeners = @(Get-NetTCPConnection -LocalPort $BackendPort,$FrontendPort -State Listen -ErrorAction SilentlyContinue)
if ($listeners.Count -eq 0) {
    if (-not $Quiet) {
        Write-Host "Dev services are already stopped. No listeners on ports $BackendPort or $FrontendPort."
    }
    return
}

$stoppedPids = @{}
foreach ($listener in $listeners) {
    $port = $listener.LocalPort
    $ownerPid = $listener.OwningProcess
    if ($stoppedPids.ContainsKey($ownerPid)) { continue }

    $owner = Get-Process -Id $ownerPid -ErrorAction SilentlyContinue
    if (-not $owner) { continue }

    $expectedName = if ($port -eq $BackendPort) { 'python' } else { 'node' }
    if ($owner.ProcessName -ne $expectedName) {
        Write-Warning "Skipped $($owner.ProcessName) on port $port (PID $ownerPid)."
        continue
    }

    $commandLine = (Get-CimInstance Win32_Process -Filter "ProcessId = $ownerPid").CommandLine
    $servicePattern = if ($expectedName -eq 'python') {
        '\buvicorn\s+app\.server:app\b'
    } else {
        '([\\/]next[\\/]dist[\\/]bin[\\/]next"?\s+(dev|start)\b|\bserver\.mjs\b)'
    }
    if (-not $commandLine -or $commandLine -notmatch $servicePattern) {
        Write-Warning "Skipped unidentified process on port $port (PID $ownerPid)."
        continue
    }

    Stop-Process -InputObject $owner -Force
    $owner.WaitForExit()
    $stoppedPids[$ownerPid] = $true
    if (-not $Quiet) {
        Write-Host "Stopped DEV service on port $port (PID $ownerPid)."
    }
}
