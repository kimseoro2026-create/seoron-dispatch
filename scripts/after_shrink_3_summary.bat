@echo off
chcp 65001 >nul
cd /d "%~dp0.."
echo ============================================
echo  Step 3 of 3: rebuild summaries and reports from the new results
echo ============================================
python -m tools.m2_summary
if errorlevel 1 goto failed
python -m tools.shortage_report
if errorlevel 1 goto failed
python -m tools.submission_numbers
if errorlevel 1 goto failed
python -m pytest -q
if errorlevel 1 goto failed
echo.
echo Done. Check violations = 0 in the job windows' last lines,
echo then git add / commit / push, and on the server: git pull and restart.
pause
exit /b 0
:failed
echo [ERROR] A step failed. Read the message above.
pause
exit /b 1
