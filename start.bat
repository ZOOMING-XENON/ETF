@echo off
setlocal
cd /d "%~dp0"
call setup.bat
if errorlevel 1 goto failed

if /i "%~1"=="--demo" (
    set "ETF_DATA_DIR=%CD%\data\demo"
    "%ETF_PYTHON%" -m script.demo_data
    if errorlevel 1 goto failed
    goto launch
)

set "ETF_DATA_DIR=%CD%\data"
if /i "%~1"=="--update" (
    echo [ETF] Updating representative ETF universe and benchmark history.
    "%ETF_PYTHON%" -m script.download
    if errorlevel 1 goto failed
    goto launch
)
if not exist "data\market\*.parquet" (
    "%ETF_PYTHON%" -c "from dotenv import load_dotenv;import os;load_dotenv();assert os.getenv('TUSHARE_TOKEN','').strip()" >nul 2>&1
    if not errorlevel 1 (
        echo [ETF] First launch: downloading three years of ETF and benchmark data.
        "%ETF_PYTHON%" -m script.download
        if errorlevel 1 echo [ETF] Download incomplete. Review log and use download.bat to retry.
    ) else (
        echo [ETF] No Tushare token. Fill .env and run download.bat, or use start.bat --demo.
    )
)
:launch
echo [ETF] Open http://localhost:8501
"%ETF_PYTHON%" -m streamlit run dashboard/app.py --server.address 127.0.0.1 --server.port 8501 --server.headless false
if errorlevel 1 goto failed
exit /b 0
:failed
echo [ETF] Startup failed. Review the error above.
pause
exit /b 1
