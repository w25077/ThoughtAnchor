param(
    [ValidateSet("status","set","migrate")]
    [string]$Action = "status",
    [string]$Time = "",
    [string]$Enabled = "",
    [string]$ExePath = "",
    [string]$ExeArgs = "",
    [string]$WorkDir = ""
)
$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"
$WarningPreference = "SilentlyContinue"
try {
    $utf8NoBom = New-Object System.Text.UTF8Encoding($false)
    [Console]::OutputEncoding = $utf8NoBom
    $OutputEncoding = $utf8NoBom
} catch { }

$projectRoot = Split-Path -Parent $PSScriptRoot
$taskName = "ThoughtAnchor-Daily"
$legacyTaskName = "ThoughtRecorder-Daily"

function Get-TaskStatus {
    $task = Get-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue
    if (-not $task) {
        return @{
            exists = $false
            task_name = $taskName
            enabled = $false
            state = "missing"
            time = ""
            next_run = ""
            last_run = ""
            last_result = $null
            action_execute = ""
            action_arguments = ""
        }
    }
    $info = Get-ScheduledTaskInfo -TaskName $taskName -ErrorAction SilentlyContinue
    $time = ""
    try {
        $trigger = $task.Triggers | Select-Object -First 1
        if ($trigger -and $trigger.StartBoundary) {
            $time = ([datetime]$trigger.StartBoundary).ToString("HH:mm")
        }
    } catch { }
    $nextRun = ""
    if ($info -and $info.NextRunTime) {
        try { $nextRun = ([datetime]$info.NextRunTime).ToString("yyyy-MM-ddTHH:mm:ss") } catch { }
    }
    $lastRun = ""
    if ($info -and $info.LastRunTime) {
        try { $lastRun = ([datetime]$info.LastRunTime).ToString("yyyy-MM-ddTHH:mm:ss") } catch { }
    }
    $state = [string]$task.State
    $lastResult = $null
    if ($info) { $lastResult = [int]$info.LastTaskResult }
    $exec = ""
    $arguments = ""
    try {
        $act = $task.Actions | Select-Object -First 1
        if ($act) {
            $exec = [string]$act.Execute
            $arguments = [string]$act.Arguments
        }
    } catch { }
    return @{
        exists = $true
        task_name = $taskName
        enabled = ($state -ne "Disabled")
        state = $state
        time = $time
        next_run = $nextRun
        last_run = $lastRun
        last_result = $lastResult
        action_execute = $exec
        action_arguments = $arguments
    }
}

function Remove-LegacyTask {
    $legacy = Get-ScheduledTask -TaskName $legacyTaskName -ErrorAction SilentlyContinue
    if ($legacy) {
        try {
            Unregister-ScheduledTask -TaskName $legacyTaskName -Confirm:$false -ErrorAction Stop | Out-Null
        } catch { }
    }
}

function Register-DailyTask {
    param(
        [string]$AtTime,
        [string]$Execute,
        [string]$Arguments,
        [string]$Directory,
        [bool]$Enable
    )
    if (-not $Directory) { $Directory = Split-Path -Parent $Execute }
    $actionObj = New-ScheduledTaskAction -Execute $Execute -Argument $Arguments -WorkingDirectory $Directory
    $triggerObj = New-ScheduledTaskTrigger -Daily -At $AtTime
    $settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Hours 1)
    $principal = New-ScheduledTaskPrincipal -UserId "$env:USERDOMAIN\$env:USERNAME" -LogonType Interactive -RunLevel Limited
    Register-ScheduledTask -TaskName $taskName -Action $actionObj -Trigger $triggerObj -Settings $settings -Principal $principal -Description "Daily ThoughtAnchor capture (local plaintext)" -Force | Out-Null
    if (-not $Enable) {
        Disable-ScheduledTask -TaskName $taskName | Out-Null
    }
}

