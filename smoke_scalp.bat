@echo off
rem SCALP MODE live smoke: 3 cycles, ~5 min spacing, real DexScreener.
rem Logs to C:\Work\smoke_scalp.log (redirect; no tail — use type/findstr).
cd /d C:\Work\cockpit
set PY="C:\Program Files\Python312\python.exe"
set LOG=C:\Work\smoke_scalp.log
echo === SCALP SMOKE START %date% %time% === >> %LOG%
for /L %%i in (1,1,3) do (
  echo --- cycle %%i %time% --- >> %LOG%
  %PY% -m engine --config config_scalp.json --data-dir data_scalp --once >> %LOG% 2>&1
  if %%i LSS 3 (
    echo --- sleeping 300s --- >> %LOG%
    ping -n 301 127.0.0.1 >nul
  )
)
echo === SCALP SMOKE END %time% === >> %LOG%