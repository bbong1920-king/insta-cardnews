@echo off
chcp 65001 >nul
cd /d "%~dp0"
git pull --ff-only
set PYTHONUTF8=1
python -m cardnews page
pause
