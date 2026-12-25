$ErrorActionPreference = 'Stop'
$historyScript = (Get-Item -LiteralPath (Join-Path $PSScriptRoot 'sync_history.py')).FullName
$pythonw = (Get-Item -LiteralPath (Join-Path $env:USERPROFILE '巴扎精通录\.venv\Scripts\pythonw.exe')).FullName
$account = [Security.Principal.WindowsIdentity]::GetCurrent().Name
$taskName = "BazaarRunMap-History-$env:USERNAME"
$description = 'Update the local Bazaar Run Map history after a run settles.'
$existing = Get-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue
if ($existing -and $existing.Description -ne $description) {
    throw "A different scheduled task already uses $taskName."
}

$action = New-ScheduledTaskAction -Execute $pythonw -Argument ('-X utf8 -B "{0}"' -f $historyScript)
$atLogin = New-ScheduledTaskTrigger -AtLogOn -User $account
$eachMinute = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) -RepetitionInterval (New-TimeSpan -Minutes 1)
$principal = New-ScheduledTaskPrincipal -UserId $account -LogonType Interactive -RunLevel Limited
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -MultipleInstances IgnoreNew
Register-ScheduledTask -TaskName $taskName -Description $description -Action $action -Trigger @($atLogin, $eachMinute) -Principal $principal -Settings $settings -Force | Out-Null
Start-ScheduledTask -TaskName $taskName
Get-ScheduledTask -TaskName $taskName | Select-Object TaskName, State
