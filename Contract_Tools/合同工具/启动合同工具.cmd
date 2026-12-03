@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"
set "PYTHONIOENCODING=utf-8"
set "PYTHONDONTWRITEBYTECODE=1"
if exist "%~dp0合同工具.exe" goto packaged
set "CONTRACT_PY=%USERPROFILE%\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe"
if exist "%CONTRACT_PY%" goto bundled
where py >nul 2>nul
if not errorlevel 1 goto pylauncher
where python >nul 2>nul
if not errorlevel 1 goto pythonpath
echo 找不到Python。请使用发布文件夹中完整解压的免Python交付包运行合同工具.exe。
pause
exit /b 1
:packaged
"%~dp0合同工具.exe" %*
goto finish
:bundled
"%CONTRACT_PY%" -B "%~dp0程序\合同工具.py" %*
goto finish
:pylauncher
py -3 -B "%~dp0程序\合同工具.py" %*
goto finish
:pythonpath
python -B "%~dp0程序\合同工具.py" %*
:finish
if not errorlevel 1 exit /b 0
echo 处理未全部成功，请查看生成的合同文件夹中的生成日志.txt。
pause
exit /b 1
