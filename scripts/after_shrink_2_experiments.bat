@echo off
chcp 65001 >nul
cd /d "%~dp0.."
echo ============================================
echo  Step 2 of 3: rerun experiments with 80 elders and new work rules
echo ============================================
echo.
echo Starts 11 jobs in separate low-priority windows. Takes a few hours.
echo Each window closes by itself when its job ends.
echo When ALL windows are closed, run scripts\after_shrink_3_summary.bat
echo.
for %%J in (real_base_r0.6 real_base_r0.9 real_base_r1.1 real_brk2_r0.6 real_brk2_r0.9 real_brk2_r1.1 real_flex_r0.6 real_flex_r0.9 real_flex_r1.1) do (
  start "lab %%J" /low cmd /c python -m tools.run_m2_experiments %%J
)
start "replay30" /low cmd /c python -m tools.run_replay30 --escort-mode transit --select-escort car --align-pickup
start "shortage" /low cmd /c python -m tools.run_shortage_report --select-escort car
echo Started. You can close this window.
pause
