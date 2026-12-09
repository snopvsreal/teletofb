@echo off
rem teletofb - mo app. "run.bat console" = chay kem cua so dong lenh de xem log.
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" call setup.bat
if /i "%~1"=="console" (
  ".venv\Scripts\python.exe" -m teletofb %2 %3 %4
  pause
) else (
  start "" ".venv\Scripts\pythonw.exe" -m teletofb %*
)
