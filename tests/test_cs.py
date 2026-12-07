import json
from dataclasses import replace
from datetime import timedelta

import pytest
from openpyxl import load_workbook

from shopcollector.core import Database, Order, now
from shopcollector.connectors import ApiError
from shopcollector.cs import (Case, ensure_tables, save_case, case_rows, update_local, date_windows,
    paged,token_list,coupang_claim,coupang_inquiry,naver_claims,eleven_rows,export_cs,collect_cs,cs_due_channels)
from shopcollector.service import Service


@pytest.fixture
def db(tmp_path):
    d=Database(tmp_path/'test.sqlite');ensure_tables(d);return d


def case(**kwargs):
    return Case('naver','product_inquiry','123','product_inquiry',remote_id='123',status='미답변',content='언제 배송되나요?',**kwargs)


def test_idempotent_upsert_preserves_local_notes(db):
    assert save_case(db,case()) is True
    row=case_rows(db)[0];update_local(db,row['id'],'확인중','창고 확인 중')
    assert save_case(db,case()) is False
    row=case_rows(db)[0]
    assert row['memo']=='창고 확인 중' and row['local_status']=='확인중'
    changed=replace(case(),status='답변완료',answer='오늘 발송',needs_attention=False)
    save_case(db,changed);row=case_rows(db)[0]
    assert row['local_status']=='미확인' and row['memo']=='창고 확인 중'
    assert not row['attention']
    with db.connect() as c:assert c.execute('SELECT COUNT(*) FROM cs_history').fetchone()[0]==2


def test_sources_have_separate_identical_inquiry_ids(db):
    save_case(db,case());save_case(db,replace(case(),source='customer_inquiry',kind='customer_inquiry'))
    assert len(case_rows(db))==2


def test_filters(db):
    save_case(db,case(product='검정 마스크'))
    save_case(db,Case('coupang','return','1:2','return',order_id='ORDER',status='CC',needs_attention=False))
    assert len(case_rows(db,group='inquiries',keyword='마스크'))==1
    assert len(case_rows(db,group='claims',channel='coupang'))==1
    assert len(case_rows(db,attention=True))==1
    assert case_rows(db,keyword='notfound')==[]


def test_export_has_real_text_and_no_formulas(db,tmp_path):
    save_case(db,case(product='=1+1',order_id='00123456789012345678'))
    path=export_cs(db,tmp_path,'inquiries')
    wb=load_workbook(path)
    assert wb.sheetnames==['문의 목록']
    ws=wb.active
    assert ws['D2'].value=='00123456789012345678' and ws['D2'].data_type=='s'
    assert ws['F2'].value=='=1+1' and ws['F2'].data_type=='s'
    wb.close()


def test_date_chunks_include_every_date_once():
    end=now();start=end-timedelta(days=29)
    chunks=list(date_windows(start,end))
    assert len(chunks)==5
    assert chunks[0][0]==str(start.date()) and chunks[-1][1]==str(end.date())


def test_paginated_inquiries_all_pages_and_contract():
    calls=[]
    def call(method,path,params):
        calls.append((method,params))
        return {'data':{'content':[{'id':params['pageNum']}],'pagination':{'totalPages':3}}}
    rows=list(paged(call,'/onlineInquiries',{},'content',True,'pageSize',50,'pageNum'))
    assert len(rows)==3 and [x[1]['pageNum'] for x in calls]==[1,2,3]
    assert all(x[0]=='GET' for x in calls)


def test_bad_page_is_not_empty_success():
    with pytest.raises(ApiError):list(paged(lambda *a,**k:{},'/inquiry',{},'contents'))


def test_repeated_claim_token_stops():
    class Api:
        def call(self,*a,**k):return {'data':[],'nextToken':'same'}
    with pytest.raises(ApiError):list(token_list(Api(),'/return',{}))