function Migrate-LegacyTask {
    $legacy = Get-ScheduledTask -TaskName $legacyTaskName -ErrorAction SilentlyContinue
    if (-not $legacy) { return }
    $current = Get-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue
    if ($current) {
        Remove-LegacyTask
        return
    }
    try {
        $trigger = $legacy.Triggers | Select-Object -First 1
        $legacyTime = ""
        if ($trigger -and $trigger.StartBoundary) {
            try { $legacyTime = ([datetime]$trigger.StartBoundary).ToString("HH:mm") } catch { }
        }
        if (-not $legacyTime) {
            if ($Time) { $legacyTime = $Time } else { $legacyTime = "23:30" }
        }
        $act = $legacy.Actions | Select-Object -First 1
        if ($ExePath) {
            $execute = $ExePath
            $arguments = $ExeArgs
        } elseif ($act) {
            $execute = [string]$act.Execute
            $arguments = [string]$act.Arguments
        } else {
            return
        }
        if (-not $execute) { return }
        if (-not $arguments) { $arguments = "--scheduled-capture" }
        $directory = $WorkDir
        if (-not $directory -and $act) { $directory = [string]$act.WorkingDirectory }
        if (-not $directory) { $directory = Split-Path -Parent $execute }
        Register-DailyTask -AtTime $legacyTime -Execute $execute -Arguments $arguments -Directory $directory -Enable ($legacy.State -ne "Disabled")
        Remove-LegacyTask
    } catch { }
}

if ($Action -eq "migrate") {
    Migrate-LegacyTask
    (Get-TaskStatus) | ConvertTo-Json -Compress
    exit 0
}

if ($Action -eq "status") {
    (Get-TaskStatus) | ConvertTo-Json -Compress
    exit 0
}

if ($Action -eq "set") {
    if ($Time -and ($Time -notmatch '^([01]\d|2[0-3]):[0-5]\d$')) {
        throw "Invalid time format, expected HH:mm"
    }
    $wantEnabled = -not ($Enabled -eq "false" -or $Enabled -eq "0")

    $task = Get-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue
    if (-not $task) {
        if (-not $wantEnabled) {
            Remove-LegacyTask
            (Get-TaskStatus) | ConvertTo-Json -Compress
            exit 0
        }
        if (-not $ExePath) {
            $pythonExe = (Get-Command python.exe -ErrorAction SilentlyContinue).Source
            if (-not $pythonExe) {
                $pythonExe = Join-Path $env:LOCALAPPDATA "Programs\Python\Python313\python.exe"
            }
            if (-not (Test-Path $pythonExe)) { throw "python.exe not found" }
            $pythonw = Join-Path (Split-Path -Parent $pythonExe) "pythonw.exe"
            if (-not (Test-Path $pythonw)) { $pythonw = $pythonExe }
            $runScript = Join-Path $projectRoot "run.py"
            $ExePath = $pythonw
            $ExeArgs = "`"$runScript`" --scheduled"
            if (-not $WorkDir) { $WorkDir = $projectRoot }
        }
        if (-not $Time) { $Time = "23:30" }
        if (-not $ExeArgs) { $ExeArgs = "--scheduled-capture" }
        if (-not $WorkDir) { $WorkDir = Split-Path -Parent $ExePath }
        Register-DailyTask -AtTime $Time -Execute $ExePath -Arguments $ExeArgs -Directory $WorkDir -Enable $wantEnabled
        Remove-LegacyTask
    } else {
        $setParams = @{ TaskName = $taskName }
        if ($ExePath) {
            if (-not $WorkDir) { $WorkDir = Split-Path -Parent $ExePath }
            if (-not $ExeArgs) { $ExeArgs = "--scheduled-capture" }
            $setParams["Action"] = New-ScheduledTaskAction -Execute $ExePath -Argument $ExeArgs -WorkingDirectory $WorkDir
        }
        if ($Time) {
            $setParams["Trigger"] = New-ScheduledTaskTrigger -Daily -At $Time
        }
        if ($setParams.Count -gt 1) {
            Set-ScheduledTask @setParams | Out-Null
        }
        if ($wantEnabled) {
            Enable-ScheduledTask -TaskName $taskName | Out-Null
        } else {
            Disable-ScheduledTask -TaskName $taskName | Out-Null
        }
        Remove-LegacyTask
    }
    (Get-TaskStatus) | ConvertTo-Json -Compress
    exit 0
}
