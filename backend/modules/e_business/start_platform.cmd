@echo off
setlocal
cd /d "%~dp0..\..\.."
if not exist "backend\main.py" (
  echo B platform required. See backend/modules/e_business/README.md
  pause
  exit /b 1
)
if not exist ".venv\Scripts\python.exe" (
  echo Install B and E requirements first. See backend/modules/e_business/README.md
  pause
  exit /b 1
)
set "REQ_ROUTERS=backend.modules.e_business.app"
set "REQ_DEMO=1"
set "MODEL_MODE=mock"
set "REQ_DB=var/e_business/b-demo.sqlite"
set "E_DB=var/e_business/e-demo.sqlite"
".venv\Scripts\python.exe" -m uvicorn backend.main:app --host 127.0.0.1 --port 8876
pause
