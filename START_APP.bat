@echo off
echo ========================================================
echo          Starting FormSaathi Full Stack Application
echo ========================================================
echo.
echo Initializing FastAPI backend server with Uvicorn on port 8000...
cd /d "%~dp0\formsaathi\backend"
..\..\.venv-local\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload
pause
