@echo off
REM P.H.M. 档案库守护进程 —— Windows 计划任务入口
REM 由 install-task.ps1 注册；也可手动双击运行
REM ⚠ 必须用绝对路径：计划任务从 C:\Windows\System32 启动，cd /d 不可靠

set PY=C:\Users\30500\.workbuddy\binaries\python\envs\default\Scripts\python.exe
set SCRIPT=D:\自研AI 生成谱面\tools\phmarchive.py

echo [%date% %time%] P.H.M. archive daemon start >> "G:\PHM-DATA\logs\daemon.out.log"
"%PY%" "%SCRIPT%" daemon --out "G:\PHM-DATA" --interval 600 --workers 120 --score-workers 24 >> "G:\PHM-DATA\logs\daemon.out.log" 2>&1
echo [%date% %time%] P.H.M. archive daemon exit code=%errorlevel% >> "G:\PHM-DATA\logs\daemon.out.log"
