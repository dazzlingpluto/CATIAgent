@echo off
setlocal DisableDelayedExpansion
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\run.ps1" -OfferSetup %*
set "result=%errorlevel%"
if not "%result%"=="0" if /i not "%~1"=="-Check" pause
exit /b %result%
