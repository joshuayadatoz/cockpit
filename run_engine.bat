@echo off
rem COCKPIT engine runner — called by Task Scheduler "CockpitEngine" (or manually).
rem Runs one engine cycle (python -m engine --once) from the project root.
rem Optional: set CG_PRO_API_KEY below (or as a system/user env var) to light
rem lamps 1+3 LIVE. Keyless is fine (lamp1 GREY, lamp3 APPROX).
rem
rem   set CG_PRO_API_KEY=your-coingecko-demo-key
setlocal
cd /d C:\Work\cockpit
set PYTHONPATH=C:\Work\cockpit

if defined CG_PRO_API_KEY goto run
rem --- documented key slot: paste your key between the quotes below, or set the
rem --- user env var CG_PRO_API_KEY. Keyless = fine.
set CG_PRO_API_KEY=

:run
"C:\Program Files\Python312\python.exe" -m engine --once >> C:\Work\cockpit\data\run.log 2>&1
endlocal
