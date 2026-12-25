@echo off
setlocal
chcp 65001 >nul
if not defined CODEX_HOME set "CODEX_HOME=%USERPROFILE%\.codex"
set "PYTHON=%USERPROFILE%\巴扎精通录\.venv\Scripts\python.exe"
set "CHECK=%CODEX_HOME%\skills\bazaar-run-analysis\scripts\doctor.py"
if not exist "%PYTHON%" goto missing
if not exist "%CHECK%" goto missing
"%PYTHON%" -X utf8 -B "%CHECK%"
pause
exit /b
:missing
echo 未找到技能或独立 Python 环境，请运行安装包里的「安装.cmd」。
pause
exit /b 1
