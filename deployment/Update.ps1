param(
    [ValidateSet('run','update','rollback')][string]$Mode='update',
    [int]$SupervisorId=0,
    [double]$SupervisorStarted=0
)
$ErrorActionPreference='Stop'
Add-Type -AssemblyName System.Windows.Forms
$updater=Join-Path (Split-Path $PSScriptRoot -Parent) 'Updater/universal-updater.exe'
$config=Join-Path (Split-Path $PSScriptRoot -Parent) 'Updater/updater.config.json'
$logFolder=Join-Path $env:LOCALAPPDATA 'ShoppingCollector/updater-logs'
New-Item -ItemType Directory -Force -Path $logFolder | Out-Null
$log=Join-Path $logFolder ('update-'+(Get-Date -Format 'yyyyMMdd-HHmmss')+'.log')
try {
    if($SupervisorId) {
        $parent=Get-Process -Id $SupervisorId -ErrorAction SilentlyContinue
        if($parent) {
            $started=([DateTimeOffset]$parent.StartTime.ToUniversalTime()).ToUnixTimeMilliseconds()/1000.0
            if([Math]::Abs($started-$SupervisorStarted) -lt 0.01) {
                if(-not $parent.WaitForExit(120000)){throw '프로그램 종료를 기다리는 시간이 초과되었습니다.'}
            }
        }
    }
    if($Mode -eq 'run') {
        & $updater run --config $config *> $log
        if($LASTEXITCODE -ne 0){throw '프로그램이 이미 실행 중이거나 실행에 실패했습니다.'}
    } else {
        & $updater $Mode --config $config --restart *> $log
        if($LASTEXITCODE -ne 0) {
            [System.Windows.Forms.MessageBox]::Show("업데이트 또는 실행에 실패했습니다. 성공으로 처리하지 않았습니다.`n로그: $log`n기존 설치본 실행을 시도합니다.",'쇼핑몰 자동수집') | Out-Null
            & $updater run --config $config *>> $log
            if($LASTEXITCODE -ne 0){throw '기존 설치본도 실행하지 못했습니다. 로그와 설치 폴더를 확인해 주세요.'}
        }
    }
} catch {
    [System.Windows.Forms.MessageBox]::Show("실행 또는 업데이트를 완료하지 못했습니다.`n$($_.Exception.Message)`n로그: $log",'쇼핑몰 자동수집') | Out-Null
    exit 1
}
