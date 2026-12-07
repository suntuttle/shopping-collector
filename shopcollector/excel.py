from __future__ import annotations

import json
import os
import re
import uuid
from copy import copy
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from pathlib import Path

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from .core import CHANNELS, Order, now, resource
from .export_layout import column_value, default_layout, order_values, validate_layout

HEADERS = ['쇼핑몰주문번호', '주문자명', '주문자휴대폰번호', '수령자명', '수령자휴대폰번호',
           '우편번호', '주소', '온라인 상품명', '옵션명', '주문수량', 'SKU코드(세트코드)', '금액', '박스수']


def text(value):
    if value is None:
        return ''
    if isinstance(value, float):
        if not value.is_integer():
            raise ValueError('번호 셀에 소수점이 포함되어 있습니다.')
        return str(int(value))
    return str(value).strip()


def identifier(cell):
    if cell.data_type == 'f':
        raise ValueError('번호 셀은 수식 대신 텍스트로 입력해 주세요.')
    value = text(cell.value)
    if cell.data_type == 'n' and len(value) > 15:
        raise ValueError('15자리 초과 번호가 숫자로 저장되어 손상 가능성이 있습니다. 원본에서 텍스트로 다시 내려받아 주세요.')
    if re.search(r'\d[.]\d+[eE][+-]?\d+', value):
        raise ValueError('지수 표기로 저장된 번호입니다. 원본 텍스트 번호가 필요합니다.')
    return value


def tracking_number(value):
    value = re.sub(r'[-\s]', '', value)
    if not re.fullmatch(r'[0-9]{13}', value):
        raise ValueError('우체국 운송장번호는 숫자 13자리여야 합니다.')
    return value


def put(cell, value):
    cell.value = value
    # Untrusted names/options beginning '=' remain literal strings, never formulas.
    if isinstance(value, str):
        cell.data_type = 's'


def save_atomic(wb, path):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name('.' + path.stem + '.' + uuid.uuid4().hex + '.xlsx')
    try:
        wb.save(tmp)
        os.replace(tmp, path)
    finally:
        wb.close()
        if tmp.exists():
            tmp.unlink()


def order_problems(o):
    issues = []
    for label, val in [('수령자', o.receiver), ('연락처', o.phone), ('주소', o.address), ('상품명', o.product)]:
        if not val or (label != '상품명' and '*' in val):
            issues.append(label + ' 누락/마스킹')
    if o.quantity <= 0:
        issues.append('출고 수량 없음')
    if not re.fullmatch(r'[0-9]{5,6}', re.sub(r'[-\s]', '', o.postcode)):
        issues.append('우편번호 확인 필요')
    return issues


def order_export_path(output_dir,batch):
    matched=re.match(r'^\d{8}_\d{6}',batch)
    timestamp=matched.group() if matched else now().strftime('%Y%m%d_%H%M%S')
    base=Path(output_dir)/f'주문_플레이오토_{timestamp}.xlsx'
    path=base;sequence=2
    while path.exists():
        path=base.with_stem(base.stem+f'_{sequence}');sequence+=1
    return path


def export_orders(rows, output_dir, amount_mode='api', boxes=1, batch=None, nicknames=None, layout=None, output_path=None):
    if not rows:
        return None
    columns=validate_layout(layout)
    standard=columns==default_layout()
    wb = load_workbook(resource('templates/playauto_orders.xlsx')) if standard else Workbook()
    if not standard:wb.active.title='업로드 양식'
    ws = wb['업로드 양식']
    if standard and [c.value for c in ws[1]][:13] != HEADERS:
        raise ValueError('주문 엑셀 템플릿의 열 구성이 변경되었습니다.')
    styles = [copy(c._style) for c in ws[2]] if standard else []
    if ws.max_row > 1:
        ws.delete_rows(2, ws.max_row - 1)
    if not standard:
        for index,column in enumerate(columns,1):
            cell=ws.cell(1,index);put(cell,column['header'])
            cell.font=Font(name='맑은 고딕',bold=True,color='FFFFFF')
            cell.fill=PatternFill('solid',fgColor='254F71')
            cell.alignment=Alignment(vertical='center',wrap_text=True)
            ws.column_dimensions[get_column_letter(index)].width=30 if column['key'] in ('address','product','memo') else 23
        ws.row_dimensions[1].height=32
    for r, record in enumerate(reversed(rows), 2):
        o = Order(**json.loads(record['data']))
        issues = order_problems(o)
        if issues:
            raise ValueError(f"{record['alias']}: {', '.join(issues)}")
        try:
            amount = Decimal(o.amount) if amount_mode == 'api' else Decimal(0)
            if not amount.is_finite() or amount < 0:
                raise ValueError()
        except (InvalidOperation, ValueError):
            raise ValueError(f"{record['alias']}: 금액이 유효하지 않습니다.")
        fields=order_values(record,nicknames,amount,boxes)
        values=[column_value(column,fields) for column in columns]
        for col, value in enumerate(values, 1):
            c = ws.cell(r, col)
            if standard:c._style = copy(styles[col-1])
            else:
                c.font=Font(name='맑은 고딕',size=10)
                c.alignment=Alignment(vertical='top',wrap_text=True)
            put(c, value)
            if isinstance(value,str):
                c.number_format = '@'
    last=get_column_letter(len(columns))
    ws.auto_filter.ref = f'A1:{last}{len(rows)+1}'
    ws.freeze_panes = 'A2'
    ws.print_area = f'A1:{last}{len(rows)+1}'
    batch = batch or now().strftime('%Y%m%d_%H%M%S_') + uuid.uuid4().hex[:6]
    path = Path(output_path) if output_path is not None else order_export_path(output_dir,batch)
    save_atomic(wb, path)
    return batch, path


