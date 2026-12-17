@echo off
chcp 65001 >nul
cd /d "%~dp0"
rem 手机热点离线访问：不调用任何外部接口（离线演示模式），仅用本地规则/模板/浏览器播报
rem 使用不含密钥的 config_offline.json；手机连热点后打开 https://192.168.137.1:5000
rem 启动前请先关闭 run.bat / run_mobile.bat（同样占用 5000 端口）
if not exist config_offline.json copy config.example.json config_offline.json >nul
set CAMPUS_GUIDE_CONFIG=config_offline.json
set CAMPUS_GUIDE_APP_HOST=0.0.0.0
set CAMPUS_GUIDE_APP_PORT=5000
set CAMPUS_GUIDE_APP_HTTPS=true
set CAMPUS_GUIDE_APP_BASE_URL=https://192.168.137.1:5000
python app.py
if errorlevel 1 pause
