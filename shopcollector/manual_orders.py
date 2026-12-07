"""Read marketplace spreadsheets into the same local order workflow as API orders."""
from __future__ import annotations

from dataclasses import asdict
from decimal import Decimal, InvalidOperation
import hashlib
import json
from pathlib import Path

from openpyxl import load_workbook

from .core import CHANNELS, Order, ProcessLock
from .excel import identifier, order_problems, text
from .export_layout import FIELDS

ALIASES={
    'order_id':['주문번호','쇼핑몰주문번호'], 'product_id':['상품번호','쇼핑몰상품번호'],
    'item_id':['상품주문번호','쇼핑몰상품주문번호'],
    'buyer':['구매자명','주문자명'], 'buyer_phone':['구매자휴대폰','주문자휴대폰번호'],
    'buyer_tel':['구매자전화번호'], 'receiver':['수령인명','수령자명'],
    'phone':['수령인휴대폰','수령자휴대폰번호'], 'phone_tel':['수령인전화번호'],
    'postcode':['우편번호'], 'address':['주소'], 'product':['상품명','온라인상품명'],
    'option':['옵션','옵션명'], 'quantity':['수량','주문수량'],
    'amount':['판매금액','금액'], 'memo':['배송시요구사항','배송메모'],
}
REQUIRED=('order_id','receiver','phone','postcode','address','product','quantity')
COMMON_KEYS=['order_id','product_id','buyer_prefixed','buyer_phone','receiver','phone','postcode',
             'address','product','option','quantity','blank','amount','memo']


def common_layout():return [{'key':key,'header':FIELDS[key]} for key in COMMON_KEYS]


def is_manual(order):return bool(order.raw.get('_manual'))


def default_prefix(channel):
    return {'gmarket':'[지마켓]','auction':'[옥션]','naver':'[네이버]','coupang':'[쿠팡]',
            '11st':'[11번가]','kakao':'[카카오톡스토어]'}[channel]


