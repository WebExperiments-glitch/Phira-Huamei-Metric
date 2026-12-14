# 注册 P.H.M. 档案库为 Windows 计划任务（开机自启，不依赖 WorkBuddy 会话）
# 用法：右键「用 PowerShell 运行」，或 powershell -File install-task.ps1
# 卸载：Unregister-ScheduledTask -TaskName "PHM-Archive-Daemon" -Confirm:$false

$taskName = "PHM-Archive-Daemon"
$cmd = "D:\自研AI 生成谱面\phm-crawler\run-archive-daemon.cmd"

# 已存在则先删（幂等）
if (Get-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue) {
    Unregister-ScheduledTask -TaskName $taskName -Confirm:$false
    Write-Host "已移除旧任务"
}

# 直接调 python.exe，避开 cmd /c 对中文路径 + 引号的破坏（实测踩过）
$py = "C:\Users\30500\.workbuddy\binaries\python\envs\default\Scripts\python.exe"
$script = "D:\自研AI 生成谱面\tools\phmarchive.py"
$argLine = '"{0}" daemon --out "G:\PHM-DATA" --interval 600 --workers 120 --score-workers 24' -f $script
$action = New-ScheduledTaskAction -Execute $py -Argument $argLine
$trigger = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME

# 关键设置：失败自动重启；不限执行时间；错过计划也补跑
$settings = New-ScheduledTaskSettingsSet `
    -RestartCount 3 `
    -RestartInterval (New-TimeSpan -Minutes 1) `
    -ExecutionTimeLimit (New-TimeSpan -Seconds 0) `
    -StartWhenAvailable `
    -MultipleInstances IgnoreNew

$principal = New-ScheduledTaskPrincipal -UserId $env:USERNAME -LogonType Interactive -RunLevel Limited

Register-ScheduledTask -TaskName $taskName `
    -Action $action -Trigger $trigger -Settings $settings -Principal $principal `
    -Description "P.H.M. Phira 数字档案库：持续巡检，抢在新谱下架前存档，自动重试失败" | Out-Null

Write-Host "已注册：$taskName"
Write-Host "  登录时自动启动"
Write-Host "  崩溃后 1 分钟重启，最多 3 次"
Write-Host "  无执行时限；错过的任务会补跑"
Write-Host ""
Write-Host "管理命令："
Write-Host "  Get-ScheduledTask -TaskName $taskName | Select State"
Write-Host "  Start-ScheduledTask -TaskName $taskName"
Write-Host "  Stop-ScheduledTask -TaskName $taskName"
