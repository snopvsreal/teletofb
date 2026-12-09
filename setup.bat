@echo off
rem teletofb - cai moi truong Python rieng (.venv) bang uv. Chay 1 lan (hoac khi cap nhat).
setlocal
cd /d "%~dp0"
where uv >nul 2>nul
if errorlevel 1 (
  if exist "%USERPROFILE%\.local\bin\uv.exe" (
    set "PATH=%USERPROFILE%\.local\bin;%PATH%"
  ) else (
    echo Dang cai uv...
    powershell -NoProfile -ExecutionPolicy Bypass -Command "irm https://astral.sh/uv/install.ps1 | iex"
    set "PATH=%USERPROFILE%\.local\bin;%PATH%"
  )
)
uv sync --python 3.12
if errorlevel 1 (
  echo Cai dat loi.
  if /i not "%~1"=="nopause" pause
  exit /b 1
)
echo.
echo Dang tai trinh duyet ShardX (~200 MB, chi lan dau^)...
.venv\Scripts\python.exe -m teletofb --install-engine
echo.
echo Xong. Nhay dup run.bat de mo teletofb.
if /i not "%~1"=="nopause" pause
