@echo off
REM ============================================================
REM Hairloom 2.0 Windows Build Script
REM ============================================================
REM Produces dist\Hairloom\Hairloom.exe + Hairloom_v2.1.2.zip
REM Runs all tools as "<python> -m ..." so PATH quirks never fail.
REM ============================================================

cd /d "%~dp0"

echo.
echo ============================================================
echo  Hairloom 2.1 Build
echo ============================================================
echo.

set "PY="
set "PYWHERE="

REM ---- 1) py launcher ----
py -V >nul 2>&1
if not errorlevel 1 (
    py -c "import sys" >nul 2>&1
    if not errorlevel 1 (
        set "PY=py"
        set "PYWHERE=py launcher"
    )
)

REM ---- 2) python on PATH ----
if not defined PY (
    python -c "import sys" >nul 2>&1
    if not errorlevel 1 (
        set "PY=python"
        set "PYWHERE=python on PATH"
    )
)

if not defined PY (
    echo.
    echo ERROR: no usable Python found.
    echo Install Python 3.10+ from https://www.python.org/downloads/
    echo and CHECK "Add Python to PATH" in the installer.
    echo.
    if not defined CI pause
    exit /b 1
)

echo Using Python: %PYWHERE%
echo.

REM ---- 3) PySide6 ----
%PY% -c "import PySide6" >nul 2>&1
if errorlevel 1 (
    echo Installing dependencies ^(PySide6^)...
    %PY% -m pip install -r requirements.txt
    if errorlevel 1 (
        echo FAILED to install dependencies.
        if not defined CI pause
        exit /b 1
    )
) else (
    echo PySide6: OK
)

REM ---- 4) PyInstaller ----
%PY% -c "import PyInstaller" >nul 2>&1
if errorlevel 1 (
    echo Installing PyInstaller...
    %PY% -m pip install pyinstaller
    if errorlevel 1 (
        echo FAILED to install PyInstaller.
        if not defined CI pause
        exit /b 1
    )
) else (
    echo PyInstaller: OK
)

REM ---- 5) Run unit tests before packaging ----
if exist tests\test_hairloom_v2.py (
    echo.
    echo Running automated test suite...
    %PY% tests\test_hairloom_v2.py
    if errorlevel 1 (
        echo TESTS FAILED - aborting build.
        if not defined CI pause
        exit /b 1
    )
)

echo.
echo Building Hairloom.exe...
echo.

if exist build rmdir /s /q build
if exist dist rmdir /s /q dist

%PY% -m PyInstaller Hairloom.spec --noconfirm
if errorlevel 1 (
    echo BUILD FAILED. Check the output above.
    if not defined CI pause
    exit /b 1
)

REM ---- Post-build bundle verification ----
echo.
echo Verifying bundle...
set "BUNDLE=dist\Hairloom"
set "MISSING="

if not exist "%BUNDLE%\Hairloom.exe" set "MISSING=%MISSING% Hairloom.exe"

set "PYDLL="
if exist "%BUNDLE%\_internal" (
    for %%F in ("%BUNDLE%\_internal\python3*.dll") do if not defined PYDLL set "PYDLL=%%~fF"
) else (
    for %%F in ("%BUNDLE%\python3*.dll") do if not defined PYDLL set "PYDLL=%%~fF"
)
if not defined PYDLL set "MISSING=%MISSING% python-dll"

if not exist "%BUNDLE%\_internal\PySide6" if not exist "%BUNDLE%\PySide6" set "MISSING=%MISSING% PySide6"
if not exist "%BUNDLE%\_internal\index.html" if not exist "%BUNDLE%\index.html" set "MISSING=%MISSING% index.html"
if not exist "%BUNDLE%\_internal\app.js" if not exist "%BUNDLE%\app.js" set "MISSING=%MISSING% app.js"
if not exist "%BUNDLE%\_internal\styles.css" if not exist "%BUNDLE%\styles.css" set "MISSING=%MISSING% styles.css"
if not exist "%BUNDLE%\_internal\assets\hairloom.ico" if not exist "%BUNDLE%\assets\hairloom.ico" set "MISSING=%MISSING% hairloom.ico"

if not "%MISSING%"=="" (
    echo.
    echo VERIFICATION FAILED - Missing:%MISSING%
    echo Allow-list dist\Hairloom in antivirus and re-run build.bat.
    if not defined CI pause
    exit /b 1
)
echo Bundle OK: exe, python dll, PySide6, WebChannel, and gallery assets present.

REM ---- Distribution zip ----
echo.
echo Creating distribution zip...
set "ZIP=Hairloom_v2.1.2.zip"
if exist "%ZIP%" del /q "%ZIP%"
powershell -NoProfile -Command "Compress-Archive -Path 'dist\Hairloom\*' -DestinationPath '%ZIP%' -Force"
if errorlevel 1 (
    echo WARNING: could not create %ZIP% - zip dist\Hairloom manually.
) else (
    echo Created %ZIP%
)

echo.
echo ============================================================
echo  BUILD SUCCEEDED - Hairloom 2.1 ready for testing
echo ============================================================
echo  Output: dist\Hairloom\Hairloom.exe
echo  Zip:    %ZIP%
echo ============================================================
if not defined CI pause
