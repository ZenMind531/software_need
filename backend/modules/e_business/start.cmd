@echo off
cd /d "%~dp0..\..\.."
if not exist ".venv\Scripts\python.exe" (
  echo Follow backend/modules/e_business/README.md to install dependencies first.
  pause
  exit /b 1
)
".venv\Scripts\python.exe" -m uvicorn backend.modules.e_business.app:app --host 127.0.0.1 --port 8765
pause
