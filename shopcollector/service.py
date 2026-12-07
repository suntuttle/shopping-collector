from __future__ import annotations

import json
import re
import time
import uuid
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path

from .connectors import ApiError, UncertainError, connector
from .core import CHANNELS, Database, KST, Order, ProcessLock, Settings, now, stamp
from .excel import export_orders, order_export_path, order_problems, read_invoices, write_report
from .export_layout import column_value, order_values, validate_layout
from .manual_orders import is_manual


def normal(value):
    return re.sub(r'[\s-]', '', value)


def same_fulfilment(a, b):
    return (a.channel == b.channel and a.item_id == b.item_id and a.quantity == b.quantity
            and a.receiver == b.receiver and normal(a.phone) == normal(b.phone)
            and normal(a.postcode) == normal(b.postcode) and normal(a.address) == normal(b.address)
            and a.product == b.product and a.option == b.option)


class Service:
    def __init__(self, home, factory=None, notify=None):
        self.home = Path(home)
        self.settings = Settings(home)
        self.db = Database(self.home/'orders.sqlite3')
        self.factory = factory or connector
        self.notify = notify or (lambda text: None)

    def log(self, message, level='INFO'):
        self.db.event(message, level)
        self.notify(message)

    def api(self, channel):
        return self.factory(channel, self.settings)

    def collect(self, channels=None, days=None, auto_export=True, scheduled=False):
        with ProcessLock(self.home):
            end = now()
            channels = channels or [c for c in CHANNELS if self.settings.data['enabled'].get(c)]
            if not channels:
                raise ValueError('설정에서 수집할 쇼핑몰을 활성화해 주세요.')
            summaries = []
            succeeded = []
            apis = {}
            refresh_failed = set()
            for channel in channels:
                try:
                    api = self.api(channel)
                    apis[channel] = api
                    saved = self.db.get_state('cursor:'+channel)
                    start = end-timedelta(days=int(days or self.settings.data['lookback_days']))
                    if saved and days is None:
                        start = min(datetime.fromisoformat(saved)-timedelta(minutes=10), end-timedelta(hours=24))
                    if end-start > timedelta(days=90):
                        raise ApiError('90일 이상 수집 공백이 있습니다. 기간을 지정해 누락분을 나누어 수집해 주세요.')
                    self.log(f'{CHANNELS[channel]} 주문 조회 중')
                    count, fresh = 0, 0
                    for o in api.fetch(start, end):
                        _, new = self.db.upsert(o)
                        count += 1
                        fresh += int(new)
                    # Refresh open rows even if their payment date is outside today's window.
                    for row in self.db.orders():
                        if row['channel'] != channel:
                            continue
                        sent = self.db.shipment(row['id'])
                        if sent and sent['state'] == 'confirmed':
                            continue
                        old = Order(**json.loads(row['data']))
                        if not old.ready and not row['exported'] and not self.db.get_state('needs_refresh:'+str(row['id'])):
                            continue
                        try:
                            current = api.detail(old)
                        except ApiError as e:
                            # Missing/claim orders must never remain eligible for output.
                            old.ready = False
                            self.db.upsert(old)
                            self.db.set_state('needs_refresh:'+str(row['id']), '1')
                            refresh_failed.add(channel)
                            self.log(f"연결번호 {row['alias']} 최신 상태 확인 보류: {self.safe_error(e)}", 'WARNING')
                            continue
                        self.db.upsert(current)
                        with self.db.connect() as c:
                            c.execute('DELETE FROM state WHERE key=?',('needs_refresh:'+str(row['id']),))
                        baseline = Order(**json.loads(row.get('export_data') or row['data']))
                        if row['exported'] and not same_fulfilment(baseline, current):
                            self.log(f"{CHANNELS[channel]} 연결번호 {row['alias']}: 출력 후 주소·상품·수량 변경, 송장 등록 시 차단", 'WARNING')
                            self.db.set_state('changed:'+str(row['id']), '1')
                    self.db.set_state('cursor:'+channel, end.isoformat())
                    self.db.set_state('last_ok:'+channel, stamp())
                    succeeded.append(channel)
                    message = f'{CHANNELS[channel]}: 조회 {count}건 / 신규 {fresh}건'
                    summaries.append(message)
                    self.log(message)
                except Exception as e:
                    message = f'{CHANNELS[channel]} 수집 실패: {self.safe_error(e)}'
                    summaries.append(message)
                    self.log(message, 'ERROR')
            output = None
            prepare_failed = set()
            exclude_ids = set()
            if auto_export and succeeded:
                for row in self.db.orders(pending=True):
                    if row['channel'] not in succeeded:
                        continue
                    try:
                        prepared = apis[row['channel']].prepare(Order(**json.loads(row['data'])))
                        self.db.upsert(prepared)
                    except Exception as e:
                        prepare_failed.add(row['channel'])
                        exclude_ids.add(row['id'])
                        self.log(f"연결번호 {row['alias']} 발주 확인/출력 보류: {self.safe_error(e)}", 'ERROR')
                output = self._export(succeeded, exclude_ids=exclude_ids)
            if scheduled:
                for channel in succeeded:
                    if channel not in prepare_failed and channel not in refresh_failed:
                        self.db.set_state('schedule:'+channel, end.date().isoformat())
            return {'messages': summaries, 'output': str(output) if output else None, 'successful_channels': succeeded}

    def safe_error(self, e):
        # Never surface requests repr, a URL containing credentials, or full raw JSON.
        if isinstance(e, (ApiError, ValueError, RuntimeError, PermissionError, OSError)):
            text = str(e)
        else:
            text = f'{type(e).__name__}: API 응답 구조 또는 프로그램 처리 확인 필요'
        for c in CHANNELS:
            for value in self.settings.credentials(c).values():
                if value:
                    text = text.replace(str(value), '[인증정보]')
        return text[:400]

    def _recover_exports(self):
        with self.db.connect() as c:
            for batch in c.execute('SELECT * FROM batches').fetchall():
                reserved = c.execute("SELECT id FROM orders WHERE batch=? AND exported='reserved'", (batch['id'],)).fetchall()
                if not reserved:
                    continue
                if Path(batch['path']).is_file():
                    c.execute('UPDATE orders SET exported=? WHERE batch=?', (stamp(),batch['id']))
                else:
                    c.execute('UPDATE orders SET exported=NULL,batch=NULL WHERE batch=?', (batch['id'],))
                    c.execute('DELETE FROM export_identifiers WHERE batch=?',(batch['id'],))
                    c.execute('DELETE FROM batches WHERE id=?', (batch['id'],))

    def _export(self, channels, ids=None, reexport=False, exclude_ids=()):
        self._recover_exports()
        rows = [r for r in self.db.orders(pending=not reexport, ids=ids) if r['channel'] in channels and r['id'] not in exclude_ids]
        good = []
        for r in rows:
            o = Order(**json.loads(r['data']))
            issues = order_problems(o)
            if not o.ready:
                issues.append('출고 가능 상태 아님')
            if r.get('ship_state') in ('confirmed','submitted','uncertain','sending'):
                issues.append('송장 전송 이력 있음')
            if issues:
                self.log(f"연결번호 {r['alias']} 출력 제외: {', '.join(issues)}", 'WARNING')
            else:
                good.append(r)
        if not good:
            self.log('새로 출력할 출고 가능 주문이 없습니다.')
            return None
        batch = now().strftime('%Y%m%d_%H%M%S_')+uuid.uuid4().hex[:6]
        path = order_export_path(self.settings.data['output_dir'],batch)
        previous = [(r['exported'],r['batch'],r['export_data'],r['alias'],r['id']) for r in good]
        layout=validate_layout(self.settings.data.get('order_export_layout'))
        # Persist intent before saving. On a crash, an existing final file means already exported.
        with self.db.connect() as c:
            c.execute('INSERT INTO batches VALUES(?,?,?,?)', (batch, str(path), len(good), stamp()))
            for r in good:
                if reexport and r['exported']:
                    seq_row = c.execute('SELECT value FROM state WHERE key=?',('alias_seq',)).fetchone()
                    seq = int(seq_row['value'] if seq_row else '0') + 1
                    c.execute('INSERT INTO state VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value',('alias_seq',str(seq)))
                    r['alias'] = str(820000000000000000 + seq)
                c.execute("UPDATE orders SET exported='reserved',batch=?,export_data=data,alias=? WHERE id=?",(batch,r['alias'],r['id']))
                values=order_values(r,self.settings.data.get('nicknames',CHANNELS),
                                    amount=Decimal(json.loads(r['data'])['amount']) if self.settings.data['amount_mode']=='api' else Decimal(0),
                                    boxes=int(self.settings.data['boxes']))
                for column in layout:
                    if (column['key'] in ('order_id','item_id') or column.get('second_key') in ('order_id','item_id')
                            or ''.join(column['header'].split())=='쇼핑몰주문번호'):
                        value=str(column_value(column,values)).strip()
                        if value:c.execute('INSERT OR IGNORE INTO export_identifiers VALUES(?,?,?)',(batch,r['id'],value))
        try:
            export_orders(good, self.settings.data['output_dir'], self.settings.data['amount_mode'], int(self.settings.data['boxes']), batch,
                          nicknames=self.settings.data.get('nicknames', CHANNELS),layout=self.settings.data.get('order_export_layout'),output_path=path)
        except Exception:
            with self.db.connect() as c:
                c.executemany('UPDATE orders SET exported=?,batch=?,export_data=?,alias=? WHERE id=?', previous)
                c.execute('DELETE FROM export_identifiers WHERE batch=?',(batch,))
                c.execute('DELETE FROM batches WHERE id=?', (batch,))
            raise
        with self.db.connect() as c:
            c.execute('UPDATE orders SET exported=? WHERE batch=?', (stamp(), batch))
            c.executemany('DELETE FROM state WHERE key=?', [('changed:'+str(r['id']),) for r in good])
        self.log(f'주문 엑셀 생성: {len(good)}건 — {path.name}')
        return path

    def export(self, ids=None, reexport=False):
        with ProcessLock(self.home):
            # Validate current state and freeze address by confirming the order before output.
            channels = [c for c in CHANNELS if self.settings.data['enabled'].get(c)]
            manual_channels={r['channel'] for r in self.db.orders(ids=ids) if is_manual(Order(**json.loads(r['data'])))}
            for row in self.db.orders(pending=not reexport, ids=ids):
                if is_manual(Order(**json.loads(row['data']))):continue
                if row['channel'] not in channels:
                    continue
                current = self.api(row['channel']).prepare(Order(**json.loads(row['data'])))
                self.db.upsert(current)
            return self._export(list(set(channels)|manual_channels), ids, reexport)

    def preview(self, path):
        return read_invoices(path, self.db, self.settings.data.get('nicknames', CHANNELS))

    def sync_orders(self, channels=None, ids=None):
        """Refresh already collected orders without collecting or confirming new ones."""
        with ProcessLock(self.home):
            channels = channels or [c for c in CHANNELS if self.settings.data['enabled'].get(c)]
            count = 0
            for row in self.db.orders(ids=ids):
                if row['channel'] not in channels:
                    continue
                try:
                    old = Order(**json.loads(row['data']))
                    if is_manual(old):continue
                    current = self.api(row['channel']).detail(old)
                    self.db.upsert(current)
                    baseline = Order(**json.loads(row.get('export_data') or row['data']))
                    with self.db.connect() as c:
                        c.execute('DELETE FROM state WHERE key=?', ('needs_refresh:'+str(row['id']),))
                        if same_fulfilment(baseline, current):
                            c.execute('DELETE FROM state WHERE key=?', ('changed:'+str(row['id']),))
                    if row['exported'] and not same_fulfilment(baseline, current):
                        self.db.set_state('changed:'+str(row['id']), '1')
                    count += 1
                except Exception as e:
                    self.db.set_state('needs_refresh:'+str(row['id']), '1')
                    self.log(f"{CHANNELS[row['channel']]} 주문 동기화 실패: {self.safe_error(e)}", 'ERROR')
            self.log(f'주문 동기화 완료 {count}건')
            return count

    def register(self, path, ids=None):
        with ProcessLock(self.home):
            rows = self.preview(path)  # Always re-read and revalidate the actual file.
            apis = {}
            groups = {}
            for r in rows:
                if r.status != '등록 가능':
                    continue
                old = Order(**json.loads(self.db.get_order(r.pk)['data']))
                if is_manual(old):
                    r.status='수동 처리 필요';r.message='엑셀 수동 주문입니다. 쇼핑몰에서 운송장을 직접 등록해 주세요.'
                    continue
                if r.channel == 'coupang':
                    key = ('coupang', str(old.raw['sheet']['shipmentBoxId']))
                elif r.channel == '11st':
                    key = ('11st', str(old.raw.get('dlvNo') or r.pk))
                else:
                    key = (r.channel,r.pk)
                groups.setdefault(key, []).append(r)
            if ids is not None:
                selected = set(ids)
                for group in groups.values():
                    members = {r.pk for r in group}
                    if members & selected and not members <= selected:
                        raise ValueError('같은 배송번호의 주문을 모두 선택해 주세요. 묶음배송 일부만 전송할 수 없습니다.')
                groups = {key:group for key,group in groups.items() if any(r.pk in selected for r in group)}
                rows = [r for r in rows if r.pk in selected]
            for key, group in groups.items():
                channel = key[0]
                try:
                    if not self.settings.data['enabled'].get(channel):
                        raise ApiError('설정에서 해당 쇼핑몰이 비활성화되어 있습니다.')
                    if channel not in apis:
                        apis[channel] = self.api(channel)
                    api = apis[channel]
                    current_orders = []
                    for r in group:
                        if self.db.get_state('changed:'+str(r.pk)):
                            raise ApiError('주문 엑셀 출력 후 주소·상품·수량이 변경되었습니다. 출고 내역을 확인해 주세요.')
                        record = self.db.get_order(r.pk)
                        old = Order(**json.loads(record.get('export_data') or record['data']))
                        current = api.prepare(old)
                        if current.tracking:
                            if current.tracking == r.tracking:
                                self.db.set_shipment(r.pk,r.tracking,'confirmed','쇼핑몰에서 같은 송장번호 확인')
                                r.status, r.message = '등록 완료', '이미 같은 송장이 등록되어 있습니다.'
                                continue
                            raise ApiError('쇼핑몰에 다른 송장번호가 이미 등록되어 있습니다.')
                        if not current.ready:
                            raise ApiError('취소·클레임 또는 출고 불가능 상태입니다.')
                        if not same_fulfilment(old,current):
                            raise ApiError('수집 이후 주소·수량·상품이 변경되어 등록을 중단했습니다.')
                        self.db.upsert(current)
                        current_orders.append((r,current))
                    if not current_orders:
                        continue
                    if channel in ('coupang','11st') and len({r.tracking for r,o in current_orders}) != 1:
                        raise ApiError('같은 배송번호에 여러 송장이 있습니다. 분리배송은 확인 필요합니다.')
                    # Write-ahead state survives termination between API request and response handling.
                    for r,o in current_orders:
                        self.db.set_shipment(r.pk,r.tracking,'sending','전송 시작: 중단 시 반영 여부 재확인 필요')
                    try:
                        if channel in ('coupang','11st'):
                            api.ship_group([o for r,o in current_orders], current_orders[0][0].tracking)
                        else:
                            api.ship(current_orders[0][1], current_orders[0][0].tracking)
                    except UncertainError as e:
                        for r,o in current_orders:
                            self.db.set_shipment(r.pk,r.tracking,'uncertain',str(e))
                            r.status,r.message = '반영 확인 필요',str(e)
                        continue
                    except Exception as e:
                        # Even business-level partial failures may have applied some items.
                        for r,o in current_orders:
                            self.db.set_shipment(r.pk,r.tracking,'uncertain',self.safe_error(e))
                            r.status,r.message = '반영 확인 필요',self.safe_error(e)
                        continue
                    for r,o in current_orders:
                        self.db.set_shipment(r.pk,r.tracking,'submitted','API 접수 완료, 쇼핑몰 반영 확인 대기')
                        r.status,r.message = '반영 확인 필요','API 접수 완료, 쇼핑몰 반영 확인 대기'
                    if channel == 'kakao':
                        time.sleep(3.1)
                    for r,o in current_orders:
                        self._verify_row(r,api,o)
                except Exception as e:
                    for r in group:
                        if r.status == '등록 가능':
                            r.status,r.message = '등록 보류',self.safe_error(e)
                for r in group:
                    self.log(f'송장 연결번호 {r.alias}: {r.status} — {r.message}', 'INFO' if r.status == '등록 완료' else 'WARNING')
            report = Path(self.settings.data['output_dir'])/f'송장처리결과_{now():%Y%m%d_%H%M%S}_{uuid.uuid4().hex[:4]}.xlsx'
            write_report(rows,report)
            self.log(f'송장 결과 저장: {report.name}')
            return rows,report

    def _verify_row(self,r,api,old):
        try:
            current = api.detail(old)
            if current.tracking == r.tracking:
                self.db.set_shipment(r.pk,r.tracking,'confirmed','쇼핑몰에서 송장번호 반영 확인 완료')
                r.status,r.message = '등록 완료','쇼핑몰에서 송장번호 반영 확인 완료'
            elif current.tracking:
                r.status,r.message = '확인 필요','쇼핑몰에 다른 송장이 조회됩니다. 수동 확인 필요'
            else:
                r.status,r.message = '반영 확인 필요','아직 송장 반영이 조회되지 않습니다. 재확인 버튼을 사용해 주세요.'
        except Exception as e:
            r.status,r.message = '반영 확인 필요',self.safe_error(e)

    def reconcile(self):
        with ProcessLock(self.home):
            count = 0
            for row in self.db.orders():
                sent = self.db.shipment(row['id'])
                if not sent or sent['state'] not in ('sending','submitted','uncertain'):
                    continue
                try:
                    current = self.api(row['channel']).detail(Order(**json.loads(row['data'])))
                    if current.tracking == sent['tracking']:
                        self.db.set_shipment(row['id'],sent['tracking'],'confirmed','쇼핑몰에서 송장번호 반영 확인 완료')
                        count += 1
                    elif not current.tracking and current.ready and now()-datetime.fromisoformat(sent['updated']) > timedelta(minutes=10):
                        self.db.set_shipment(row['id'],sent['tracking'],'retryable','10분 경과 후 미반영 확인. 파일 업로드로 재시도 가능')
                    self.log(f"연결번호 {row['alias']} 송장 상태 재확인 완료")
                except Exception as e:
                    self.log(f"연결번호 {row['alias']} 재확인 실패: {self.safe_error(e)}",'ERROR')
            return f'송장 반영 확인 {count}건 완료'

    def due_channels(self, at=None):
        at = at or now()
        if not self.settings.data['schedule'] or at.strftime('%H:%M') < self.settings.data['time']:
            return []
        return [c for c in CHANNELS if self.settings.data['enabled'].get(c)
                and self.db.get_state('schedule:'+c) != at.date().isoformat()]
