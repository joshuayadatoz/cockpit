@echo off
rem COCKPIT engine runner — SCALP MODE. Called by Task Scheduler "CockpitScalp"
rem (every 5 min) or manually. Mirrors run_engine.bat but runs the scalp
rem parallel instance: config_scalp.json + its own data dir (data_scalp\).
rem Ladder (\CockpitEngine, 15 min, data\) and scalp coexist — one instance
rem per data dir (state files are not locked).
setlocal
cd /d C:\Work\cockpit
set PYTHONPATH=C:\Work\cockpit

if defined CG_PRO_API_KEY goto run
rem --- documented key slot: paste your key between the quotes below, or set the
rem --- user env var CG_PRO_API_KEY. Keyless = fine.
set CG_PRO_API_KEY=

:run
"C:\Program Files\Python312\python.exe" -m engine --once --config config_scalp.json --data-dir data_scalp >> C:\Work\cockpit\data_scalp\run.log 2>&1
endlocal