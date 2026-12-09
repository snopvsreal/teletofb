# Tạo installer\out\teletofb-setup.exe bằng IExpress (có sẵn trong Windows, không cần cài gì thêm).
# Gói: payload.zip (mã nguồn + run.bat/setup.bat + uv.lock) + install.cmd. Không bao giờ gói data\ hay .venv\.
$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot -Parent
$out = Join-Path $PSScriptRoot 'out'
$stage = Join-Path $out 'stage'
Remove-Item $out -Recurse -Force -ErrorAction SilentlyContinue
New-Item -ItemType Directory -Force $stage | Out-Null

$files = Join-Path $out 'files'
New-Item -ItemType Directory -Force $files | Out-Null
foreach ($f in 'pyproject.toml', 'uv.lock', 'run.bat', 'setup.bat', 'README.md') { Copy-Item (Join-Path $root $f) $files }
Copy-Item (Join-Path $root 'teletofb') $files -Recurse
Get-ChildItem $files -Recurse -Directory -Filter '__pycache__' | Remove-Item -Recurse -Force
Compress-Archive -Path (Join-Path $files '*') -DestinationPath (Join-Path $stage 'payload.zip')
Copy-Item (Join-Path $PSScriptRoot 'install.cmd') $stage

$version = (Select-String -Path (Join-Path $root 'pyproject.toml') -Pattern '^version\s*=\s*"([^"]+)"').Matches[0].Groups[1].Value
$exe = Join-Path $out 'teletofb-setup.exe'
$sed = @"
[Version]
Class=IEXPRESS
SEDVersion=3
[Options]
PackagePurpose=InstallApp
ShowInstallProgramWindow=0
HideExtractAnimation=0
UseLongFileName=1
InsideCompressed=0
CAB_FixedSize=0
CAB_ResvCodeSigning=0
RebootMode=N
InstallPrompt=%InstallPrompt%
DisplayLicense=%DisplayLicense%
FinishMessage=%FinishMessage%
TargetName=%TargetName%
FriendlyName=%FriendlyName%
AppLaunched=%AppLaunched%
PostInstallCmd=%PostInstallCmd%
AdminQuietInstCmd=%AdminQuietInstCmd%
UserQuietInstCmd=%UserQuietInstCmd%
SourceFiles=SourceFiles
[Strings]
InstallPrompt=Cai dat teletofb $version (Telegram bot -> Fanpage Facebook)?
DisplayLicense=
FinishMessage=
TargetName=$exe
FriendlyName=teletofb $version
AppLaunched=cmd /c install.cmd
PostInstallCmd=<None>
AdminQuietInstCmd=
UserQuietInstCmd=
FILE0="payload.zip"
FILE1="install.cmd"
[SourceFiles]
SourceFiles0=$stage\
[SourceFiles0]
%FILE0%=
%FILE1%=
"@
$sedPath = Join-Path $out 'teletofb.sed'
Set-Content -Path $sedPath -Value $sed -Encoding ASCII
& "$env:SystemRoot\System32\iexpress.exe" /N /Q $sedPath | Out-Null
for ($i = 0; $i -lt 60 -and -not (Test-Path $exe); $i++) { Start-Sleep 1 }
if (-not (Test-Path $exe)) { throw 'IExpress khong tao duoc teletofb-setup.exe' }
Remove-Item $files, $stage -Recurse -Force
"OK: $exe ($([math]::Round((Get-Item $exe).Length / 1KB)) KB)"
