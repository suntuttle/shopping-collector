"""Acceptance checks against this product's actual package and official dependency.

No developer data or installed shortcuts are modified. Fault injection uses the
unmodified pinned official SDK; process/network checks use its distributed EXE.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT),str(ROOT/'vendor/source')]
from shopcollector import __version__
from universal_updater.config import load
from universal_updater.engine import Engine,verify_manifest
from universal_updater.safety import UpdateError,atomic_json


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--live',action='store_true');args=parser.parse_args()
    temp=Path(tempfile.mkdtemp(prefix='shopping-updater-acceptance-'))
    package=ROOT/f'staging/{__version__}/Product';assets=ROOT/'release-assets';passed=[]
    def fixture(name):
        product=temp/name;shutil.copytree(package,product)
        c=load(product/'Updater/updater.config.json');root=c['root']
        (root/'data').mkdir();(root/'data/keep.txt').write_text('user-owned')
        (root/'settings').mkdir();(root/'settings/keep.json').write_text('{"preserved":true}')
        return product,c
    def cli(product,*command,env=None,timeout=120):
        if env is None:env=dict(os.environ,SHOPCOLLECTOR_LAUNCH_ARGS=json.dumps(['--home',str(temp/'fallback-home'),'--background','--smoke-seconds','2']))
        return subprocess.run([str(product/'Updater/universal-updater.exe'),*command,'--config',str(product/'Updater/updater.config.json')],
                              env=env,capture_output=True,text=True,encoding='utf-8',errors='replace',timeout=timeout,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
    def manifest(c):return verify_manifest((assets/'update-manifest.json').read_bytes(),(assets/'update-manifest.json.sig').read_bytes(),c)
    def fetch(name):return (assets/name).read_bytes()
    product,c=fixture('local');engine=Engine(c);m=manifest(c)
    assert cli(product,'validate').returncode==0;passed.append('distributed_exe_config_schema')
    assert c['selfUpdate']['appId']=='io.github.suntuttle.universal-updater'
    assert c['selfUpdate']['publicKeys']!=c['publicKeys'];passed.append('separate_app_and_updater_trust')
    try:verify_manifest((assets/'update-manifest.json').read_bytes()+b' ',(assets/'update-manifest.json.sig').read_bytes(),c)
    except UpdateError:passed.append('tampered_manifest_rejected')
    else:raise AssertionError('tampered signature accepted')
    before=hashlib.sha256((c['root']/'ShoppingCollector.exe').read_bytes()).hexdigest()
    with engine.locked():
        try:engine.apply(m,lambda name:fetch(name)+b'tampered')
        except UpdateError:passed.append('tampered_component_rejected_before_replacement')
        else:raise AssertionError('tampered asset accepted')
    assert hashlib.sha256((c['root']/'ShoppingCollector.exe').read_bytes()).hexdigest()==before
    (c['root']/'docs/UPDATES.md').write_text('baseline documentation')
    original_replace=os.replace;failed=[False]
    def fail_once(source,destination):
        if Path(destination)==c['root']/'docs/UPDATES.md' and 'staging' in Path(source).parts and not failed[0]:
            failed[0]=True;raise OSError('injected replacement failure')
        return original_replace(source,destination)
    with engine.locked():
        with patch('universal_updater.engine.os.replace',side_effect=fail_once):
            try:engine.apply(m,fetch)
            except OSError:pass
            else:raise AssertionError('replacement failure not observed')
    assert (c['root']/'docs/UPDATES.md').read_text()=='baseline documentation'
    assert json.loads(engine.journal.read_text())['status']=='rolled-back';passed.append('replacement_failure_rollback_actual_product_files')
    # Simulate an interrupted transaction using the actual successful backup.
    with engine.locked():engine.apply(m,fetch)
    journal=json.loads(engine.journal.read_text());journal['status']='installing';atomic_json(engine.journal,journal)
    assert cli(product,'run',env=dict(os.environ,SHOPCOLLECTOR_LAUNCH_ARGS=json.dumps(['--home',str(temp/'recover-home'),'--check']))).returncode==0
    assert json.loads(engine.journal.read_text())['status']=='rolled-back'
    assert (c['root']/'docs/UPDATES.md').read_text()=='baseline documentation';passed.append('interrupted_install_recovered_by_distributed_exe')
    assert (c['root']/'data/keep.txt').read_text()=='user-owned';passed.append('preserved_install_tree_user_files')
    # Run the real packaged Tk app under the real common supervisor.
    product,c=fixture('runtime');home=temp/'runtime-home'
    env=dict(os.environ,SHOPCOLLECTOR_LAUNCH_ARGS=json.dumps(['--home',str(home),'--background','--smoke-seconds','45']))
    process=subprocess.Popen([str(product/'Updater/universal-updater.exe'),'run','--config',str(product/'Updater/updater.config.json')],env=env,stdout=subprocess.PIPE,stderr=subprocess.PIPE,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
    deadline=time.monotonic()+40
    while not (home/'orders.sqlite3').exists() and process.poll() is None and time.monotonic()<deadline:time.sleep(.2)
    assert (home/'orders.sqlite3').exists(),'real application did not initialize'
    assert cli(product,'run').returncode==1;passed.append('second_run_blocked_during_real_app_lifetime')
    assert cli(product,'update').returncode==1;passed.append('update_blocked_during_real_app_lifetime')
    assert process.wait(timeout=90)==0;passed.append('real_app_launch_and_supervised_clean_exit')
    # Direct user EXE launches also re-enter the official run contract.
    direct_home=temp/'direct-home'
    direct=subprocess.run([str(c['root']/'ShoppingCollector.exe'),'--home',str(direct_home),'--background','--smoke-seconds','2'],timeout=30)
    deadline=time.monotonic()+35
    while not (direct_home/'orders.sqlite3').exists() and time.monotonic()<deadline:time.sleep(.2)
    assert direct.returncode==0 and (direct_home/'orders.sqlite3').exists();passed.append('direct_exe_delegates_to_official_supervisor')
    if args.live:
        product,c=fixture('github-full');(c['root']/'docs/UPDATES.md').write_text('live baseline')
        home=temp/'github-home';env=dict(os.environ,SHOPCOLLECTOR_LAUNCH_ARGS=json.dumps(['--home',str(home),'--background','--smoke-seconds','4']))
        check=cli(product,'check');assert check.returncode==0,check.stderr
        assert json.loads(check.stdout)['version']==__version__;passed.append('github_signed_manifest_download')
        result=cli(product,'update','--restart',env=env,timeout=180);assert result.returncode==0,result.stderr
        expected_sequence=json.loads((ROOT/'deployment/release.json').read_text())['sequence']
        state=json.loads((c['root']/'.updater/state.json').read_text());assert state['sequence']==expected_sequence and set(state['components'])=={'app','docs'}
        assert (home/'orders.sqlite3').exists();passed.append('github_full_update_and_actual_app_restart')
        assert (c['root']/'data/keep.txt').read_text()=='user-owned';passed.append('github_update_preserves_user_files')
        assert cli(product,'rollback').returncode==0
        assert (c['root']/'docs/UPDATES.md').read_text()=='live baseline';passed.append('distributed_exe_local_rollback')
        product,c=fixture('github-docs');app_hash=hashlib.sha256((c['root']/'ShoppingCollector.exe').read_bytes()).hexdigest()
        (c['root']/'docs/UPDATES.md').write_text('old docs')
        result=cli(product,'update','--component','docs');assert result.returncode==0,result.stderr
        state=json.loads((c['root']/'.updater/state.json').read_text());assert set(state['components'])=={'docs'}
        assert hashlib.sha256((c['root']/'ShoppingCollector.exe').read_bytes()).hexdigest()==app_hash;passed.append('github_independent_docs_update')
        assert cli(product,'self-update','--tag','v1.0.0').returncode==0
        deadline=time.monotonic()+120
        while time.monotonic()<deadline:
            status=product/'Updater/.updater/journal.json'
            if status.exists() and json.loads(status.read_text()).get('status')=='committed':break
            time.sleep(.5)
        assert status.exists() and json.loads(status.read_text())['status']=='committed';passed.append('actual_official_self_update_worker_commit')
    report={'version':__version__,'live':args.live,'passed':passed,'isolatedRoot':str(temp),'limitations':['Fault injection uses the pinned official SDK with actual product files; no physical power-loss test.','Developer production data and installed shortcuts were not modified.']}
    target=assets/('validation-live.json' if args.live else 'validation-local.json');target.write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    print(json.dumps({'passed':len(passed),'checks':passed},ensure_ascii=False))


if __name__=='__main__':main()
