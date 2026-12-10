@echo off
chcp 65001 >nul
cd /d "%~dp0"

rem 清除代理环境变量（本机系统代理未开启时会导致联网请求失败）
set HTTP_PROXY=
set HTTPS_PROXY=
set ALL_PROXY=
set http_proxy=
set https_proxy=
set all_proxy=

start "" http://localhost:5000
".venv\Scripts\pythonw.exe" app.py
exit
