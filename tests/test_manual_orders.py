import json
from pathlib import Path

from openpyxl import Workbook,load_workbook
import pytest

from shopcollector.manual_orders import preview_orders,import_orders,common_layout
from shopcollector.service import Service
from shopcollector.workflow import Workflow
from test_workflow import Fake,order,invoice


def source_file(path,rows=None):
    wb=Workbook();ws=wb.active
    ws.append(['주문번호','상품번호','구매자명','구매자 휴대폰','수령인명','수령인 휴대폰','우편번호','주소','상품명','옵션','수량','판매금액','배송시 요구사항'])
    for row in rows or [['00123456789','000123','테스트 구매자','','테스트 수령자','01012345678','01234','서울 테스트로 1','테스트 상품','검정',2,12000,'문 앞']]:ws.append(row)
    wb.save(path);wb.close();return path


def test_manual_and_api_orders_export_together_without_manual_credentials(tmp_path):
    api=Fake([order()]);called=[]
    def factory(channel,settings):
        called.append(channel)
        assert channel=='naver'
        return api
    s=Service(tmp_path,factory=factory);s.settings.data['enabled']['naver']=True;s.collect(auto_export=False)
    manifest=preview_orders(source_file(tmp_path/'original.xlsx'),'gmarket')
    assert import_orders(s,manifest,True)['added']==1
    assert import_orders(s,manifest)['skipped']==1
    flow=Workflow(s);ids=[r['id'] for r in flow.rows()]
    flow.transition(ids,'dispatch');output=flow.export(ids)
    wb=load_workbook(output);rows=list(wb.active.values);wb.close()
    assert len(rows)==3 and list(rows[0])==[c['header'] for c in common_layout()]
    manual=next(r for r in rows[1:] if r[0]=='00123456789')
    assert manual[1]=='000123' and manual[2]=='[지마켓]테스트 구매자'
    assert manual[3]=='01012345678' and manual[4]=='[지마켓]테스트 수령자'
    assert manual[13]=='[지마켓]문 앞' and manual[11] is None and manual[12]==12000
    assert set(called)=={'naver'} and not api.sent
    changed=source_file(tmp_path/'changed.xlsx',[[*['00123456789','000123','변경 구매자','','테스트 수령자','01012345678','01234','변경 주소','테스트 상품','검정'],3,18000,'문 앞']])
    assert import_orders(s,preview_orders(changed,'gmarket'))['skipped']==1
    assert next(r for r in s.db.orders() if r['channel']=='gmarket')['exported']


def test_manual_invoice_never_calls_marketplace_api(tmp_path):
    def forbidden(*a):raise AssertionError('Manual order must not call API')
    s=Service(tmp_path,factory=forbidden)
    import_orders(s,preview_orders(source_file(tmp_path/'original.xlsx'),'gmarket'),True)
    s.export();row=s.db.orders()[0];data=json.loads(row['data'])
    p=invoice(tmp_path/'invoice.xlsx',[[data['order_id'],'6097628354002',2,data['receiver']]])
    assert s.preview(p)[0].status=='등록 가능'
    result,_=s.register(p)
    assert result[0].status=='수동 처리 필요'
    assert s.db.shipment(row['id']) is None
    assert s.sync_orders(channels=['gmarket'])==0


def test_changed_file_rejected_and_conflicting_rows_not_collapsed(tmp_path):
    s=Service(tmp_path);p=source_file(tmp_path/'original.xlsx');manifest=preview_orders(p,'gmarket')
    p.write_bytes(p.read_bytes()+b'changed')
    with pytest.raises(ValueError,match='변경'):import_orders(s,manifest)
    p=source_file(tmp_path/'conflict.xlsx')
    w=load_workbook(p);ws=w.active;duplicate=[c.value for c in ws[2]];duplicate[8]='다른 상품';ws.append(duplicate);w.save(p);w.close()
    preview=preview_orders(p,'gmarket')
    assert len(preview['rows'])==2 and all(r['error'] and r['order'] is None for r in preview['rows'])


def test_manual_input_does_not_overwrite_api_order(tmp_path):
    p=source_file(tmp_path/'original.xlsx');manifest=preview_orders(p,'gmarket')
    s=Service(tmp_path);api_order=manifest['rows'][0]['order'];api_order.raw={};s.db.upsert(api_order)
    assert import_orders(s,manifest)['skipped']==1
    assert not json.loads(s.db.orders()[0]['data'])['raw']
