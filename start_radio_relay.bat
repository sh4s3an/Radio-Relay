@echo off
rem Double-click to start Radio Relay. Requires Python 3.9 or newer.
where py >nul 2>nul
if %errorlevel%==0 (
    py -3 "%~dp0radio_relay.py" %*
) else (
    python "%~dp0radio_relay.py" %*
)
if errorlevel 1 pause
