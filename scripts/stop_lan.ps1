$ErrorActionPreference = 'Stop'
$listeners = @(Get-NetTCPConnection -LocalPort 8000,3088 -State Listen -ErrorAction SilentlyContinue)
if ($listeners.Count -eq 0) {
    Write-Host 'The LAN services are already stopped. No listeners on ports 8000 or 3088.'
    return
}

foreach ($listener in $listeners) {
    $port = $listener.LocalPort
    $owner = Get-Process -Id $listener.OwningProcess -ErrorAction SilentlyContinue
    if (-not $owner) { continue }

    $expectedName = if ($port -eq 8000) { 'python' } else { 'node' }
    if ($owner.ProcessName -ne $expectedName) {
        Write-Warning "Skipped $($owner.ProcessName) on port $port (PID $($owner.Id))."
        continue
    }
    $commandLine = (Get-CimInstance Win32_Process -Filter "ProcessId = $($owner.Id)").CommandLine
    $servicePattern = if ($expectedName -eq 'python') { '\buvicorn\s+app\.server:app\b' } else { '([\\/]next[\\/]dist[\\/]bin[\\/]next"?\s+start\b|\bserver\.mjs\b)' }
    if ($commandLine -notmatch $servicePattern -or -not $commandLine) {
        Write-Warning "Skipped unidentified service on port $port (PID $($owner.Id))."
        continue
    }
    Stop-Process -InputObject $owner -Force
    $owner.WaitForExit()
    Write-Host "Stopped service on port $port (PID $($owner.Id))."
}