@dataclass
class InvoiceRow:
    sheet: str
    row: int
    alias: str = ''
    tracking: str = ''
    pk: int | None = None
    channel: str = ''
    item_id: str = ''
    status: str = '검증 오류'
    message: str = ''


def invoice_identifier_index(db):
    """Match whole exported values; never guess by splitting an incoming number."""
    index={}
    records={r['id']:r for r in db.orders() if r['exported'] and r['exported']!='reserved'}
    def add(value,record):
        value=text(value)
        if value:index.setdefault(value,{})[record['id']]=record
    for record in records.values():
        snapshot=json.loads(record.get('export_data') or record['data'])
        add(snapshot['order_id'],record)
        add(snapshot['item_id'],record)
        add(record['alias'],record)
        # Backward compatibility for files exported before identifier snapshots existed.
        # Both parts must exactly match the same Coupang order's export snapshot.
        if record['channel']=='coupang':
            shipment=snapshot.get('raw',{}).get('sheet',{}).get('shipmentBoxId')
            if shipment is not None:
                add(str(shipment),record)
                add(str(snapshot['order_id'])+' '+str(shipment),record)
    with db.connect() as c:
        for row in c.execute('SELECT order_pk,value FROM export_identifiers'):
            if row['order_pk'] in records:add(row['value'],records[row['order_pk']])
    return index


def match_invoice(db, number, cells, headers, nicknames, identifier_index=None):
    if identifier_index is None:identifier_index=invoice_identifier_index(db)
    candidates=list(identifier_index.get(number,{}).values())
    if not candidates:
        legacy = db.resolve(number)
        if legacy:
            return legacy
        raise ValueError('수집·출력 이력에 없는 주문번호입니다. 출력한 주문이 맞는지 확인해 주세요.')
    channel_label = text(cells[headers['쇼핑몰']].value) if '쇼핑몰' in headers else ''
    channel_matches = [c for c in CHANNELS if channel_label and channel_label in (c, CHANNELS[c], (nicknames or {}).get(c))]
    if len(channel_matches) == 1:
        candidates = [r for r in candidates if r['channel'] == channel_matches[0]]
    elif len({r['channel'] for r in candidates}) > 1:
        raise ValueError('여러 쇼핑몰에 같은 원주문번호가 있습니다. 쇼핑몰 열을 확인해 주세요.')
    for names, field in [(('온라인상품명',),'product'), (('옵션','옵션명'),'option'), (('수령자명',),'receiver')]:
        key = next((n for n in names if n in headers), None)
        if key is not None:
            value = text(cells[headers[key]].value)
            candidates = [r for r in candidates if text(json.loads(r.get('export_data') or r['data'])[field]) == value]
    if len(candidates) != 1:
        raise ValueError('원주문번호의 상품을 하나로 연결할 수 없습니다. 상품명·옵션·수령자 정보를 확인해 주세요.')
    return candidates[0]


