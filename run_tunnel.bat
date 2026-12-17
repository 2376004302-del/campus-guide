@echo off
chcp 65001 >nul
cd /d "%~dp0"
rem 电脑不在身边时使用：localhost.run SSH 反向隧道 + 本机 Flask 服务
rem 手机用流量访问窗口里打印的 https://xxxx.app.lhr.life 地址；电脑需保持开机联网
rem 启动前请先关闭占用 5000 端口的 run.bat / run_mobile.bat / run_mobile_offline.bat
python run_tunnel.py
if errorlevel 1 pause
