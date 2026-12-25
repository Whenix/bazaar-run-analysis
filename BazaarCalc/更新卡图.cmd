@echo off
setlocal
chcp 65001 >nul
set "PYTHON=%USERPROFILE%\巴扎精通录\.venv\Scripts\python.exe"
if not exist "%PYTHON%" (
    echo 请先运行安装包根目录的「安装.cmd」。
    pause
    exit /b 1
)
"%PYTHON%" -X utf8 -B "%~dp0build_art.py"
if errorlevel 1 (
    echo 卡图更新失败，请检查上面的提示。
    pause
    exit /b 1
)
pause
