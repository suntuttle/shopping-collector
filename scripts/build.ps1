$ErrorActionPreference='Stop'
$root=Split-Path -Parent $PSScriptRoot
Push-Location -LiteralPath $root
try {
    $python=$env:SHOPPING_PYTHON
    if(-not $python){$python=(Get-Command python -ErrorAction SilentlyContinue).Source}
    if(-not $python){$python=Join-Path $env:LOCALAPPDATA 'Programs/Python/Python312/python.exe'}
    if(-not (Test-Path -LiteralPath $python)){throw 'Python 3.12 x64 build environment is required.'}
    & $python -m pytest -q
    if($LASTEXITCODE -ne 0){throw 'Tests failed.'}
    & $python tools/fetch_updater.py
    if($LASTEXITCODE -ne 0){throw 'Official updater verification failed.'}
    & $python -m PyInstaller --noconfirm --clean --onefile --windowed --name ShoppingCollector --distpath dist/app --icon assets/app.ico --add-data 'assets;assets' --add-data 'templates/playauto_orders.xlsx;templates' main.py
    if($LASTEXITCODE -ne 0){throw 'Build failed.'}
    & $python tools/package_release.py
    if($LASTEXITCODE -ne 0){throw 'Package creation failed.'}
} finally {Pop-Location}
