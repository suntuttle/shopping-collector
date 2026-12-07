"""Build-time retrieval of a reviewed official dependency, not a product update engine."""
import hashlib
import json
from pathlib import Path
import shutil
import sys
import zipfile

import requests

ROOT=Path(__file__).resolve().parents[1]


def download(url,path,checksum):
    if path.exists() and hashlib.sha256(path.read_bytes()).hexdigest()==checksum:return
    response=requests.get(url,timeout=120);response.raise_for_status()
    if hashlib.sha256(response.content).hexdigest()!=checksum:raise RuntimeError('Pinned dependency checksum mismatch')
    path.write_bytes(response.content)


def main():
    vendor=ROOT/'vendor';vendor.mkdir(exist_ok=True)
    record=json.loads((vendor/'updater-version.json').read_text())
    source=vendor/'source'
    download(record['sourceUrl'],vendor/'updater-source.zip',record['sourceSha256'])
    if not source.exists():
        temp=vendor/'source-extract';temp.mkdir(exist_ok=True)
        with zipfile.ZipFile(vendor/'updater-source.zip') as z:
            for member in z.infolist():
                if not (temp/member.filename).resolve().is_relative_to(temp.resolve()):raise RuntimeError('Unsafe source path')
            z.extractall(temp)
        folder=next(p for p in temp.iterdir() if p.is_dir())
        if not folder.resolve().is_relative_to(vendor.resolve()) or not source.resolve().is_relative_to(vendor.resolve()):raise RuntimeError('Unsafe dependency destination')
        shutil.move(str(folder),str(source))
    sys.path.insert(0,str(source))
    from universal_updater.engine import verify_manifest
    base='https://github.com/suntuttle/UniversalUpdater/releases/download/v'+record['version']+'/'
    raw=requests.get(base+'update-manifest.json',timeout=60);raw.raise_for_status()
    sig=requests.get(base+'update-manifest.json.sig',timeout=60);sig.raise_for_status()
    manifest=verify_manifest(raw.content,sig.content,dict(appId='io.github.suntuttle.universal-updater',publicKeys=[record['signaturePublicKey']],
        preserve=[],configPath=vendor/'not-installed.json',root=vendor,maxFiles=1000))
    archive=vendor/f"universal-updater-{record['version']}-win-x64.zip"
    download(record['packageUrl'],archive,record['packageSha256'])
    target=vendor/('UniversalUpdater-'+record['version'])
    with zipfile.ZipFile(archive) as z:
        for member in z.infolist():
            if not (target/member.filename).resolve().is_relative_to(target.resolve()):raise RuntimeError('Unsafe package path')
        z.extractall(target)
    expected=next(c['files']['universal-updater.exe'] for c in manifest['components'] if 'universal-updater.exe' in c['files'])
    digest=hashlib.sha256((target/'universal-updater.exe').read_bytes()).hexdigest()
    if digest!=expected or digest!=record['executableSha256']:raise RuntimeError('Signed official EXE mismatch')
    print('Official UniversalUpdater dependency verified:',record['version'])


if __name__=='__main__':main()
