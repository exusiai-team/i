@echo off
rem 下载机（DESKTOP-4KEIUAR）常驻下载队列（issue #10）：循环跑 cloud.py --local，直到 ALL_DONE 或有 STOP 文件。
rem 由计划任务 ThetaQueue 启动（ssh 断开也不停）；日志 IB2\temp\local_queue.log。
rem 停：在本目录建 STOP 文件，再 schtasks /end /tn ThetaQueue（cloud.py 被杀不丢已写成的日分片，下次续下）。
rem 同一 ThetaData 账户只能一个会话：跑这个时 Actions 的 theta-queue.yml 必须是停用的。
chcp 65001 >nul
setlocal
cd /d "%~dp0..\..\.."
set "ROOT=%CD%\.."
rem 计划任务以 SYSTEM 跑：uv、HF token 都在 Administrator 的目录下，写死
if not defined THETA_USER_HOME set "THETA_USER_HOME=C:\Users\Administrator"
set "HF_HOME=%THETA_USER_HOME%\.cache\huggingface"
set "PATH=%THETA_USER_HOME%\.local\bin;%ROOT%\.venv\Scripts;%PATH%"
set PYTHONUTF8=1
set PYTHONUNBUFFERED=1
rem 网络走 mihomo TUN，不设代理变量；PyPI 直连超时，uvx hf 拉包走清华镜像
set "UV_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple"
set GITHUB_REPOSITORY=exusiai-team/i
set HF_XET_HIGH_PERFORMANCE=1
if not exist temp mkdir temp
:loop
if exist sellput\explore\theta_standard\ALL_DONE goto :end
if exist sellput\explore\theta_standard\STOP goto :end
echo ==== %DATE% %TIME% 开一轮 >> temp\local_queue.log
python -B sellput\explore\theta_standard\cloud.py --local --zstd-level 19 --budget-min 1440 --report >> temp\local_queue.log 2>&1
echo EXIT_CODE=%ERRORLEVEL% >> temp\local_queue.log
timeout /t 60 /nobreak >nul
goto loop
:end
echo ==== %DATE% %TIME% 停（ALL_DONE 或 STOP） >> temp\local_queue.log
