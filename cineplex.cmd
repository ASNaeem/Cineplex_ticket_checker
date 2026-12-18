@echo off
rem Start, stop and check the Star Cineplex ticket checker. Run "cineplex help" for the commands.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0cineplex.ps1" %*
exit /b %ERRORLEVEL%