def test_coupang_inquiry_answer_and_center_transfer():
    v={'inquiryId':12,'content':'hello','commentDtoList':[{'content':'answer'}]}
    assert not coupang_inquiry(v,'product_inquiry').needs_attention
    center={'inquiryId':12,'content':'hello','csPartnerCounselingStatus':'transfer'}
    assert coupang_inquiry(center,'center_inquiry').needs_attention


def test_return_lines_share_receipt_but_have_unique_keys():
    j={'receiptId':123,'orderId':5,'receiptStatus':'RETURNS_UNCHECKED',
       'requesterPhoneNumber':'05012345678','returnItems':[{'vendorItemId':10,'vendorItemName':'상품1','cancelCount':2},{'vendorItemId':20,'vendorItemName':'상품2','cancelCount':3}]}
    rows=list(coupang_claim(j,'return'))
    assert {r.case_id for r in rows}=={'123:10','123:20'}
    assert all(r.needs_attention for r in rows)
    assert [r.quantity for r in rows]==[2,3] and rows[0].phone=='05012345678'


def test_exchange_complete_is_not_actionable():
    j={'exchangeId':12,'orderId':5,'exchangeStatus':'SUCCESS','exchangeItemDtoV1s':[{'orderItemId':10,'targetItemName':'교환 상품'}]}
    assert not list(coupang_claim(j,'exchange'))[0].needs_attention


def test_naver_claims_keep_item_identity_and_completed_state():
    j={'productOrder':{'claimId':'cl1'},'currentClaim':{'return':{'claimStatus':'RETURN_REQUEST','returnReason':'INTENT_CHANGED','returnDetailedReason':'변심','requestQuantity':2}}}
    o=Order('naver','item1','order1',product='상품',raw=j)
    rows=list(naver_claims(o));assert rows[0].case_id=='cl1:item1' and rows[0].needs_attention
    assert rows[0].quantity==2 and rows[0].reason=='INTENT_CHANGED' and rows[0].content=='변심'
    j['currentClaim']['return']['claimStatus']='RETURN_DONE'
    assert not list(naver_claims(o))[0].needs_attention


@pytest.mark.parametrize('code,message',[('500','검색된 대상이 없습니다.'),('-1','해당 건이 없습니다.'),('0','조회된 결과가 없습니다.')])
def test_11st_verified_empty_responses(code,message):
    class Response:
        content=f'<root><result_code>{code}</result_code><result_text>{message}</result_text></root>'.encode()
    class Http:
        def request(self,*a,**k):return Response()
    class Api:
        http=Http();base='https://example.invalid';c={'api_key':'notreal'}
    assert eleven_rows(Api(),'/read')==[]


def test_11st_same_code_other_message_is_error():
    class Response:
        content=b'<root><result_code>500</result_code><result_text>permission denied</result_text></root>'
    class Http:
        def request(self,*a,**k):return Response()
    class Api:
        http=Http();base='https://example.invalid';c={'api_key':'notreal'}
    with pytest.raises(ApiError):eleven_rows(Api(),'/read')


def test_withdrawal_preserves_product_and_notes(db):
    original=Case('coupang','return','1:2','return',remote_id='1',item_id='2',product='상품',customer='고객',status='UC')
    save_case(db,original)
    save_case(db,replace(original,product='',customer='',status='철회',needs_attention=False))
    v=json.loads(case_rows(db)[0]['data'])
    assert v['product']=='상품' and v['customer']=='고객' and not v['needs_attention']


def test_failed_source_not_scheduled_as_success(tmp_path,monkeypatch):
    from shopcollector import cs
    s=Service(tmp_path,factory=lambda *a:object());s.settings.data['enabled']['naver']=True
    def fetch(api,source,start,end):
        if source=='product_inquiry':raise ApiError('query failed')
        return iter([])
    monkeypatch.setitem(cs.FETCHERS,'naver',fetch)
    collect_cs(s,days=1,scheduled=True)
    assert s.db.get_state('cs_schedule:naver:product_inquiry') is None
    assert s.db.get_state('cs_schedule:naver:customer_inquiry')==str(now().date())
    s.settings.data['schedule']=True
    assert cs_due_channels(s,now().replace(hour=23))==['naver']
