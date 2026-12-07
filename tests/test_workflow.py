import copy
import re
import json
from dataclasses import replace
from datetime import timedelta
from pathlib import Path

import pytest
from openpyxl import Workbook, load_workbook

from shopcollector.core import Database, Order, ProcessLock, SecretStore, now, resource
from shopcollector.excel import HEADERS, export_orders, read_invoices, tracking_number
from shopcollector.service import Service
from shopcollector.connectors import ApiError, UncertainError, Naver, Kakao, Esm, Coupang, Elevenst, Http


def order(**kwargs):
    values=dict(channel='naver',item_id='2026112012345678',order_id='20261120123456',
                receiver='테스트 수령자',buyer='테스트 주문자',phone='010-1234-5678',buyer_phone='010-1234-5678',
                postcode='01234',address='서울 테스트로 1 101호',product='테스트 상품',option='검정',quantity=2,amount='12000',status='PAYED')
    values.update(kwargs)
    return Order(**values)


def invoice(path, values, headers=None):
    wb=Workbook()
    ws=wb.active
    ws.title='2026-11-20'
    ws.append(headers or ['쇼핑몰주문번호','운송장번호','주문수량','수령자명'])
    for row in values:
        ws.append(row)
    wb.save(path)
    wb.close()
    return path


class Fake:
    def __init__(self,orders):
        self.values={o.item_id:copy.deepcopy(o) for o in orders}
        self.sent=[]
        self.uncertain=False
        self.fail=False
        self.missing=False

    def fetch(self,start,end):
        if self.fail:
            raise ApiError('테스트 조회 실패')
        return list(copy.deepcopy(list(self.values.values())))

    def detail(self,o):
        if self.missing:
            raise ApiError('주문 조회 실패')
        return copy.deepcopy(self.values[o.item_id])

    def prepare(self,o):
        return self.detail(o)

    def ship(self,o,t):
        self.sent.append((o.item_id,t))
        self.values[o.item_id].tracking=t
        if self.uncertain:
            raise UncertainError('응답 중단')


@pytest.fixture
def setup(tmp_path):
    api=Fake([order()])
    service=Service(tmp_path, factory=lambda c,s:api)
    service.settings.data['enabled']['naver']=True
    return service,api,tmp_path


def collected(setup):
    service,api,home=setup
    result=service.collect()
    row=service.db.orders()[0]
    path=invoice(home/'invoices.xlsx',[[row['alias'],'6097628354002',2,'테스트 수령자']])
    return service,api,home,row,path,result


def test_template_and_roundtrip(setup):
    s,api,home,row,path,result=collected(setup)
    assert result['output']
    assert re.fullmatch(r'주문_플레이오토_\d{8}_\d{6}\.xlsx',Path(result['output']).name)
    with s.db.connect() as c:
        assert Path(c.execute('SELECT path FROM batches WHERE id=?',(row['batch'],)).fetchone()['path'])==Path(result['output'])
    wb=load_workbook(result['output'])
    ws=wb['업로드 양식']
    assert wb.sheetnames==['업로드 양식','국가코드표']
    assert [c.value for c in ws[1]]==HEADERS
    assert ws.max_row==2
    assert ws['A2'].value==order().order_id and ws['A2'].data_type=='s'
    assert ws['F2'].value=='01234' and ws['K2'].value is None
    wb.close()
    assert s.preview(path)[0].status=='등록 가능'
    rows,report=s.register(path)
    assert rows[0].status=='등록 완료'
    assert report.exists()
    s.register(path)
    assert len(api.sent)==1
    assert not s.collect()['output']


def test_unknown_order_never_guessed(setup):
    s,api,p=setup
    path=invoice(p/'bad.xlsx',[['external','6097628354002',2,'테스트 수령자']])
    rows,report=s.register(path)
    assert rows[0].status=='검증 오류'
    assert api.sent==[]


