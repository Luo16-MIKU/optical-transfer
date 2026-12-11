@echo off
chcp 65001 > nul
cd /d "%~dp0"
python -m otx sender
if errorlevel 1 pause
