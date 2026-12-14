import hashlib
import json
from pathlib import Path
import subprocess
import sys
import requests

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from shopcollector import __version__


def main():
    release=json.loads((ROOT/'deployment/release.json').read_text())
    if release['version']!=__version__:raise RuntimeError('Release/application version mismatch')
    # Publishing policy belongs here, not in a second product update engine.
    latest=requests.get('https://api.github.com/repos/'+release['repository']+'/releases/latest',timeout=30)
    if latest.status_code==200:
        sys.path.insert(0,str(ROOT/'vendor/source'))
        from universal_updater.github import GitHub
        from universal_updater.config import load
        from universal_updater.engine import verify_manifest
        config=load(ROOT/f'staging/{__version__}/Product/Updater/updater.config.json')
        github=GitHub(config);remote=latest.json()
        previous=verify_manifest(github.asset(remote,'update-manifest.json',4*1024**2),github.asset(remote,'update-manifest.json.sig',1024),config)
        if release['sequence']<=previous['sequence']:raise RuntimeError('Increase sequence before signing another release; published sequence reuse is forbidden.')
    elif latest.status_code!=404:latest.raise_for_status()
    subprocess.run([sys.executable,str(ROOT/'tools/sign_release.py'),'release','--app-id',release['appId'],
                    '--version',__version__,'--sequence',str(release['sequence']),
                    '--component','app='+str(ROOT/'staging/components/app'),
                    '--component','docs='+str(ROOT/'staging/components/docs'),
                    '--output',str(ROOT/'release-assets')],check=True)
    sys.path.insert(0,str(ROOT/'vendor/source'))
    from universal_updater.config import load
    from universal_updater.engine import verify_manifest
    config=load(ROOT/f'staging/{__version__}/Product/Updater/updater.config.json')
    assets=ROOT/'release-assets'
    verify_manifest((assets/'update-manifest.json').read_bytes(),(assets/'update-manifest.json.sig').read_bytes(),config)
    names=['app.zip','docs.zip','update-manifest.json','update-manifest.json.sig',f'ShoppingCollector-{__version__}-win-x64.zip']
    (assets/'SHA256SUMS').write_text(''.join(hashlib.sha256((assets/name).read_bytes()).hexdigest()+'  '+name+'\n' for name in names),encoding='ascii')
    print('Signed release verified; ready for a draft release.')


if __name__=='__main__':main()