@pytest.mark.parametrize('value',['261120','123456789012','12345678901234','１２３４５６７８９０１２３','=1','ABC'])
def test_invalid_tracking(value):
    with pytest.raises(ValueError):
        tracking_number(value)


def test_hyphen_tracking():
    assert tracking_number('60976-2835-4002')=='6097628354002'


def test_duplicate_and_conflicting_rows(setup):
    s,api,home,row,path,_=collected(setup)
    invoice(path,[[row['alias'],'6097628354002',2,'테스트 수령자']]*2)
    results=s.preview(path)
    assert [r.status for r in results]==['등록 가능','중복 행']
    invoice(path,[[row['alias'],'6097628354002',2,'테스트 수령자'],[row['alias'],'6097628354003',2,'테스트 수령자']])
    assert all(r.status=='검증 오류' for r in s.preview(path))
    s.register(path)
    assert api.sent==[]


def test_excel_precision_loss_rejected(setup):
    s,api,home,row,path,_=collected(setup)
    invoice(path,[[int(row['alias']),'6097628354002',2,'테스트 수령자']])
    assert s.preview(path)[0].status=='검증 오류'
    assert '15자리' in s.preview(path)[0].message


def test_formula_rejected_and_product_is_literal(setup):
    s,api,p=setup
    api.values[next(iter(api.values))].product='=HYPERLINK("https://invalid")'
    result=s.collect()
    wb=load_workbook(result['output'],data_only=False)
    assert wb.active['H2'].data_type=='s'
    wb.close()
    row=s.db.orders()[0]
    path=invoice(p/'f.xlsx',[[row['alias'],'=6097628354002',2,'테스트 수령자']])
    assert s.preview(path)[0].status=='검증 오류'


@pytest.mark.parametrize('change',[{'ready':False},{'quantity':1},{'address':'다른 주소 100'},{'receiver':'다른 사람'},{'option':'다른 옵션'}])
def test_live_changes_block_shipping(setup,change):
    s,api,home,row,path,_=collected(setup)
    api.values[next(iter(api.values))]=replace(api.values[next(iter(api.values))],**change)
    rows,_=s.register(path)
    assert rows[0].status=='등록 보류'
    assert api.sent==[]


def test_collected_change_remains_blocked(setup):
    s,api,home,row,path,_=collected(setup)
    api.values[next(iter(api.values))].address='다른 주소 2'
    s.collect()
    rows,_=s.register(path)
    assert rows[0].status=='등록 보류'
    assert api.sent==[]


def test_uncertain_never_blindly_retried(setup):
    s,api,home,row,path,_=collected(setup)
    api.uncertain=True
    rows,_=s.register(path)
    assert rows[0].status=='반영 확인 필요'
    s.register(path)
    assert len(api.sent)==1
    s.reconcile()
    assert s.db.shipment(row['id'])['state']=='confirmed'


def test_same_tracking_different_address_blocked(setup):
    s,api,p=setup
    second=order(item_id='other',address='부산 다른로 3')
    api.values[second.item_id]=second
    s.collect()
    records=s.db.orders()
    path=invoice(p/'combined.xlsx',[[r['alias'],'6097628354002',2,'테스트 수령자'] for r in records])
    assert all(r.status=='검증 오류' for r in s.preview(path))


def test_legitimate_combined_shipment(setup):
    s,api,p=setup
    second=order(item_id='other')
    api.values[second.item_id]=second
    s.collect()
    path=invoice(p/'combined.xlsx',[[r['alias'],'6097628354002',2,'테스트 수령자'] for r in s.db.orders()])
    rows,_=s.register(path)
    assert all(r.status=='등록 완료' for r in rows)
    assert len(api.sent)==2


def test_failed_collection_not_scheduled_done(setup):
    s,api,p=setup
    api.fail=True
    s.settings.data['schedule']=True
    s.collect(scheduled=True)
    assert s.db.get_state('schedule:naver') is None
    assert s.db.get_state('cursor:naver') is None


