"""Publisher-side privacy checks; never write or print matching private values."""
import argparse
import io
import json
import marshal
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import sys
import zipfile

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from shopcollector import __version__
from shopcollector.core import SecretStore,default_home


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--local-data',action='store_true');args=parser.parse_args()
    git=Path(os.environ.get('LOCALAPPDATA',''))/'ShoppingCollectorBuildTools/git/cmd/git.exe'
    if not git.is_file():git=Path('git')
    def command(*a):return subprocess.check_output([str(git),*a],cwd=ROOT)
    markers={}
    def add(value,kind,minimum=6):
        if isinstance(value,str) and len(value.strip())>=minimum:markers.setdefault(value.strip(),set()).add(kind)
    if args.local_data:
        home=default_home();db=home/'orders.sqlite3'
        if db.exists():
            c=sqlite3.connect(db.as_uri()+'?mode=ro',uri=True)
            for row in c.execute('SELECT data FROM orders'):
                data=json.loads(row[0])
                for field in ('order_id','item_id','phone','buyer_phone','address'):add(data.get(field),field)
                for field in ('buyer','receiver'):add(data.get(field),field,2)
                shipment=data.get('raw',{}).get('sheet',{}).get('shipmentBoxId')
                if shipment:add(str(shipment),'shipment_id')
            c.close()
        if (home/'credentials.dpapi').exists():
            for fields in SecretStore(home/'credentials.dpapi').load().values():
                for key,value in fields.items():
                    if key!='issuer':add(value,'credential:'+key)
    findings=[];checked=0
    signature=re.compile(rb'-----BEGIN (?:ENCRYPTED |RSA |EC )?PRIVATE KEY-----|gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{40,}')
    def check(name,blob):
        nonlocal checked
        checked+=1
        if signature.search(blob):findings.append({'location':name,'category':'private_key_or_token'})
        for marker,categories in markers.items():
            if marker.encode('utf-8') in blob or marker.encode('utf-16le') in blob:
                findings.append({'location':name,'category':sorted(categories)})
    paths=[p for p in command('ls-files','-z').decode().split('\0') if p]
    for name in paths:check('source:'+name,(ROOT/name).read_bytes())
    # Check all reachable historical blobs, not just the latest source tree.
    for entry in command('rev-list','--objects','--all').decode().splitlines():
        sha,*path=entry.split(' ',1)
        if command('cat-file','-t',sha).strip()==b'blob':check('history:'+(''.join(path) or sha),command('cat-file','blob',sha))
    from PyInstaller.archive.readers import CArchiveReader
    from openpyxl import load_workbook
    executable=ROOT/'dist/app/ShoppingCollector.exe';archive=CArchiveReader(str(executable))
    for name in archive.toc:
        if name=='main':check('embedded:main',archive.extract(name))
        if name.endswith('.pyz'):
            pyz=archive.open_embedded_archive(name)
            for module in pyz.toc:
                if module.startswith('shopcollector'):check('embedded:'+module,marshal.dumps(pyz.extract(module)))
        if name.lower().endswith('playauto_orders.xlsx'):
            wb=load_workbook(io.BytesIO(archive.extract(name)),read_only=True)
            if any(c.value is not None for row in wb['업로드 양식'].iter_rows(min_row=2) for c in row):findings.append({'location':'embedded:order_template','category':'populated_example_orders'})
            wb.close()
    for filename in ('app.zip','docs.zip',f'ShoppingCollector-{__version__}-win-x64.zip'):
        with zipfile.ZipFile(ROOT/'release-assets'/filename) as z:
            for member in z.infolist():
                check(filename+':'+member.filename,z.read(member))
                if member.filename.lower().endswith(('.dpapi','.sqlite3','.key')):findings.append({'location':filename+':'+member.filename,'category':'forbidden_user_or_secret_file'})
    result={'version':__version__,'checked_items':checked,'local_marker_count':len(markers),'findings':findings,
            'scope':'Tracked source, reachable Git history, app Python modules, embedded order template and release ZIP entries. Exact local values checked only when requested. Not a guarantee against unknown data or external downloaded copies.'}
    (ROOT/'release-assets/privacy-audit.json').write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    print(json.dumps({'checked_items':checked,'local_marker_count':len(markers),'findings':findings},ensure_ascii=False))
    if findings:raise SystemExit(1)


if __name__=='__main__':main()
