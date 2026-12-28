@echo off
setlocal
pushd "%~dp0..\..\.." || exit /b 1
python -B -m backend.modules.c_analysis.launch %*
if errorlevel 1 (
  pause
  popd
  exit /b 1
)
popd
