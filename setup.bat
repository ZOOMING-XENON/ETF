@echo off
rem Called by start.bat and download.bat, sets ETF_PYTHON.
cd /d "%~dp0"
set "ETF_PYTHON="
if exist ".venv\Scripts\python.exe" goto venv_ready
if exist ".conda\python.exe" goto conda_ready

echo [ETF] Creating isolated Python environment...
py -3.11 -c "import sys; assert sys.version_info[:2] == (3, 11)" >nul 2>&1
if not errorlevel 1 (
    py -3.11 -m venv .venv
    if errorlevel 1 exit /b 1
    goto venv_ready
)
python -c "import sys; assert (3,10) <= sys.version_info[:2] <= (3,12)" >nul 2>&1
if not errorlevel 1 (
    python -m venv .venv
    if errorlevel 1 exit /b 1
    goto venv_ready
)
rem Existing Python 3.11 installation on this workstation, if present.
if exist "%USERPROFILE%\miniconda3\envs\pytorch\python.exe" (
    "%USERPROFILE%\miniconda3\envs\pytorch\python.exe" -m venv .venv
    if errorlevel 1 exit /b 1
    goto venv_ready
)
where conda >nul 2>&1
if not errorlevel 1 (
    call conda create --prefix "%CD%\.conda" python=3.11 -y
    if errorlevel 1 exit /b 1
    goto conda_ready
)
echo [ETF] Install Python 3.11 x64 or Miniconda, then run start.bat again.
exit /b 1

:venv_ready
set "ETF_PYTHON=%CD%\.venv\Scripts\python.exe"
goto install

:conda_ready
set "ETF_PYTHON=%CD%\.conda\python.exe"

:install
"%ETF_PYTHON%" -c "import sys; assert (3,10) <= sys.version_info[:2] <= (3,12)" >nul 2>&1
if errorlevel 1 (
    echo [ETF] Existing environment uses an unsupported Python version.
    exit /b 1
)
"%ETF_PYTHON%" -c "import inspect; import qlib, pandas, numpy, pyarrow, tushare, dotenv, streamlit, plotly; assert 'on_change' in inspect.signature(streamlit.tabs).parameters; from qlib.backtest import backtest; assert numpy.__version__.startswith('1.')" >nul 2>&1
if not errorlevel 1 goto done
echo [ETF] Installing requirements. Internet access to PyPI is needed once.
"%ETF_PYTHON%" -m pip install --upgrade pip
if errorlevel 1 exit /b 1
"%ETF_PYTHON%" -m pip install -r requirements.txt
if errorlevel 1 exit /b 1

:done
if not exist ".env" copy /y ".env_example" ".env" >nul
exit /b 0
