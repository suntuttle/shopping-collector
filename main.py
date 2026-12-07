from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from shopcollector.core import ProcessLock, default_home


def main():
    from shopcollector.updating import bootstrap
    status,arguments=bootstrap(sys.argv[1:])
    if status is not None:return status
    parser=argparse.ArgumentParser(description='쇼핑몰 주문 수집 및 우체국 송장 등록')
    parser.add_argument('--background',action='store_true')
    parser.add_argument('--home',type=Path,default=default_home())
    parser.add_argument('--collect',action='store_true',help='설정된 채널을 수집하고 엑셀을 생성한 후 종료')
    parser.add_argument('--check',action='store_true',help='설정·데이터베이스 무결성 확인 (API 호출 없음)')
    parser.add_argument('--updater-child',action='store_true',help=argparse.SUPPRESS)
    parser.add_argument('--smoke-seconds',type=float,default=0,help=argparse.SUPPRESS)
    args=parser.parse_args(arguments)
    args.home=args.home.resolve()
    args.home.mkdir(parents=True,exist_ok=True)
    if args.check or args.collect:
        from shopcollector.service import Service
        service=Service(args.home)
        if args.check:
            with service.db.connect() as c:
                result=c.execute('PRAGMA integrity_check').fetchone()[0]
            report={'database':result,'enabled':service.settings.data['enabled'],'schedule':service.settings.data['time'],
                    'template_exists':__import__('shopcollector.core',fromlist=['resource']).resource('templates/playauto_orders.xlsx').exists()}
            output=json.dumps(report,ensure_ascii=False)
        else:
            result=service.collect()
            output=json.dumps(result,ensure_ascii=False)
        if sys.stdout:
            print(output)
        (args.home/'last_check.json').write_text(output,encoding='utf-8')
        return
    try:
        lock=ProcessLock(args.home,'app')
        lock.__enter__()
    except RuntimeError:
        if not args.background:
            (args.home/'show.request').touch()
        return
    try:
        import tkinter as tk
        from shopcollector.app import App
        if sys.platform=='win32':
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID('ShoppingCollector.Desktop')
        root=tk.Tk()
        App(root,args.home,args.background)
        if args.smoke_seconds>0:root.after(int(args.smoke_seconds*1000),root.destroy)
        root.mainloop()
    finally:
        lock.__exit__()


if __name__=='__main__':
    try:
        sys.exit(main() or 0)
    except Exception as e:
        import traceback
        home=default_home()
        home.mkdir(parents=True,exist_ok=True)
        # Avoid raw exception payloads that may contain credentials or customer data.
        (home/'startup_error.txt').write_text(type(e).__name__+': 프로그램 시작 실패',encoding='utf-8')
        if sys.stderr:
            traceback.print_exc()
        else:
            import tkinter as tk
            from tkinter import messagebox
            root=tk.Tk()
            root.withdraw()
            messagebox.showerror('프로그램 시작 실패',f'{type(e).__name__}: 설정 파일 또는 실행 환경을 확인해 주세요.\n데이터 위치: {home}')
        sys.exit(1)
