@echo off
powershell.exe -NoProfile -ExecutionPolicy RemoteSigned -File "%~dp0check-updates.ps1"
pause
