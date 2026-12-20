@echo off
rem teletofb - cai dat (chay tu teletofb-setup.exe). Cai vao %LOCALAPPDATA%\teletofb, giu nguyen du lieu cu (data\).
setlocal
if not defined DEST set "DEST=%LOCALAPPDATA%\teletofb"
echo Dang cai teletofb vao %DEST% ...

rem dong ban DANG CAI O DAY (neu co) de chep de file moi - khong dung toi ban o thu muc khac
powershell -NoProfile -Command "$d = [IO.Path]::GetFullPath('%DEST%'); Get-CimInstance Win32_Process -Filter \"Name like 'python%%'\" | Where-Object { $_.ExecutablePath -and $_.ExecutablePath.StartsWith($d, 'OrdinalIgnoreCase') } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force }" >nul 2>nul

if not exist "%DEST%" mkdir "%DEST%"
powershell -NoProfile -ExecutionPolicy Bypass -Command "Expand-Archive -LiteralPath '%~dp0payload.zip' -DestinationPath '%DEST%' -Force"
if errorlevel 1 (
  echo Giai nen loi.
  call :relaunch
  pause
  exit /b 1
)

call "%DEST%\setup.bat" nopause
if errorlevel 1 (
  echo Cai thu vien loi - kiem tra ket noi mang roi chay lai bo cai.
  call :relaunch
  pause
  exit /b 1
)

rem trinh duyet ShardX (~200 MB) - tai luon trong luc cai, mo app la dung duoc ngay
if not "%TT_SKIP_ENGINE%"=="1" (
  echo Dang tai trinh duyet ShardX (~200 MB, lan dau mat vai phut^)...
  "%DEST%\.venv\Scripts\python.exe" -m teletofb --install-engine
  if errorlevel 1 echo Chua tai duoc trinh duyet - teletofb se tu tai lai khi mo.
)

rem TT_TEST=1: chi kiem tra cai dat (khong tao loi tat, khong mo app)
if "%TT_TEST%"=="1" (
  echo [TT_TEST] bo qua loi tat va mo app
  exit /b 0
)

rem loi tat Desktop + Start Menu
powershell -NoProfile -ExecutionPolicy Bypass -Command ^
  "$w = New-Object -ComObject WScript.Shell; $d = '%DEST%';" ^
  "foreach ($p in @([Environment]::GetFolderPath('Desktop'), (Join-Path ([Environment]::GetFolderPath('Programs')) ''))) {" ^
  "  $s = $w.CreateShortcut((Join-Path $p 'teletofb.lnk')); $s.TargetPath = (Join-Path $d '.venv\Scripts\pythonw.exe');" ^
  "  $s.Arguments = '-m teletofb'; $s.WorkingDirectory = $d; $s.Description = 'Telegram bot -> Facebook';" ^
  "  $s.IconLocation = (Join-Path $d 'teletofb\static\icon.ico') + ',0'; $s.Save() }"

echo.
echo Da cai xong. Dang mo teletofb...
start "" /D "%DEST%" "%DEST%\.venv\Scripts\pythonw.exe" -m teletofb
timeout /t 3 >nul
exit /b 0

rem cai loi giua chung: mo lai teletofb (ban cu, hoac ban moi neu da chep xong) de tool khong bi tat han
:relaunch
if "%TT_TEST%"=="1" exit /b 0
if exist "%DEST%\.venv\Scripts\pythonw.exe" start "" /D "%DEST%" "%DEST%\.venv\Scripts\pythonw.exe" -m teletofb
exit /b 0
