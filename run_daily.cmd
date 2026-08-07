@echo off
cd /d "%~dp0"
echo ==== %DATE% %TIME% ==== >> "%~dp0daily.log"
".venv\Scripts\gastos-daily-run.exe" --no-headless --channel telegram >> "%~dp0daily.log" 2>&1
echo ---- exit code: %ERRORLEVEL% ---- >> "%~dp0daily.log"
