"""Persistent local fulfilment stages, independent of marketplace order status."""
from __future__ import annotations

import hashlib
import json
import shutil
import uuid
from pathlib import Path

from .core import Order, ProcessLock, stamp
from .excel import order_problems

STAGES = {'new':'신규주문', 'waiting':'출고대기', 'hold':'출고보류',
          'invoice':'운송장 입력', 'complete':'출고완료', 'shipping':'배송중',
          'attention':'확인 필요'}


class Workflow:
    def __init__(self, service):
        self.service = service
        self.db = service.db
        with self.db.connect() as c:
            c.executescript('''
                CREATE TABLE IF NOT EXISTS fulfilment(
                    order_pk INTEGER PRIMARY KEY, stage TEXT NOT NULL,
                    previous TEXT NOT NULL DEFAULT 'waiting', updated TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS invoice_imports(
                    id TEXT PRIMARY KEY,path TEXT NOT NULL,original TEXT NOT NULL,
                    digest TEXT NOT NULL,at TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS invoice_assignments(
                    order_pk INTEGER PRIMARY KEY,import_id TEXT NOT NULL,
                    tracking TEXT NOT NULL,sheet TEXT NOT NULL,row_number INTEGER NOT NULL);
            ''')

    def rows(self):
        with self.db.connect() as c:
            stages={r['order_pk']:dict(r) for r in c.execute('SELECT * FROM fulfilment')}
            invoices={r['order_pk']:dict(r) for r in c.execute('SELECT * FROM invoice_assignments')}
        result=[]
        for record in self.db.orders():
            order=Order(**json.loads(record['data']))
            stage=stages.get(record['id'],{}).get('stage', 'waiting' if record['exported'] else 'new')
            queue='new' if stage=='new' else 'outbound' if stage in ('waiting','hold','invoice') else 'delivery'
            shipped=record['ship_state']=='confirmed' or bool(order.tracking)
            problems=order_problems(order)
            if not order.ready and not shipped:problems.append('쇼핑몰 출고 불가 상태')
            if self.db.get_state('changed:'+str(record['id'])):problems.append('엑셀 출력 후 주문정보 변경')
            if self.db.get_state('needs_refresh:'+str(record['id'])):problems.append('최신 주문 상태 재확인 필요')
            if record['ship_state'] in ('sending','submitted','uncertain'):
                stage='attention';queue='delivery';problems.append('운송장 전송 반영 재확인 필요')
            elif shipped:
                stage='shipping';queue='delivery'
            elif problems:stage='attention'
            invoice=invoices.get(record['id'])
            result.append({**record,'order':order,'stage':stage,'queue':queue,'problems':problems,
                           'invoice':invoice,'tracking':record['sent_tracking'] or order.tracking or (invoice['tracking'] if invoice else '')})
        return result

    def transition(self, ids, action):
        ids=set(ids)
        if not ids:raise ValueError('처리할 주문을 선택해 주세요.')
        with ProcessLock(self.service.home):
            rows=[r for r in self.rows() if r['id'] in ids]
            if len(rows)!=len(ids):raise ValueError('선택 주문을 다시 조회해 주세요.')
            allowed={'dispatch':{'new'},'hold':{'waiting'},'release':{'hold'},
                     'complete':{'invoice'},'undo':{'waiting'}}
            target={'dispatch':'waiting','hold':'hold','release':'waiting',
                    'complete':'complete','undo':'new'}
            if action not in allowed:raise ValueError('지원하지 않는 출고 작업입니다.')
            for r in rows:
                if r['stage'] not in allowed[action]:
                    raise ValueError(f"주문 {r['order_id']}: {STAGES[r['stage']]} 상태에서는 처리할 수 없습니다.")
                if action=='complete' and not r['invoice']:raise ValueError('운송장을 먼저 입력해 주세요.')
            with self.db.connect() as c:
                for r in rows:
                    c.execute('INSERT INTO fulfilment(order_pk,stage,updated) VALUES(?,?,?) '
                              'ON CONFLICT(order_pk) DO UPDATE SET stage=excluded.stage,updated=excluded.updated',
                              (r['id'],target[action],stamp()))
            self.service.log(f"{ {'dispatch':'출고지시','hold':'출고보류','release':'보류 해제','complete':'출고완료','undo':'출고지시 취소'}[action]} {len(rows)}건 (내부 작업 상태)")
        return len(rows)

    def export(self, ids, reexport=False):
        ids=set(ids)
        if not ids:raise ValueError('엑셀로 출력할 출고대기 주문을 선택해 주세요.')
        rows=[r for r in self.rows() if r['id'] in ids]
        if len(rows)!=len(ids) or any(r['stage']!='waiting' for r in rows):
            raise ValueError('출고대기 주문만 엑셀로 출력할 수 있습니다.')
        if not reexport and any(r['exported'] for r in rows):
            raise ValueError('이미 출력한 주문이 포함되어 있습니다. 다시 출력 메뉴를 사용해 주세요.')
        return self.service.export(sorted(ids),reexport=reexport)

    def preview_import(self, source):
        folder=Path(self.service.home)/'송장보관'
        folder.mkdir(parents=True,exist_ok=True)
        ident=uuid.uuid4().hex
        path=folder/(ident+'.xlsx')
        shutil.copy2(source,path)
        try:
            rows=self.service.preview(path)
        except Exception:
            path.unlink(missing_ok=True)
            raise
        return {'id':ident,'path':str(path),'original':Path(source).name,
                'digest':hashlib.sha256(path.read_bytes()).hexdigest(),'rows':rows}

    def accept_import(self, manifest):
        with ProcessLock(self.service.home):
            path=Path(manifest['path'])
            if hashlib.sha256(path.read_bytes()).hexdigest()!=manifest['digest']:
                raise ValueError('송장 파일이 변경되었습니다. 다시 불러와 주세요.')
            rows=self.service.preview(path)
            current={r['id']:r for r in self.rows()}
            accepted=[r for r in rows if r.status=='등록 가능' and current[r.pk]['stage'] in ('waiting','invoice')]
            if not accepted:raise ValueError('입력 가능한 출고대기 주문이 없습니다. 출고지시와 주문 엑셀 출력을 먼저 진행해 주세요.')
            with self.db.connect() as c:
                c.execute('INSERT INTO invoice_imports VALUES(?,?,?,?,?)',
                          (manifest['id'],str(path),manifest['original'],manifest['digest'],stamp()))
                for r in accepted:
                    c.execute('INSERT INTO invoice_assignments VALUES(?,?,?,?,?) ON CONFLICT(order_pk) DO UPDATE SET '
                              'import_id=excluded.import_id,tracking=excluded.tracking,sheet=excluded.sheet,row_number=excluded.row_number',
                              (r.pk,manifest['id'],r.tracking,r.sheet,r.row))
                    c.execute('INSERT INTO fulfilment(order_pk,stage,updated) VALUES(?,?,?) '
                              "ON CONFLICT(order_pk) DO UPDATE SET stage='invoice',updated=excluded.updated",(r.pk,'invoice',stamp()))
            self.service.log(f"배송정보 입력 {len(accepted)}건: {manifest['original']} (쇼핑몰 전송 전)")
            return len(accepted)

    def send(self, ids):
        ids=set(ids)
        if not ids:raise ValueError('운송장을 전송할 출고완료 주문을 선택해 주세요.')
        rows=[r for r in self.rows() if r['id'] in ids]
        if len(rows)!=len(ids) or any(r['stage']!='complete' or not r['invoice'] for r in rows):
            raise ValueError('운송장 입력 후 출고완료 처리한 주문만 전송할 수 있습니다.')
        groups={}
        for r in rows:groups.setdefault(r['invoice']['import_id'],[]).append(r['id'])
        manifests=[]
        with self.db.connect() as c:
            for ident, selected in groups.items():
                manifest=c.execute('SELECT * FROM invoice_imports WHERE id=?',(ident,)).fetchone()
                if not manifest or hashlib.sha256(Path(manifest['path']).read_bytes()).hexdigest()!=manifest['digest']:
                    raise ValueError('보관한 송장 파일이 없거나 변경되었습니다. 배송정보를 다시 확인해 주세요.')
                manifests.append((dict(manifest),selected))
        results=[]
        for manifest, selected in manifests:
            result,report=self.service.register(manifest['path'],ids=selected)
            results.extend(result)
            self.service.log('송장 전송 결과: '+str(report))
        return results
