@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  python -m venv .venv
  if errorlevel 1 goto fail
)
if exist ".tools\wheels\fastapi-*.whl" (
  ".venv\Scripts\python.exe" -m pip install --no-index --find-links=".tools\wheels" -r requirements.txt
) else (
  ".venv\Scripts\python.exe" -m pip install -r requirements.txt
)
if errorlevel 1 goto fail
".venv\Scripts\python.exe" -m pip check
if errorlevel 1 goto fail
echo Ready. Run start.cmd.
exit /b 0
:fail
echo Installation failed. Check Python and package versions in README.md.
pause
exit /b 1
