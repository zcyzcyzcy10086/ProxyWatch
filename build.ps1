$ErrorActionPreference='Stop'
Set-Location $PSScriptRoot
$python = '.\.venv\Scripts\python.exe'
powershell.exe -NoProfile -ExecutionPolicy RemoteSigned -File .\test_paths.ps1
if ($LASTEXITCODE) { throw 'Path tests failed' }
& $python -B -m unittest -q
if ($LASTEXITCODE) { throw 'Tests failed' }
& $python -m PyInstaller --noconfirm --clean --windowed --onedir --noupx --add-data "RepairPaths.ps1:." --hidden-import win32com.shell.shell --hidden-import win32com.shell.shellcon --icon ok.ico --add-data "ok.ico:." --add-data "waiting.ico:." --add-data "warning.ico:." --log-level WARN ProxyWatch.py
if ($LASTEXITCODE) { throw 'Build failed' }
Copy-Item README.md dist\ProxyWatch
$proc = Start-Process .\dist\ProxyWatch\ProxyWatch.exe -ArgumentList '--test' -WindowStyle Hidden -Wait -PassThru
if ($proc.ExitCode) { throw 'Packaged smoke test failed' }
$file='ProxyWatch-v0.2.0-beta.1-windows-x64.zip'
Compress-Archive -Path dist\ProxyWatch -DestinationPath $file -Force
$hash=(Get-FileHash $file -Algorithm SHA256).Hash
"$hash  $file" | Set-Content "$file.sha256" -Encoding ascii
Write-Output $hash
