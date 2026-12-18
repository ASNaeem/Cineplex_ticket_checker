# Control the Star Cineplex ticket checker on this PC. Usually run through cineplex.cmd:
#   cineplex start | stop | restart | status | log [-f] | autostart on|off|status | install | uninstall | run | test | help
param(
    [Parameter(Position = 0)] [string] $Command = 'help',
    [Parameter(ValueFromRemainingArguments = $true)] [string[]] $Rest
)

$ErrorActionPreference = 'Stop'
try { [Console]::OutputEncoding = [System.Text.Encoding]::UTF8 } catch {}

$Root     = Split-Path -Parent $MyInvocation.MyCommand.Path
$TaskName = 'Cineplex Ticket Checker'
$LogFile  = Join-Path $Root 'logs\checker.log'
$Launcher = Join-Path $Root 'run_local.py'

function Get-Task { Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue }

function Get-CheckerProcess {
    Get-CimInstance Win32_Process -Filter "Name like 'python%'" |
        Where-Object { $_.CommandLine -and $_.CommandLine -like '*run_local.py*' }
}

function Get-ProcessTree([int] $ParentId) {
    Get-CimInstance Win32_Process -Filter "ParentProcessId=$ParentId" | ForEach-Object {
        $_
        Get-ProcessTree $_.ProcessId
    }
}

function Find-Python([string] $Exe) {
    $py = Get-Command python -ErrorAction SilentlyContinue
    if (-not $py) { throw 'Python was not found on PATH.' }
    Join-Path (Split-Path $py.Source) $Exe
}

function Write-Info([string] $Text, [string] $Color = 'Gray') { Write-Host $Text -ForegroundColor $Color }

function Show-LogTail([int] $Lines = 8) {
    if (Test-Path $LogFile) {
        Write-Info "--- last $Lines log lines ($LogFile)" DarkGray
        Get-Content $LogFile -Tail $Lines -Encoding UTF8
    }
}

function Wait-ForStart {
    for ($i = 0; $i -lt 20; $i++) {
        if (Get-CheckerProcess) { return $true }
        Start-Sleep -Milliseconds 500
    }
    return $false
}

function Invoke-Install {
    $pythonw = Find-Python 'pythonw.exe'
    if (-not (Test-Path $pythonw)) { throw "pythonw.exe not found next to python ($pythonw)." }
    $user = "$env:USERDOMAIN\$env:USERNAME"
    $action    = New-ScheduledTaskAction -Execute $pythonw -Argument "`"$Launcher`"" -WorkingDirectory $Root
    $trigger   = New-ScheduledTaskTrigger -AtLogOn -User $user
    $settings  = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable `
                    -ExecutionTimeLimit ([TimeSpan]::Zero) -MultipleInstances IgnoreNew `
                    -RestartCount 5 -RestartInterval (New-TimeSpan -Minutes 1)
    $principal = New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive -RunLevel Limited
    Register-ScheduledTask -TaskName $TaskName -Force -Action $action -Trigger $trigger -Settings $settings `
        -Principal $principal -Description "Star Cineplex ticket checker ($Launcher). Logs: $LogFile" | Out-Null
    Write-Info "Installed: the checker will start automatically when you log in." Green
    Write-Info "Start it now with: cineplex start"
}