def test_schedule_korean_time_and_catchup(setup):
    s,api,p=setup
    s.settings.data['schedule']=True
    at=now().replace(hour=9,minute=29)
    assert s.due_channels(at)==[]
    assert s.due_channels(at.replace(hour=11))==['naver']
    s.db.set_state('schedule:naver',at.date().isoformat())
    assert s.due_channels(at.replace(hour=11))==[]


def test_process_lock(tmp_path):
    with ProcessLock(tmp_path):
        with pytest.raises(RuntimeError):
            with ProcessLock(tmp_path):
                pass
    with ProcessLock(tmp_path):
        pass


def test_export_reservation_recovery(setup):
    s,api,p=setup
    s.collect(auto_export=False)
    row=s.db.orders()[0]
    target=p/'missing.xlsx'
    with s.db.connect() as c:
        c.execute('INSERT INTO batches VALUES(?,?,?,?)',('interrupted',str(target),1,'now'))
        c.execute("UPDATE orders SET exported='reserved',batch='interrupted'")
    s._recover_exports()
    assert s.db.orders()[0]['exported'] is None


def test_export_file_exists_after_crash_not_duplicated(setup):
    s,api,p=setup
    s.collect()
    row=s.db.orders()[0]
    with s.db.connect() as c:
        c.execute("UPDATE orders SET exported='reserved'")
    s._recover_exports()
    assert s.db.orders()[0]['exported']!='reserved'
    assert not s.collect()['output']


def test_dpapi_roundtrip(tmp_path):
    v=SecretStore(tmp_path/'secret.dpapi')
    v.save({'naver':{'secret':'private-test-value'}})
    assert b'private-test-value' not in v.path.read_bytes()
    assert v.load()['naver']['secret']=='private-test-value'


def test_actual_attachment_no_network(setup):
    path=Path.home()/'Downloads'/'2.송장번호가 들어간 택배 처리 결과.xlsx'
    if not path.exists():
        pytest.skip('사용자 샘플이 없는 환경')
    s,api,p=setup
    rows=s.preview(path)
    assert len(rows)==6
    assert all(r.status=='검증 오류' for r in rows)
    assert sum('13자리' in r.message for r in rows)==5
    assert api.sent==[]


def naver_json(**overrides):
    p={'productOrderId':'p1','productId':'item','productOrderStatus':'PAYED','placeOrderStatus':'OK',
       'quantity':3,'remainQuantity':2,'remainPaymentAmount':12000,'productName':'상품','productOption':'옵션',
       'shippingAddress':{'name':'수령자','tel1':'01012345678','zipCode':'01234','baseAddress':'서울','detailedAddress':'1'}}
    p.update(overrides)
    return {'order':{'orderId':'order','ordererName':'주문자'},'productOrder':p}


def test_naver_partial_quantity_and_claim():
    assert Naver.parse(naver_json()).quantity==2
    assert not Naver.parse(naver_json(productOrderStatus='CANCELED')).ready
    j=naver_json()
    j['currentClaim']={'cancel':{'claimStatus':'CANCEL_REQUEST'}}
    assert not Naver.parse(j).ready


def test_naver_pagination_and_details():
    api=Naver('naver',{'client_id':'id','client_secret':'unused'})
    calls=[]
    def call(method,path,**kwargs):
        calls.append((method,path,kwargs))
        if path.endswith('/query'):
            ids=kwargs['json']['productOrderIds']
            return {'data':[naver_json(productOrderId=x) for x in ids]}
        if len([x for x in calls if x[1].endswith('statuses')])==1:
            return {'data':{'lastChangeStatuses':[{'productOrderId':'p1'}],'more':{'moreFrom':'2026-11-20T01:00:00+09:00','moreSequence':'2'}}}
        return {'data':{'lastChangeStatuses':[{'productOrderId':'p2'}]}}
    api.call=call
    rows=list(api.fetch(now()-timedelta(hours=1),now()))
    assert {r.item_id for r in rows}=={'p1','p2'}
    assert calls[2][2]['params']['moreSequence']=='2'


