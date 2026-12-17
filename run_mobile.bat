@echo off
chcp 65001 >nul
cd /d "%~dp0"
if not exist config.json copy config.example.json config.json >nul
rem 手机热点/局域网 HTTPS 访问：监听所有网卡 5000 端口（防火墙规则 CampusGuide5000 已放行）
rem 二维码与分享链接指向热点地址 https://192.168.137.1:5000 ；启动前请先关闭 run.bat（同样占用 5000 端口）
set CAMPUS_GUIDE_APP_HOST=0.0.0.0
set CAMPUS_GUIDE_APP_PORT=5000
set CAMPUS_GUIDE_APP_HTTPS=true
set CAMPUS_GUIDE_APP_BASE_URL=https://192.168.137.1:5000
python app.py
if errorlevel 1 pause
