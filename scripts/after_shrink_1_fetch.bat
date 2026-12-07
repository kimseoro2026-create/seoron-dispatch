@echo off
chcp 65001 >nul
cd /d "%~dp0.."
echo ============================================
echo  Step 1 of 3: escort transit legs for the 80 in-service elders
echo ============================================
echo.
echo New elder-hospital pairs need ODsay transit times (about 1,300 calls).
echo The fetch resumes where it stopped. Saves every 50 calls.
echo Run on the PC in Korea with .env key. Do NOT close this window.
echo.
python -m adapters.fetch escort --max 2000
if errorlevel 1 goto failed
echo.
echo If "remaining" above is not 0, run this file again later.
echo.
python -m f0 early-appts
if errorlevel 1 goto failed
python -m pytest -q
if errorlevel 1 goto failed
echo.
echo ============================================
echo  Step 1 done. Next: scripts\after_shrink_2_experiments.bat
echo ============================================
pause
exit /b 0
:failed
echo.
echo [ERROR] A step failed. Read the message above.
echo HTTP 503 or rate limit: wait 30 minutes and run this file again.
pause
exit /b 1