def read_invoices(path, db, nicknames=None):
    wb = load_workbook(path, read_only=True, data_only=False)
    results = []
    found = False
    try:
        identifier_index=invoice_identifier_index(db)
        for ws in wb:
            header_row, headers = None, None
            for row in ws.iter_rows(min_row=1, max_row=10):
                values = [text(c.value).replace(' ', '') for c in row]
                if '운송장번호' in values and '쇼핑몰주문번호' in values:
                    header_row = row[0].row
                    if len(values) != len(set(x for x in values if x)) + values.count(''):
                        raise ValueError(f'{ws.title}: 같은 이름의 열이 중복되어 있습니다.')
                    headers = {v: i for i, v in enumerate(values) if v}
                    break
            if headers is None:
                continue
            found = True
            for cells in ws.iter_rows(min_row=header_row+1):
                if not any(c.value is not None for c in cells):
                    continue
                result = InvoiceRow(ws.title, cells[0].row)
                try:
                    result.alias = identifier(cells[headers['쇼핑몰주문번호']])
                    result.tracking = tracking_number(identifier(cells[headers['운송장번호']]))
                    record = match_invoice(db, result.alias, cells, headers, nicknames, identifier_index)
                    if not record['exported']:
                        raise ValueError('플레이오토 출력 이력이 없는 주문입니다.')
                    o = Order(**json.loads(record['data']))
                    result.pk, result.channel, result.item_id = record['id'], o.channel, o.item_id
                    sent = db.shipment(record['id'])
                    if sent and sent['state'] in ('confirmed', 'submitted', 'uncertain', 'sending'):
                        if sent['tracking'] != result.tracking:
                            raise ValueError('다른 송장번호 전송 이력이 있습니다. 자동 덮어쓰기는 하지 않습니다.')
                        result.status = '등록 완료' if sent['state'] == 'confirmed' else '반영 확인 필요'
                        result.message = sent['message']
                        results.append(result)
                        continue
                    if not o.ready:
                        raise ValueError('현재 저장된 주문이 출고 가능 상태가 아닙니다. 주문을 다시 수집해 주세요.')
                    if '주문수량' in headers:
                        q = Decimal(text(cells[headers['주문수량']].value))
                        if q != o.quantity:
                            raise ValueError('출력 당시 주문수량과 다릅니다. 부분 출고 또는 취소 여부를 확인해 주세요.')
                    if '수령자명' in headers:
                        receiver = text(cells[headers['수령자명']].value)
                        if receiver != o.receiver:
                            raise ValueError('수령자명이 수집 주문과 다릅니다.')
                    with db.connect() as c:
                        previous = c.execute("SELECT o.data FROM shipments s JOIN orders o ON o.id=s.order_pk WHERE s.tracking=? AND s.order_pk<>? AND s.state IN ('confirmed','submitted','sending','uncertain')", (result.tracking,record['id'])).fetchall()
                    for previous_row in previous:
                        previous_order = json.loads(previous_row['data'])
                        old_destination = (previous_order['receiver'], re.sub(r'\s','',previous_order['address']), re.sub(r'\D','',previous_order['phone']))
                        destination = (o.receiver,re.sub(r'\s','',o.address),re.sub(r'\D','',o.phone))
                        if old_destination != destination:
                            raise ValueError('이 송장번호가 다른 수령지 주문에 이미 전송되었습니다.')
                    result.status = '등록 가능'
                    result.message = '등록 직전 쇼핑몰에서 상태·주소·수량을 다시 확인합니다.'
                except (ValueError, InvalidOperation, IndexError) as e:
                    result.message = str(e)
                results.append(result)
        if not found:
            raise ValueError('쇼핑몰주문번호·운송장번호 열이 있는 시트를 찾지 못했습니다.')
        groups = {}
        for r in results:
            if r.pk is not None:
                groups.setdefault(r.pk, []).append(r)
        for group in groups.values():
            if len({r.tracking for r in group}) > 1:
                for r in group:
                    r.status, r.message = '검증 오류', '같은 주문에 서로 다른 송장이 있습니다. 수량 분리배송은 v1에서 자동 처리하지 않습니다.'
            elif len(group) > 1:
                for r in group[1:]:
                    r.status, r.message = '중복 행', '같은 주문·송장은 한 번만 처리합니다.'
        # Different orders sharing a tracking number must actually share a delivery destination.
        invoice_groups = {}
        for r in results:
            if r.status == '등록 가능':
                invoice_groups.setdefault(r.tracking, []).append(r)
        for group in invoice_groups.values():
            destinations = set()
            for r in group:
                o = json.loads(db.get_order(r.pk)['data'])
                destinations.add((o['receiver'], re.sub(r'\s', '', o['address']), re.sub(r'\D', '', o['phone'])))
            if len(destinations) > 1:
                for r in group:
                    r.status, r.message = '검증 오류', '같은 송장이 서로 다른 수령자·주소·연락처에 지정되었습니다.'
        return results
    finally:
        wb.close()


def write_report(rows, path):
    wb = Workbook()
    ws = wb.active
    ws.title = '송장 처리 결과'
    ws.append(['시트', '행', '쇼핑몰주문번호', '쇼핑몰', '상품주문번호', '운송장번호', '결과', '내용'])
    for r in rows:
        ws.append([r.sheet, r.row, r.alias, r.channel, r.item_id, r.tracking, r.status, r.message])
    for row in ws:
        for c in row:
            if isinstance(c.value, str):
                c.data_type = 's'
            c.alignment = Alignment(vertical='top', wrap_text=True)
    for c in ws[1]:
        c.fill = PatternFill('solid', fgColor='18364B')
        c.font = Font(color='FFFFFF', bold=True)
    for col, width in zip('ABCDEFGH', [22, 8, 25, 16, 30, 23, 20, 75]):
        ws.column_dimensions[col].width = width
    ws.freeze_panes = 'A2'
    ws.auto_filter.ref = ws.dimensions
    save_atomic(wb, path)
