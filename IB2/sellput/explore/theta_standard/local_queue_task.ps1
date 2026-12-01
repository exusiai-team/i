# 在下载机上注册计划任务 ThetaQueue（SYSTEM、开机自启、不限运行时长、已在跑就不重复起），并立即启动一次。
# 用法（管理员）：powershell -NoProfile -ExecutionPolicy Bypass -File local_queue_task.ps1
$cmd = Join-Path $PSScriptRoot 'local_queue.cmd'
$action = New-ScheduledTaskAction -Execute 'cmd.exe' -Argument "/c `"$cmd`""
$trigger = New-ScheduledTaskTrigger -AtStartup
$settings = New-ScheduledTaskSettingsSet -ExecutionTimeLimit ([TimeSpan]::Zero) -MultipleInstances IgnoreNew `
    -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable `
    -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 5)
$principal = New-ScheduledTaskPrincipal -UserId 'SYSTEM' -LogonType ServiceAccount -RunLevel Highest
Register-ScheduledTask -TaskName 'ThetaQueue' -Action $action -Trigger $trigger -Settings $settings -Principal $principal -Force | Out-Null
Start-ScheduledTask -TaskName 'ThetaQueue'
Get-ScheduledTask -TaskName 'ThetaQueue' | Select-Object TaskName, State