def test_coupang_group_request_and_missing_items():
    sheet={'shipmentBoxId':123456789012345678,'orderId':222,'status':'INSTRUCT','receiver':{},'orderer':{},
           'orderItems':[{'vendorItemId':1,'shippingCount':2,'sellerProductName':'상품1'},
                         {'vendorItemId':2,'shippingCount':1,'sellerProductName':'상품2'}]}
    orders=Coupang.parse(sheet)
    api=Coupang('coupang',{'vendor_id':'A1','access_key':'access','secret_key':'secret'})
    calls=[]
    api.call=lambda *args,**kwargs:(calls.append((args,kwargs)) or {'data':{'responseCode':0,'responseList':[{'succeed':True}]}})
    with pytest.raises(ApiError):
        api.ship_group(orders[:1],'6097628354002')
    api.ship_group(orders,'6097628354002')
    dtos=calls[0][1]['json']['orderSheetInvoiceApplyDtos']
    assert len(dtos)==2
    assert dtos[0]['shipmentBoxId']==123456789012345678
    assert all(d['deliveryCompanyCode']=='EPOST' for d in dtos)


def test_kakao_confirm_body():
    api=Kakao('kakao',{'admin_key':'a','seller_key':'s'})
    o=order(channel='kakao',item_id='123',status='ShippingRequest')
    calls=[]
    seq=iter([o,replace(o,status='ShippingWaiting')])
    api.detail=lambda o:next(seq)
    api.call=lambda *a,**k:calls.append((a,k))
    api.prepare(o)
    assert calls[0][1]['json']=={'orderIds':[123]}


def test_esm_jwt_and_site():
    import base64
    api=Esm('auction',{'master_id':'master','seller_id':'seller','secret_key':'key'})
    jwt=api.auth()['Authorization'].split(' ')[1]
    header,payload,signature=jwt.split('.')
    j=json.loads(base64.urlsafe_b64decode(payload+'='*(-len(payload)%4)))
    assert j['ssi']=='A:seller' and j['aud']=='sa.esmplus.com'


def test_http_write_no_automatic_retry():
    import requests
    h=Http()
    calls=[]
    def fail(*a,**k):
        calls.append(1)
        raise requests.Timeout('private')
    h.session.request=fail
    with pytest.raises(UncertainError):
        h.request('POST','https://example.invalid',safe=False)
    assert len(calls)==1


def test_11st_unknown_state_is_blocked():
    j={'ordNo':'1','ordPrdSeq':'2','ordQty':'1','prdNm':'상품','dlvNo':'3'}
    assert not Elevenst.parse(j,'unknown').ready


def test_multiple_reexports_rotate_ids_and_block_old_file(setup):
    s,api,home,row,path,_=collected(setup)
    second=order(item_id='second')
    api.values['second']=second
    s.collect()
    ids=[r['id'] for r in s.db.orders()]
    new_path=s.export(ids,reexport=True)
    assert new_path.exists()
    aliases=[r['alias'] for r in s.db.orders()]
    assert len(set(aliases))==2
    assert all(a.startswith('820') for a in aliases)
    assert s.preview(path)[0].status=='검증 오류'


def test_prepare_failure_retried_by_schedule(setup):
    s,api,home=setup
    s.settings.data['schedule']=True
    api.prepare=lambda o: (_ for _ in ()).throw(ApiError('일시 발주 오류'))
    result=s.collect(scheduled=True)
    assert not result['output']
    assert s.db.get_state('schedule:naver') is None
    assert s.db.orders()[0]['ready']


