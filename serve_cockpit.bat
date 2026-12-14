@echo off
REM Cockpit dashboard static server — binds all interfaces so it's reachable
REM on the Tailscale IP (100.65.239.116) and localhost, not just 127.0.0.1.
REM Serves C:\Work\cockpit as web root: dashboard at /web/, data at /data/.
cd /d C:\Work\cockpit
"C:\Program Files\Python312\python.exe" -m http.server 8090 --bind 0.0.0.0