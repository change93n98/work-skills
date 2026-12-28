[CmdletBinding()]
param(
    [Parameter(Mandatory=$true)][ValidatePattern('^[a-zA-Z0-9_.-]+$')][string]$Source,
    [ValidateRange(1,24)][int]$Hours=6,
    [string]$Python=(Get-Command pythonw.exe -ErrorAction Stop).Source,
    [switch]$Execute
)
$ErrorActionPreference='Stop'
$entry=(Resolve-Path -LiteralPath (Join-Path $PSScriptRoot 'kb_space.py')).ProviderPath
$exe=(Resolve-Path -LiteralPath $Python).ProviderPath
$name="WorkSkills-SpaceBackup-$Source"
$identity=[System.Security.Principal.WindowsIdentity]::GetCurrent().Name
$argument='-I -B -X utf8 "'+$entry+'" --source '+$Source+' scheduled'
$action=New-ScheduledTaskAction -Execute $exe -Argument $argument -WorkingDirectory $PSScriptRoot
$trigger=New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(5) -RepetitionInterval (New-TimeSpan -Hours $Hours)
$principal=New-ScheduledTaskPrincipal -UserId $identity -LogonType Interactive -RunLevel Limited
$options=New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Hours 2)
$task=Get-ScheduledTask -TaskName $name -ErrorAction SilentlyContinue
if($task) {
    if($task.Actions.Count -ne 1 -or $task.Actions[0].Execute -ne $exe -or $task.Actions[0].Arguments -ne $argument -or $task.Triggers[0].Repetition.Interval -ne "PT$($Hours)H") {
        throw 'Different scheduled task already exists. Inspect it before changing the schedule.'
    }
    Write-Output "$name already registered"
} elseif($Execute) {
    Register-ScheduledTask -TaskName $name -Action $action -Trigger $trigger -Principal $principal -Settings $options -Description 'Incrementally back up a configured private Wiki to a local encrypted vault.' | Select-Object TaskName,State
} else {
    [PSCustomObject]@{TaskName=$name;Program=$exe;Script=$entry;IntervalHours=$Hours;Registered=$false}
}