def test_one_missing_order_does_not_block_other_orders(setup):
    s,api,p=setup
    s.collect()
    second=order(item_id='second')
    api.values['second']=second
    original=api.detail
    api.detail=lambda o: (_ for _ in ()).throw(ApiError('취소 주문 조회 불가')) if o.item_id!='second' else original(o)
    result=s.collect(scheduled=True)
    assert result['output']
    wb=load_workbook(result['output'])
    assert wb.active.max_row==2
    wb.close()
    assert s.db.get_state('schedule:naver') is None


def test_tracking_reuse_across_files_rejected(setup):
    s,api,home,row,path,_=collected(setup)
    s.register(path)
    second=order(item_id='second',receiver='다른 수령자',address='다른 주소 1')
    api.values['second']=second
    s.collect()
    row=s.db.orders()[0]
    path=invoice(home/'other.xlsx',[[row['alias'],'6097628354002',2,'다른 수령자']])
    assert s.preview(path)[0].status=='검증 오류'


def test_completed_shipment_not_error_after_status_changes(setup):
    s,api,home,row,path,_=collected(setup)
    s.register(path)
    api.values[next(iter(api.values))].ready=False
    s.collect()
    assert s.preview(path)[0].status=='등록 완료'


@pytest.mark.parametrize('extra',[{}, {'data':None}])
def test_naver_success_without_data_means_no_changed_orders(extra):
    api=Naver('naver',{'client_id':'id','client_secret':'unused'})
    api.call=lambda *a,**k:{'timestamp':'2026-11-20T18:00:00+09:00','traceId':'test-trace',**extra}
    assert list(api.fetch(now()-timedelta(minutes=5),now()))==[]


@pytest.mark.parametrize('response',[{}, {'data':None}, {'timestamp':'t','traceId':'trace','code':'ERROR'},
                                    {'data':{'lastChangeStatuses':None}}])
def test_naver_missing_data_does_not_hide_bad_response(response):
    api=Naver('naver',{'client_id':'id','client_secret':'unused'})
    api.call=lambda *a,**k:response
    with pytest.raises(ApiError):
        list(api.fetch(now()-timedelta(minutes=5),now()))


def test_original_order_number_and_custom_buyer_prefix(setup):
    s,api,home=setup
    s.settings.data['nicknames']['naver']='내 스토어 별명'
    result=s.collect()
    wb=load_workbook(result['output'])
    assert wb.active['A2'].value==order().order_id
    assert wb.active['A2'].data_type=='s'
    assert wb.active['B2'].value=='내 스토어 별명 테스트 주문자'
    wb.close()
    path=invoice(home/'original.xlsx',[[order().order_id,'6097628354002',2,'테스트 수령자']])
    rows,_=s.register(path)
    assert rows[0].status=='등록 완료'
    assert len(api.sent)==1


def test_same_parent_order_disambiguated_by_option(setup):
    s,api,home=setup
    second=order(item_id='second',option='흰색')
    api.values[second.item_id]=second
    s.collect()
    path=invoice(home/'items.xlsx',[[order().order_id,'6097628354002',2,'테스트 수령자','테스트 상품','검정'],
                                  [order().order_id,'6097628354002',2,'테스트 수령자','테스트 상품','흰색']],
                 ['쇼핑몰주문번호','운송장번호','주문수량','수령자명','온라인상품명','옵션'])
    rows,_=s.register(path)
    assert len(rows)==2 and all(r.status=='등록 완료' for r in rows)
    assert len(api.sent)==2


def test_same_parent_without_item_information_is_blocked(setup):
    s,api,home=setup
    api.values['second']=order(item_id='second',option='흰색')
    s.collect()
    path=invoice(home/'ambiguous.xlsx',[[order().order_id,'6097628354002',2,'테스트 수령자']])
    assert s.preview(path)[0].status=='검증 오류'


def test_empty_nickname_leaves_buyer_unchanged(setup):
    s,api,home=setup
    s.settings.data['nicknames']['naver']=''
    result=s.collect()
    wb=load_workbook(result['output'])
    assert wb.active['B2'].value=='테스트 주문자'
    wb.close()
