@echo off
setlocal
cd /d "%~dp0"
call setup.bat
if errorlevel 1 goto failed
"%ETF_PYTHON%" -m script.download %*
if errorlevel 1 goto failed
exit /b 0
:failed
echo [ETF] Download failed. Check .env, network and Tushare API permissions.
pause
exit /b 1
