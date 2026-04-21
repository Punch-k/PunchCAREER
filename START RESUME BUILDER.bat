@echo off
title Punch's Resume Builder
echo.
echo  ============================================
echo   Punch's Resume Builder - Starting up...
echo  ============================================
echo.
echo  The app will open in your browser shortly.
echo  Leave this window open while you use the app.
echo  To stop the app, close this window.
echo.
cd /d "%~dp0"
python web_app.py
pause
