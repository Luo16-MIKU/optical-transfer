@echo off
chcp 65001 > nul
cd /d "%~dp0"
python -m otx receiver
if errorlevel 1 pause
