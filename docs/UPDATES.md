# 설치·실행·서명 업데이트

이 프로젝트는 UniversalUpdater 공식 배포 EXE를 재사용하며 별도 업데이터 엔진을 개발하지 않는다.

## 최초 설치

Windows x64용 `ShoppingCollector-2.4.0-win-x64.zip`을 전체 압축 해제하고 `설치.cmd`를 실행한다. 기본 위치는 `%LOCALAPPDATA%/Programs/ShoppingCollector`다. 기존 설치가 있으면 덮어쓰지 않고 중단한다. 바탕화면·시작 메뉴의 **쇼핑몰 자동수집**을 실행한다. 압축 해제 폴더의 `실행.cmd`도 같은 공식 실행 계약을 사용한다. Python과 Excel은 필요 없다.

구조: `Updater/universal-updater.exe`, `Updater/updater.config.json`, `App/ShoppingCollector.exe`, `App/Update.ps1`, `App/docs/`. 앱과 업데이터 설치 루트는 겹치지 않는다. 업데이트 ZIP 내부 경로는 App 기준이다.

사용자 주문·API 인증정보·예약 설정·송장 기록은 기존 `%LOCALAPPDATA%/ShoppingCollector`에 있으며 패키지에 포함하지 않는다. 인증정보는 해당 Windows 사용자 DPAPI로 보호한다. 이전 문서/OneDrive 폴더의 개발용·버전별 EXE 대신 새 바로가기를 사용한다. 이미 실행 중인 이전 버전은 작업을 저장하고 정상 종료한다. Windows 로그인 자동 실행도 공식 run 계약으로 연결된다.

## 실행·업데이트·복구

모든 사용자 실행은 공식 `run --config ...`를 통한다. App EXE를 직접 열어도 외부 대기 스크립트를 통해 같은 계약으로 되돌아온다. 실제 one-file 부트로더 수명 전체를 공식 업데이터가 감시하며 공통 설치 잠금을 유지한다. 폴더를 분리하거나 App EXE만 복사하지 않는다.

**작업 관리 → 업데이트 확인**: 초안·메모 저장 → 앱 정상 종료 → 외부 실행 연결이 supervisor 종료를 기다림 → 공식 `update --restart`. 앱은 외부 연결의 완료를 기다리지 않는다. 진행 중/대기 중 작업이 있으면 거부한다. 검사도 공통 잠금이 필요하므로 앱이 잠시 닫힌다. 실패를 성공으로 표시하지 않으며 기존 설치본의 run을 시도한다. 로그는 `%LOCALAPPDATA%/ShoppingCollector/updater-logs`. 일반 실행은 네트워크 조회가 없어 오프라인에서도 가능하다.

모든 앱 실행이 끝난 뒤 설치 폴더에서:

```powershell
./Updater/universal-updater.exe check --config ./Updater/updater.config.json
./Updater/universal-updater.exe update --config ./Updater/updater.config.json --component docs
./Updater/universal-updater.exe rollback --config ./Updater/updater.config.json --restart
./Updater/universal-updater.exe self-update --config ./Updater/updater.config.json
```

롤백은 마지막 트랜잭션 파일만 복원하며 DB/사용자 설정을 되돌리지 않는다. `.updater`의 journal/backup/trust를 임의로 지우지 않는다. 미완료 설치는 다음 공통 CLI 호출에서 복구된다. trust sequence는 롤백으로 낮아지지 않는다. self-update 종료 코드 0은 작업자 시작이며 완료는 Updater/.updater 상태로 확인한다.

## 컴포넌트·데이터

`app.zip`: ShoppingCollector.exe와 의존 실행 연결 Update.ps1. `docs.zip`: docs/UserGuide.txt, docs/UPDATES.md. 파일 경로가 겹치지 않으며 docs는 개별 업데이트가 가능하다. 사용자 문서·설정·출력·송장·캐시·DB·로그는 어느 ZIP에도 넣지 않는다. 목록에 없는 기존 파일은 삭제되지 않는다. 설치 구조와 신뢰 공개키의 변경은 신뢰할 수 있는 새 최초 설치 패키지로 전달한다. v1.0.0 복구 journal의 Windows 코드페이지 제약 때문에 배포 파일 경로는 영문 ASCII로 유지하며 도움말 본문은 한국어다.

