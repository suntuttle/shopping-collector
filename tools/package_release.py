"""Assemble a clean first-install ZIP and independent app/docs component trees."""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import sys
import zipfile

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from shopcollector import __version__


def main():
    p=argparse.ArgumentParser();p.add_argument('--exe',type=Path,default=ROOT/'dist/app/ShoppingCollector.exe');args=p.parse_args()
    out=ROOT/'release-assets';out.mkdir(exist_ok=True)
    staging=ROOT/'staging'/__version__;product=staging/'Product'
    app=product/'App';updater=product/'Updater'
    app.mkdir(parents=True,exist_ok=True);updater.mkdir(parents=True,exist_ok=True)
    vendor=ROOT/'vendor/UniversalUpdater-1.0.0'
    record=json.loads((ROOT/'vendor/updater-version.json').read_text())
    binary=vendor/'universal-updater.exe'
    if hashlib.sha256(binary.read_bytes()).hexdigest()!=record['executableSha256']:raise RuntimeError('Pinned updater EXE hash mismatch')
    shutil.copy2(binary,updater/binary.name)
    shutil.copy2(vendor/'LICENSE',updater/'UNIVERSAL_UPDATER_LICENSE.txt')
    shutil.copy2(ROOT/'deployment/updater.config.json',updater/'updater.config.json')
    shutil.copytree(vendor/'schemas',updater/'schemas',dirs_exist_ok=True)
    shutil.copy2(ROOT/'vendor/updater-version.json',updater/'updater-version.json')
    shutil.copy2(args.exe,app/'ShoppingCollector.exe')
    (app/'Update.ps1').write_text((ROOT/'deployment/Update.ps1').read_text(encoding='utf-8'),encoding='utf-8-sig')
    docs=app/'docs';docs.mkdir(exist_ok=True)
    # v1.0.0 journals use the Windows locale when read: keep payload paths ASCII.
    shutil.copy2(ROOT/'사용설명서.txt',docs/'UserGuide.txt')
    old=docs/'사용설명서.txt'
    if old.exists():old.unlink()
    shutil.copy2(ROOT/'docs/UPDATES.md',docs/'UPDATES.md')
    (staging/'Install.ps1').write_text((ROOT/'deployment/Install.ps1').read_text(encoding='utf-8'),encoding='utf-8-sig')
    (staging/'설치.cmd').write_text('@echo off\r\npowershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0Install.ps1"\r\npause\r\n',encoding='ascii')
    (staging/'실행.cmd').write_text('@echo off\r\n"%~dp0Product\\Updater\\universal-updater.exe" run --config "%~dp0Product\\Updater\\updater.config.json"\r\n',encoding='ascii')
    target=out/f'ShoppingCollector-{__version__}-win-x64.zip'
    with zipfile.ZipFile(target,'w',zipfile.ZIP_DEFLATED) as z:
        for path in sorted(staging.rglob('*')):
            if path.is_file():z.write(path,path.relative_to(staging).as_posix())
    # Keep component files disjoint. The official publish tool performs signing.
    comp=ROOT/'staging/components';app_comp=comp/'app';docs_comp=comp/'docs/docs'
    app_comp.mkdir(parents=True,exist_ok=True);docs_comp.mkdir(parents=True,exist_ok=True)
    for name in ('ShoppingCollector.exe','Update.ps1'):shutil.copy2(app/name,app_comp/name)
    old=docs_comp/'사용설명서.txt'
    if old.exists():old.unlink()
    for path in docs.iterdir():shutil.copy2(path,docs_comp/path.name)
    print('First-install package:',target.name)


if __name__=='__main__':main()