function Invoke-Start {
    if (Get-CheckerProcess) { Write-Info "Already running." Yellow; return }
    if (Get-Task) {
        Start-ScheduledTask -TaskName $TaskName
    } else {
        # Auto-start is off: start the launcher directly (no window); it runs until 'stop' or log-off.
        Start-Process -FilePath (Find-Python 'pythonw.exe') -ArgumentList "`"$Launcher`"" -WorkingDirectory $Root
    }
    if (Wait-ForStart) {
        Write-Info "Started. Follow it with: cineplex log -f" Green
    } else {
        Write-Info "The task was started but the checker is not running. Check: cineplex log" Red
        exit 1
    }
}

function Invoke-Stop {
    $procs = @(Get-CheckerProcess)
    $tree = @()
    foreach ($p in $procs) { $tree += @(Get-ProcessTree $p.ProcessId) }
    if (Get-Task) { Stop-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue }
    Start-Sleep -Seconds 2
    # Anything still alive: the checker itself (e.g. started by hand) and its browser processes.
    foreach ($p in @($procs + $tree)) {
        Stop-Process -Id $p.ProcessId -Force -ErrorAction SilentlyContinue
    }
    if ($procs.Count -eq 0) { Write-Info "It was not running." Yellow } else { Write-Info "Stopped." Green }
}

function Invoke-Status {
    $task = Get-Task
    $procs = @(Get-CheckerProcess)
    if ($procs.Count -gt 0) {
        $p = $procs[0]
        $started = $p.CreationDate
        $up = (Get-Date) - $started
        Write-Info ("Running  (pid {0}, up {1:%d}d {1:hh}h {1:mm}m, since {2:yyyy-MM-dd HH:mm})" -f $p.ProcessId, $up, $started) Green
        if ($procs.Count -gt 1) { Write-Info "Warning: $($procs.Count) copies are running. Run: cineplex restart" Yellow }
    } else {
        Write-Info "Stopped" Yellow
    }
    if ($task) {
        Write-Info "Auto-start at log-in: on   (task '$TaskName' is $($task.State.ToString().ToLower()))"
    } else {
        Write-Info "Auto-start at log-in: off  (turn on with: cineplex autostart on)"
    }
    if (Test-Path $LogFile) {
        $last = Get-Content $LogFile -Tail 400 -Encoding UTF8 | Where-Object { $_ -match 'Check #' } | Select-Object -Last 1
        if ($last) { Write-Info "Last check: $($last.Trim())" }
    }
    Show-LogTail 6
}

function Invoke-Log {
    if (-not (Test-Path $LogFile)) { Write-Info "No log yet ($LogFile)." Yellow; return }
    $follow = $Rest -contains '-f' -or $Rest -contains '--follow' -or $Rest -contains 'f'
    $lines = 40
    foreach ($r in $Rest) { if ($r -match '^\d+$') { $lines = [int]$r } }
    if ($follow) {
        Write-Info "Following $LogFile (Ctrl+C to stop watching; the checker keeps running)" DarkGray
        Get-Content $LogFile -Tail $lines -Wait -Encoding UTF8
    } else {
        Get-Content $LogFile -Tail $lines -Encoding UTF8
    }
}

function Invoke-Run {
    if (Get-CheckerProcess) {
        Write-Info "The background checker is running; stop it first (cineplex stop) so two copies do not answer the bot." Yellow
        exit 1
    }
    Write-Info "Running in this window (Ctrl+C to stop)..." DarkGray
    Push-Location $Root
    try { & (Find-Python 'python.exe') -X utf8 checker.py } finally { Pop-Location }
}

function Invoke-Test {
    Push-Location $Root
    try { & (Find-Python 'python.exe') -X utf8 -m unittest discover -s tests @Rest } finally { Pop-Location }
    exit $LASTEXITCODE
}

function Show-Help {
    @"
Star Cineplex ticket checker

  cineplex start              start it in the background
  cineplex stop               stop it
  cineplex restart            stop, then start (use after changing the code or .env)
  cineplex status             running or not, auto-start, last check, recent log
  cineplex log [N]            show the last N log lines (default 40)
  cineplex log -f             follow the log live (Ctrl+C stops watching, not the checker)
  cineplex autostart on       start automatically whenever you log in to Windows
  cineplex autostart off      don't start at log-in any more
  cineplex autostart          show whether auto-start is on
  cineplex install            same as 'autostart on'
  cineplex uninstall          stop it and turn auto-start off
  cineplex run                run in this window instead, for debugging
  cineplex test               run the offline tests

Targets can also be changed from Telegram: /watch, /dates, /branches, /pause, /resume, /status.
"@ | Write-Host
}

switch ($Command.ToLower()) {
    'start'     { Invoke-Start }
    'stop'      { Invoke-Stop }
    'restart'   { Invoke-Stop; Start-Sleep -Seconds 1; Invoke-Start }
    'status'    { Invoke-Status }
    'log'       { Invoke-Log }
    'logs'      { Invoke-Log }
    'install'   { Invoke-Install }
    'uninstall' { Invoke-Stop; if (Get-Task) { Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false }; Write-Info "Auto-start removed." Green }
    'autostart' {
        $what = 'status'
        if ($Rest) { $what = $Rest[0].ToLower() }
        switch ($what) {
            'on'     { Invoke-Install }
            'off'    { if (Get-Task) { Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false }
                       Write-Info "Auto-start at log-in is off. (If it is running now, it keeps running until 'cineplex stop' or log-off.)" Green }
            default  { if (Get-Task) { Write-Info "Auto-start at log-in: on" Green } else { Write-Info "Auto-start at log-in: off (turn on with: cineplex autostart on)" Yellow } }
        }
    }
    'run'       { Invoke-Run }
    'test'      { Invoke-Test }
    { $_ -in 'help', '-h', '--help', '/?' } { Show-Help }
    default     { Write-Info "Unknown command: $Command" Red; Show-Help; exit 1 }
}
