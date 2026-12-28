@echo off
setlocal
pushd "%~dp0..\..\.." || exit /b 1
set "ENV_DIR=backend\modules\c_analysis\.venv"
set "PY=%ENV_DIR%\Scripts\python.exe"
if not exist "%PY%" (
  python -m venv "%ENV_DIR%" || goto fail
)
"%PY%" -c "import fastapi,uvicorn,requests,dotenv,pydantic;assert pydantic.VERSION.startswith('2.')" >nul 2>&1
if errorlevel 1 (
  "%PY%" -m pip install -r backend\requirements.txt "pydantic>=2.11,<3" || goto fail
)
set "MODEL_MODE=mock"
"%PY%" -B -m backend.modules.c_analysis.workbench --check || goto fail
"%PY%" -B -m backend.modules.c_analysis.workbench || goto fail
popd
exit /b 0
:fail
echo Workbench setup failed. Check Python 3.11+ and pip connectivity.
popd
pause
exit /b 1