def preview_orders(path,channel,prefix=None):
    if channel not in CHANNELS:raise ValueError('쇼핑몰을 선택해 주세요.')
    path=Path(path);prefix=default_prefix(channel) if prefix is None else prefix.strip()
    digest=hashlib.sha256(path.read_bytes()).hexdigest()
    wb=load_workbook(path,read_only=True,data_only=False)
    results=[];found=False
    try:
        for sheet in wb:
            mapping=None
            for cells in sheet.iter_rows(min_row=1,max_row=min(sheet.max_row,10)):
                names=[''.join(text(c.value).split()) for c in cells]
                candidate={field:next((names.index(alias) for alias in aliases if alias in names),None) for field,aliases in ALIASES.items()}
                if all(candidate[field] is not None for field in REQUIRED):
                    if any(names.count(names[i])>1 for i in candidate.values() if i is not None):
                        raise ValueError('같은 이름의 주문 열이 중복되어 있습니다.')
                    mapping=candidate;header_row=cells[0].row;headers=[text(c.value) for c in cells];break
            if mapping is None:continue
            found=True
            for cells in sheet.iter_rows(min_row=header_row+1):
                if not any(c.value is not None for c in cells):continue
                result={'sheet':sheet.title,'row':cells[0].row,'order':None,'error':''}
                try:
                    def value(field,number=False):
                        index=mapping.get(field)
                        if index is None:return ''
                        cell=cells[index]
                        if cell.data_type=='f':raise ValueError('수식 셀은 값으로 변환한 뒤 올려 주세요.')
                        return identifier(cell) if number else text(cell.value)
                    quantity=Decimal(value('quantity'));amount=Decimal(value('amount') or '0')
                    if not quantity.is_finite() or quantity!=int(quantity) or quantity<=0:raise ValueError('주문수량은 양의 정수여야 합니다.')
                    if not amount.is_finite() or amount<0:raise ValueError('금액을 확인해 주세요.')
                    order_id=value('order_id',True)
                    if not order_id:raise ValueError('주문번호가 비어 있습니다.')
                    phone=value('phone') or value('phone_tel')
                    buyer_phone=value('buyer_phone') or value('buyer_tel') or phone
                    receiver=value('receiver')
                    if not receiver:raise ValueError('수령자명이 비어 있습니다.')
                    postcode=value('postcode',True)
                    if cells[mapping['postcode']].data_type=='n' and postcode.isdigit():postcode=postcode.zfill(5)
                    raw_source={headers[i]:c.value for i,c in enumerate(cells) if i<len(headers) and headers[i]}
                    raw_source=json.loads(json.dumps(raw_source,ensure_ascii=False,default=str))
                    order=Order(channel=channel,item_id=value('item_id',True) or order_id,order_id=order_id,product_id=value('product_id',True),
                                buyer=value('buyer'),buyer_phone=buyer_phone,receiver=prefix+receiver,phone=phone,
                                postcode=postcode,address=value('address'),product=value('product'),option=value('option'),
                                quantity=int(quantity),amount=str(amount),status='수동 엑셀 주문',memo=value('memo'),
                                raw={'_manual':{'prefix':prefix,'source':path.name,'sheet':sheet.title,'row':cells[0].row},'source':raw_source})
                    order.validate();problems=order_problems(order)
                    if problems:raise ValueError(' · '.join(problems))
                    result['order']=order
                except (ValueError,InvalidOperation,IndexError) as e:result['error']=str(e)
                results.append(result)
        if not found:raise ValueError('주문번호·수령인명·연락처·주소·상품명·수량 열을 찾지 못했습니다. 쇼핑몰 원본 엑셀을 올려 주세요.')
        if not results:raise ValueError('가져올 주문이 없습니다.')
        groups={}
        for row in results:
            if row['order']:groups.setdefault(row['order'].item_id,[]).append(row)
        for group in groups.values():
            payloads=set()
            for row in group:
                payload=asdict(row['order']);payload.pop('raw');payloads.add(json.dumps(payload,sort_keys=True,ensure_ascii=False))
            if len(payloads)>1:
                for row in group:row.update(order=None,error='같은 주문 식별번호에 서로 다른 상품·수량·주소가 있습니다. 상품주문번호를 포함한 파일로 확인해 주세요.')
        return {'path':str(path.resolve()),'digest':digest,'channel':channel,'prefix':prefix,'rows':results}
    finally:wb.close()


def import_orders(service,manifest,apply_layout=False):
    path=Path(manifest['path'])
    if hashlib.sha256(path.read_bytes()).hexdigest()!=manifest['digest']:raise ValueError('미리보기 이후 원본 파일이 변경되었습니다. 다시 선택해 주세요.')
    with ProcessLock(service.home):
        fresh=preview_orders(path,manifest['channel'],manifest['prefix'])
        result={'added':0,'updated':0,'skipped':0,'errors':0}
        for row in fresh['rows']:
            order=row['order']
            if order is None:result['errors']+=1;continue
            with service.db.connect() as c:
                existing=c.execute('SELECT * FROM orders WHERE channel=? AND item_id=?',(order.channel,order.item_id)).fetchone()
                possible=c.execute('SELECT data FROM orders WHERE channel=? AND order_id=?',(order.channel,order.order_id)).fetchall()
            if any(not is_manual(Order(**json.loads(r['data']))) and json.loads(r['data']).get('product_id')==order.product_id and json.loads(r['data']).get('option','')==order.option for r in possible):
                result['skipped']+=1;continue
            if existing:
                previous=Order(**json.loads(existing['data']))
                if not is_manual(previous):result['skipped']+=1;continue
                old=asdict(previous);new=asdict(order)
                old.pop('raw');new.pop('raw')
                if old==new or existing['exported']:
                    result['skipped']+=1;continue
                service.db.upsert(order);result['updated']+=1
            else:
                service.db.upsert(order);result['added']+=1
        if apply_layout:
            from .core import atomic_json
            with service.settings.lock:
                data=dict(service.settings.data);data['order_export_layout']=common_layout()
                atomic_json(service.settings.path,data);service.settings.data=data
        service.log(f"수동 엑셀 가져오기: 신규 {result['added']} · 변경 {result['updated']} · 중복/출력 이력 제외 {result['skipped']} · 오류 {result['errors']}건")
        return result
