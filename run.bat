@echo off
cd /d "%~dp0"
echo.
echo ========================================
echo  Hairloom Launcher
echo ========================================
echo.

echo Checking Python...
py --version
if errorlevel 1 (
    echo.
    echo ERROR: Python not found.
    echo Install from https://www.python.org/downloads/
    echo.
    pause
    exit /b 1
)

echo.
echo Checking PySide6...
py -c "import PySide6; print('PySide6', PySide6.__version__, 'OK')" 2>nul
if errorlevel 1 (
    echo PySide6 not found. Installing dependencies...
    echo.
    py -m pip install -r requirements.txt
    if errorlevel 1 (
        echo.
        echo ========================================
        echo  FAILED to install dependencies.
        echo  Make sure Python was installed from
        echo  https://www.python.org/downloads/
        echo  with "Add Python to PATH" checked.
        echo ========================================
        pause
        exit /b 1
    )
    echo.
)

echo ========================================
echo  Starting Hairloom...
echo ========================================
echo.
py main.py
echo.
echo ========================================
echo  Hairloom exited (code %errorlevel%).
echo  If there's an error above, screenshot it
echo  and send it to the dev.
echo ========================================
pause
