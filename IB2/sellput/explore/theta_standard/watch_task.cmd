@echo off
rem 下载机（DESKTOP-4KEIUAR）上的 theta-queue 看门狗（issue #10）：计划任务 ThetaWatch 每 15 分钟跑一次 watch.py --stale。
rem 只调 GitHub API（派一轮 / 取消卡死的轮），不连 ThetaData、不占会话，可与 Actions 的下载同时开。
rem 令牌放 %THETA_USER_HOME%\.config\theta_watch_token（一行）；日志 IB2\temp\watch.log。
rem 停：schtasks /change /tn ThetaWatch /disable（停整条队列仍用 gh workflow disable theta-queue.yml，看门狗见停用就不动）。
chcp 65001 >nul
setlocal
cd /d "%~dp0..\..\.."
if not defined THETA_USER_HOME set "THETA_USER_HOME=C:\Users\Administrator"
set /p GH_TOKEN=<"%THETA_USER_HOME%\.config\theta_watch_token"
set PYTHONUTF8=1
if not exist temp mkdir temp
"%THETA_USER_HOME%\.local\bin\python3.13.exe" -B sellput\explore\theta_standard\watch.py --stale >> temp\watch.log 2>&1