이번 변경은 기존 DB 구조와 사용자 자료를 유지한다. 향후 DB 스키마 변경 릴리스는 SQLite backup API로 별도 백업하고 하위 호환성·복원 절차를 명시한다. 파일 롤백을 DB 롤백으로 간주하지 않는다.

## 향후 릴리스

저장소: https://github.com/suntuttle/shopping-collector

1. Python 3.12 x64에서 `pip install -r requirements-build.txt` 후 `scripts/build.ps1`. 공통 의존성은 vendor/updater-version.json의 버전·URL·해시·소스 커밋과 별도 제공된 공식 공개키로 검증한다. fetch_updater.py는 빌드 의존성만 준비한다.
2. shopcollector/__init__.py와 deployment/release.json 버전을 같이 올리고 sequence를 이전 공개 릴리스보다 증가시킨다. 같은 sequence의 내용을 바꿔 재배포하지 않는다.
3. 회귀·격리 설치 검증 후 키 보관 PC에서 `python tools/prepare_signed_release.py`. 프로젝트 키를 사용해 공식 tools/publish.py를 호출한다. 공식 tools/local_signing.py는 사용하지 않는다.
4. 같은 버전 Git 태그 push. Release는 draft로 만들고 update-manifest.json, update-manifest.json.sig, app.zip, docs.zip, 최초 설치 ZIP, SHA256SUMS를 모두 첨부한 뒤 검증 후 공개한다. CI는 unsigned artifact만 생성하며 Releases 쓰기 권한/서명 비밀이 없다.
5. GitHub에서 받은 서명 매니페스트·자산으로 격리 설치를 검증한다. 개발자의 실제 사용자 DB에 테스트 업데이트를 설치하지 않는다.

## 서명키

제품 키: `%LOCALAPPDATA%/ShoppingCollectorPublisher/signing/suntuttle-shopping-collector.pem`의 암호화된 Ed25519 PEM. 현재 Windows 사용자 전용 ACL. 암호: Windows Credential Manager의 서비스 `ShoppingCollector.Signing`, 사용자 `suntuttle/shopping-collector`. 평문 설정·소스·CLI 인자·GitHub Secrets에는 넣지 않는다. 공개키만 deployment/signing-public-key.txt와 제품 설정에 포함한다. 공통 업데이터의 별도 공개키는 selfUpdate에서만 사용한다.

암호화된 PEM과 암호는 서로 다른 안전한 오프라인 매체/암호 관리자에 백업한다. 다른 PC에는 숨김 입력으로 Windows 자격 증명 저장소에 암호를 복원하고 기존 PEM을 안전하게 이관한 뒤 `tools/sign_release.py init`으로 확인한다. 키와 암호 중 한쪽만 남아 있으면 임의 교체하지 않는다. 둘 다 잃으면 기존 공개키로 서명할 수 없으므로 신뢰할 수 있는 새 설치 패키지로 키를 교체한다.

권장 백업 명령은 `python tools/sign_release.py backup --backup-file D:/SecureBackup/shopping-collector.pem`이다. 새 백업 암호를 터미널 숨김 입력으로 두 번 받고 같은 개인키를 재암호화한다. 원래 자동 생성된 Vault 암호를 화면이나 파일로 내보내지 않는다. 새 배포 PC에서는 `python tools/sign_release.py restore --backup-file D:/SecureBackup/shopping-collector.pem`으로 복원한다. 숨김 입력한 암호로 백업을 해제하고 제품 공개키 일치를 확인한 뒤 새 로컬 암호/Vault 항목을 만든다. 기존 키가 있는 PC에는 덮어쓰지 않는다. 백업 암호는 별도 암호 관리자에 보관한다. 이 백업/타 PC 복원은 운영자의 암호 입력이 필요하므로 자동 검증 과정에서 실행하지 않았다.

## 한계

Windows x64만 지원. 관리자 승격·네트워크 공유·공용 쓰기 가능 설치 폴더는 미지원. PowerShell과 Windows 자격 증명 저장소는 OS 기본 구성이다. Ed25519 배포 서명은 유료 Authenticode 서명과 달라 SmartScreen 경고가 완전히 없어지지는 않는다. health check는 종료 코드 기반이며 UI 멈춤·늦은 크래시를 모두 감지하지 못한다. 실제 검증 기록은 VALIDATION.md에 구분한다.
