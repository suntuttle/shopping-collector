"""Invocation glue only; all update/install/rollback work belongs to UniversalUpdater."""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys

APP_ID='io.github.suntuttle.shopping-collector'


def managed_paths():
    if not getattr(sys,'frozen',False):return None
    root=Path(sys.executable).resolve().parent.parent
    return root/'Updater/universal-updater.exe',root/'Updater/updater.config.json'


def supervised(updater):
    import psutil
    expected=Path(updater).resolve()
    for parent in psutil.Process().parents():
        try:
            if Path(parent.exe()).resolve()==expected:return True
        except (psutil.NoSuchProcess,psutil.AccessDenied):continue
    return False


def bootstrap(argv):
    """A direct packaged EXE launch must re-enter the official run contract."""
    paths=managed_paths()
    if paths is None:return None,argv
    updater,config=paths
    if not updater.is_file() or not config.is_file():
        raise RuntimeError('최초 설치 패키지를 전체 압축 해제한 뒤 설치해 주세요. Updater 폴더가 필요합니다.')
    if supervised(updater):
        forwarded=os.environ.pop('SHOPCOLLECTOR_LAUNCH_ARGS',None)
        arguments=json.loads(forwarded) if forwarded else argv
        if not isinstance(arguments,list) or not all(isinstance(v,str) for v in arguments):
            raise ValueError('잘못된 실행 인자입니다.')
        return None,[v for v in arguments if v!='--updater-child']
    # A short-lived bootstrap must exit before run checks the configured processes.
    # The PowerShell waiter lives outside installDir and only invokes official CLI.
    import psutil
    from .core import ProcessLock,default_home
    home=Path(argv[argv.index('--home')+1]) if '--home' in argv else default_home()
    home.mkdir(parents=True,exist_ok=True)
    try:
        with ProcessLock(home,'app'):pass
    except RuntimeError:
        (home/'show.request').touch();return 0,[]
    parent=psutil.Process()
    bootloader=parent.parent()
    if bootloader and Path(bootloader.exe()).resolve()==Path(sys.executable).resolve():parent=bootloader
    env=dict(os.environ);env['SHOPCOLLECTOR_LAUNCH_ARGS']=json.dumps([v for v in argv if v!='--updater-child'])
    env['PYINSTALLER_RESET_ENVIRONMENT']='1'
    powershell=Path(os.environ['SystemRoot'])/'System32/WindowsPowerShell/v1.0/powershell.exe'
    subprocess.Popen([str(powershell),'-NoProfile','-ExecutionPolicy','Bypass','-WindowStyle','Hidden',
                      '-File',str(config.parent.parent/'App/Update.ps1'),'-Mode','run','-SupervisorId',str(parent.pid),
                      '-SupervisorStarted',str(parent.create_time())],env=env,shell=False,
                     creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
    return 0,[]


def startup_command(background=True):
    return [sys.executable,*(['--background'] if background else [])]


def handoff(home):
    """Launch an external waiter; never wait for an updater while holding its lock."""
    import psutil
    paths=managed_paths()
    if paths is None:raise RuntimeError('업데이트는 설치 패키지에서 실행한 프로그램에서 사용할 수 있습니다.')
    updater,config=paths
    supervisors=[]
    for parent in psutil.Process().parents():
        try:
            if Path(parent.exe()).resolve()==updater.resolve():supervisors.append(parent)
        except (psutil.NoSuchProcess,psutil.AccessDenied):continue
    if not supervisors:raise RuntimeError('공식 업데이터를 통해 다시 실행해 주세요.')
    parent=supervisors[-1]
    powershell=Path(os.environ['SystemRoot'])/'System32/WindowsPowerShell/v1.0/powershell.exe'
    env=dict(os.environ);env['SHOPCOLLECTOR_LAUNCH_ARGS']=json.dumps(['--home',str(Path(home).resolve())]);env['PYINSTALLER_RESET_ENVIRONMENT']='1'
    return subprocess.Popen([str(powershell),'-NoProfile','-ExecutionPolicy','Bypass','-WindowStyle','Hidden',
                             '-File',str(config.parent.parent/'App/Update.ps1'),'-SupervisorId',str(parent.pid),
                             '-SupervisorStarted',str(parent.create_time())],env=env,shell=False,
                            creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
