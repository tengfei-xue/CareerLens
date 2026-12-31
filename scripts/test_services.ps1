# Start the isolated PostgreSQL and Redis instances used by the backend tests.
#
# The test suite refuses to touch the shared runtime database/Redis. This script
# only manages the dedicated local instances:
#   PostgreSQL 127.0.0.1:54341  (.local/pg-test-54341/data)
#   Redis      127.0.0.1:6390   (ephemeral, no persistence)
#
# Usage (from the repository root):
#   powershell -NoProfile -ExecutionPolicy Bypass -File scripts/test_services.ps1
#   ... -File scripts/test_services.ps1 -Install    # also start at every logon
#   ... -File scripts/test_services.ps1 -Uninstall  # remove the logon task
#
# Binary lookup order: -PgCtl / -RedisServer, then CR_PG_BIN (directory) /
# CR_REDIS_SERVER (file), then PATH. -Install records the resolved absolute
# paths in the logon task so it does not depend on the logon PATH.

param(
    [string]$PgCtl = "",
    [string]$RedisServer = "",
    [switch]$Install,
    [switch]$Uninstall
)

$ErrorActionPreference = "Stop"

$root = Split-Path -Parent $PSScriptRoot
$pgData = Join-Path $root ".local\pg-test-54341\data"
$pgLog = Join-Path $root ".local\pg-test-54341\server.log"
$pgPort = 54341
$redisPort = 6390
$taskName = "CR-TestServices"

if ($Uninstall) {
    Unregister-ScheduledTask -TaskName $taskName -Confirm:$false -ErrorAction SilentlyContinue
    Write-Output "logon task $taskName removed (running services were left untouched)"
    return
}

function Test-Port([int]$Port) {
    $client = [System.Net.Sockets.TcpClient]::new()
    try {
        return $client.ConnectAsync("127.0.0.1", $Port).Wait(800) -and $client.Connected
    } catch {
        return $false
    } finally {
        $client.Dispose()
    }
}

function Resolve-Binary([string]$Explicit, [string]$FromEnv, [string]$Name) {
    foreach ($candidate in @($Explicit, $FromEnv)) {
        if ($candidate -and (Test-Path $candidate -PathType Leaf)) {
            return (Resolve-Path $candidate).Path
        }
    }
    $command = Get-Command $Name -ErrorAction SilentlyContinue
    if ($null -ne $command) {
        return $command.Source
    }
    return $null
}

$pgCtlFromEnv = if ($env:CR_PG_BIN) { Join-Path $env:CR_PG_BIN "pg_ctl.exe" } else { "" }
$pgCtlPath = Resolve-Binary $PgCtl $pgCtlFromEnv "pg_ctl"
if ($null -eq $pgCtlPath) {
    throw "pg_ctl was not found; pass -PgCtl, set CR_PG_BIN to the PostgreSQL bin directory, or add it to PATH."
}
if (-not (Test-Path $pgData)) {
    throw "Missing test cluster data directory: $pgData"
}

$redisPath = Resolve-Binary $RedisServer $env:CR_REDIS_SERVER "redis-server"
if ($null -eq $redisPath) {
    throw "redis-server was not found; pass -RedisServer, set CR_REDIS_SERVER, or add it to PATH."
}

if ($Install) {
    $arguments = "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$PSCommandPath`" " +
        "-PgCtl `"$pgCtlPath`" -RedisServer `"$redisPath`""
    $action = New-ScheduledTaskAction -Execute "powershell.exe" -Argument $arguments -WorkingDirectory $root
    $trigger = New-ScheduledTaskTrigger -AtLogOn -User "$env:USERDOMAIN\$env:USERNAME"
    $settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
        -ExecutionTimeLimit (New-TimeSpan -Minutes 5)
    Register-ScheduledTask -TaskName $taskName -Action $action -Trigger $trigger -Settings $settings `
        -Description "Start the isolated CR test PostgreSQL (54341) and Redis (6390) at logon" -Force | Out-Null
    Write-Output "logon task $taskName registered for $env:USERNAME"
}

if (Test-Port $pgPort) {
    Write-Output "postgresql already listening on 127.0.0.1:$pgPort"
} else {
    & $pgCtlPath -D $pgData -l $pgLog -o "-p $pgPort" -w start | Out-Null
    if ($LASTEXITCODE -ne 0) {
        throw "pg_ctl start failed; see $pgLog"
    }
    Write-Output "postgresql started on 127.0.0.1:$pgPort"
}

if (Test-Port $redisPort) {
    Write-Output "redis already listening on 127.0.0.1:$redisPort"
} else {
    Start-Process -FilePath $redisPath `
        -ArgumentList "--port", "$redisPort", "--bind", "127.0.0.1", "--save", '""', "--appendonly", "no" `
        -WindowStyle Hidden
    Write-Output "redis started on 127.0.0.1:$redisPort"
}

Write-Output ""
Write-Output "Export these for pytest:"
Write-Output "  CR_DB_TEST_ADMIN_URL=postgresql://postgres@127.0.0.1:$pgPort/postgres"
Write-Output "  CR_DB_TEST_EXPECTED_DATA_DIR=$($pgData -replace '\\','/')"
Write-Output "  CR_AUTH_TEST_REDIS_URL=redis://127.0.0.1:$redisPort/0"
Write-Output "  CR_REDIS_URL=redis://127.0.0.1:$redisPort/15"
Write-Output "  CR_DB_TEST_APP_PASSWORD=<value from .local/test-db.env>"
