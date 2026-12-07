"""Stable field keys and editable order export layouts."""
from __future__ import annotations

import json

from .core import CHANNELS, Order

FIELDS = {
    'order_id':'쇼핑몰주문번호', 'buyer_prefixed':'주문자명', 'buyer_phone':'주문자휴대폰번호',
    'receiver':'수령자명', 'phone':'수령자휴대폰번호', 'postcode':'우편번호',
    'address':'주소', 'product':'온라인 상품명', 'option':'옵션명', 'quantity':'주문수량',
    'blank':'SKU코드(세트코드)', 'amount':'금액', 'boxes':'박스수',
    'channel':'쇼핑몰', 'nickname':'쇼핑몰 별명', 'item_id':'상품주문번호',
    'product_id':'쇼핑몰 상품번호', 'buyer':'주문자명 (별명 제외)', 'memo':'배송메모',
    'status':'쇼핑몰 주문상태', 'ready':'출고 가능 여부', 'tracking':'운송장번호',
    'updated':'마지막 수집일시',
}
DEFAULT_KEYS = list(FIELDS)[:13]


def default_layout():
    return [{'key':key,'header':FIELDS[key]} for key in DEFAULT_KEYS]


def raw_fields(value, prefix='raw:'):
    """JSON pointer tokens preserve dots, slashes and array positions in API keys."""
    if isinstance(value,dict):
        for key,child in value.items():
            token=str(key).replace('~','~0').replace('/','~1')
            yield from raw_fields(child,prefix+'/'+token)
    elif isinstance(value,list):
        for index,child in enumerate(value):
            yield from raw_fields(child,prefix+'/'+str(index))
    else:
        if isinstance(value,int) and not isinstance(value,bool) and len(str(abs(value)))>15:value=str(value)
        yield prefix, '' if value is None else value


def validate_layout(layout):
    if layout is None:return default_layout()
    if not isinstance(layout,list) or not 1<=len(layout)<=200:
        raise ValueError('출력 열은 1~200개로 설정해 주세요.')
    result=[];headers=set()
    for column in layout:
        if not isinstance(column,dict):raise ValueError('엑셀 열 설정을 확인해 주세요.')
        key=column.get('key');header=column.get('header');second=column.get('second_key')
        for field in ([key,second] if second is not None else [key]):
            if not isinstance(field,str) or (field not in FIELDS and not field.startswith('raw:/')):
                raise ValueError('출력 항목을 확인해 주세요.')
        if not isinstance(header,str) or not header.strip() or len(header)>100:
            raise ValueError('헤더 이름은 1~100자로 입력해 주세요.')
        header=header.strip();normalized=''.join(header.split())
        if normalized in headers:raise ValueError('같은 헤더 이름을 중복 사용할 수 없습니다.')
        headers.add(normalized);item={'key':key,'header':header}
        if second is not None:item['second_key']=second
        result.append(item)
    return result


def column_value(column,values):
    first=values.get(column['key'],'')
    if 'second_key' not in column:return first
    second=values.get(column['second_key'],'')
    # Missing values do not introduce leading/trailing spaces; zero is retained.
    return ' '.join(str(v) for v in (first,second) if v is not None and str(v)!='')


def field_catalog(records):
    catalog=dict(FIELDS)
    for record in records:
        for key,_ in raw_fields(json.loads(record['data']).get('raw',{})):
            catalog.setdefault(key,'원본 '+key[4:])
    return catalog


def order_values(record,nicknames=None,amount=None,boxes=1):
    o=Order(**json.loads(record['data']))
    nickname=(nicknames if nicknames is not None else CHANNELS).get(o.channel,CHANNELS[o.channel]).strip()
    values={key:getattr(o,key,'') for key in FIELDS}
    values.update(channel=CHANNELS[o.channel],nickname=nickname,
                  buyer_prefixed=' '.join(v for v in (nickname,o.buyer) if v),
                  memo=' '.join(v for v in (nickname,o.memo) if v),
                  blank='',boxes=boxes,amount=float(amount) if amount is not None else o.amount,
                  postcode=o.postcode.replace('-','').replace(' ',''),
                  tracking=record.get('tracking') or o.tracking,
                  ready='가능' if o.ready else '불가',updated=record.get('updated',''))
    values.update(raw_fields(o.raw))
    if o.raw.get('_manual'):
        prefix=o.raw['_manual'].get('prefix','')
        values.update(nickname=prefix,buyer_prefixed=prefix+o.buyer,memo=prefix+o.memo)
    return values
