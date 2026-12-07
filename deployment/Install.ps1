param([string]$Destination=(Join-Path $env:LOCALAPPDATA 'Programs/ShoppingCollector'),[switch]$NoShortcuts,[switch]$NoStartup)
$ErrorActionPreference='Stop'
$source=Join-Path $PSScriptRoot 'Product'
$Destination=[IO.Path]::GetFullPath($Destination)
if(-not (Test-Path -LiteralPath (Join-Path $source 'Updater/universal-updater.exe'))){throw '전체 ZIP을 압축 해제한 폴더에서 실행해 주세요.'}
if(Test-Path -LiteralPath (Join-Path $Destination 'App/ShoppingCollector.exe')){throw '이미 설치되어 있습니다. 앱의 업데이트 확인을 사용해 주세요. 설치 폴더를 덮어쓰지 않았습니다.'}
New-Item -ItemType Directory -Force -Path $Destination | Out-Null
Copy-Item -LiteralPath (Join-Path $source 'App'),(Join-Path $source 'Updater') -Destination $Destination -Recurse
$updater=Join-Path $Destination 'Updater/universal-updater.exe'
$config=Join-Path $Destination 'Updater/updater.config.json'
& $updater validate --config $config
if($LASTEXITCODE -ne 0){throw '업데이터 설정 검증에 실패했습니다.'}
if(-not $NoShortcuts){
$shell=New-Object -ComObject WScript.Shell
$startMenu=Join-Path ([Environment]::GetFolderPath('Programs')) '쇼핑몰 자동수집'
New-Item -ItemType Directory -Force -Path $startMenu | Out-Null
foreach($shortcutPath in @((Join-Path ([Environment]::GetFolderPath('Desktop')) '쇼핑몰 자동수집.lnk'),(Join-Path $startMenu '쇼핑몰 자동수집.lnk'))) {
    $shortcut=$shell.CreateShortcut($shortcutPath)
    $shortcut.TargetPath=$updater;$shortcut.Arguments='run --config "'+$config+'"'
    $shortcut.WorkingDirectory=$Destination;$shortcut.IconLocation=(Join-Path $Destination 'App/ShoppingCollector.exe')+',0'
    $shortcut.WindowStyle=7;$shortcut.Save()
}
}
# Only update an already-enabled startup entry, never enable it implicitly.
$run='HKCU:\Software\Microsoft\Windows\CurrentVersion\Run'
$existing=Get-ItemProperty -LiteralPath $run -Name ShoppingCollector -ErrorAction SilentlyContinue
if(-not $NoStartup -and $existing.ShoppingCollector){Set-ItemProperty -LiteralPath $run -Name ShoppingCollector -Value ('"'+(Join-Path $Destination 'App/ShoppingCollector.exe')+'" --background')}
Write-Output "설치 완료: $Destination. 사용자 주문·설정은 기존 LocalAppData/ShoppingCollector에 유지됩니다."
