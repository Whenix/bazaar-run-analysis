@echo off
setlocal
chcp 65001 >nul
where.exe py.exe >nul 2>&1
if errorlevel 1 (
    python -X utf8 -B "%~dp0install.py"
) else (
    py -3 -X utf8 -B "%~dp0install.py"
)
if errorlevel 1 (
    echo 安装未完成。请查看上面的提示和安装说明.txt。
    pause
    exit /b 1
)
pause
