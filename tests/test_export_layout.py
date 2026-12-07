import pytest
from openpyxl import load_workbook

from shopcollector.core import Database, Settings
from shopcollector.excel import HEADERS, export_orders
from shopcollector.export_layout import column_value, default_layout, field_catalog, validate_layout
from test_workflow import order, Fake
from shopcollector.service import Service


def test_default_layout_matches_playauto():
    assert [c['header'] for c in default_layout()]==HEADERS


def test_combined_fields_export_as_literal_text(tmp_path):
    db=Database(tmp_path/'combined.sqlite3')
    db.upsert(order(buyer='홍길동',raw={'sheet':{'shipmentBoxId':757092121886795},'item':{'vendorItemId':96027430697}}))
    layout=[{'key':'raw:/sheet/shipmentBoxId','second_key':'raw:/item/vendorItemId','header':'배송번호 옵션번호'},
            {'key':'nickname','second_key':'buyer','header':'채널 주문자'}]
    assert validate_layout(layout)==layout
    _,path=export_orders(db.orders(),tmp_path,nicknames={'naver':'네이버'},layout=layout)
    wb=load_workbook(path);ws=wb.active
    assert ws['A2'].value=='757092121886795 96027430697' and ws['A2'].data_type=='s'
    assert ws['B2'].value=='네이버 홍길동'
    wb.close()


@pytest.mark.parametrize('values,expected',[({'a':0,'b':'이름'},'0 이름'),({'a':'','b':'이름'},'이름'),
    ({'a':'번호','b':None},'번호'),({},''),({'a':'=1','b':'2'},'=1 2')])
def test_combination_blanks_and_zero(values,expected):
    assert column_value({'key':'a','second_key':'b'},values)==expected


def test_invalid_second_key_rejected():
    with pytest.raises(ValueError):validate_layout([{'key':'buyer','second_key':'invalid','header':'조합'}])


def test_custom_export_order_headers_raw_values_and_text_safety(tmp_path):
    db=Database(tmp_path/'orders.sqlite3')
    o=order(order_id='00123456789012345678',memo='문 앞',raw={
        'payment':{'date':'2026-11-24','id':123456789012345678},
        'a/b':{'x.y':'=HYPERLINK("bad")'},'items':[{'code':'00012'}]})
    db.upsert(o);rows=db.orders()
    catalog=field_catalog(rows)
    assert 'raw:/a~1b/x.y' in catalog
    layout=[{'key':key,'header':name} for key,name in [
        ('memo','요청사항'),('order_id','주문번호'),('quantity','수량'),
        ('raw:/payment/id','결제번호'),('raw:/a~1b/x.y','원본 내용'),
        ('raw:/items/0/code','원본 상품코드'),('raw:/missing','없는 값')]]
    _,path=export_orders(rows,tmp_path,layout=layout,nicknames={'naver':'[네이버]'})
    wb=load_workbook(path);ws=wb['업로드 양식']
    assert list(next(ws.values))==[c['header'] for c in layout]
    assert [c.value for c in ws[2]]==['[네이버] 문 앞',o.order_id,2,'123456789012345678','=HYPERLINK("bad")','00012',None]
    assert ws['B2'].data_type=='s' and ws['D2'].data_type=='s' and ws['E2'].data_type=='s'
    assert ws['C2'].data_type=='n'
    assert ws.auto_filter.ref=='A1:G2' and ws.freeze_panes=='A2'
    wb.close()


@pytest.mark.parametrize('layout',[[],[{'key':'missing','header':'a'}],
    [{'key':'memo','header':''}],[{'key':'memo','header':'주문 번호'},{'key':'order_id','header':'주문번호'}]])
def test_invalid_layout_rejected(layout):
    with pytest.raises(ValueError):validate_layout(layout)


def test_layout_persists_and_service_uses_it(tmp_path):
    api=Fake([order()]);service=Service(tmp_path,factory=lambda c,s:api)
    layout=[{'key':'item_id','header':'상품주문번호'},{'key':'buyer','header':'주문자'}]
    service.settings.data['enabled']['naver']=True
    service.settings.data['order_export_layout']=layout;service.settings.save()
    assert Settings(tmp_path).data['order_export_layout']==layout
    service.collect(auto_export=False)
    path=service.export()
    wb=load_workbook(path);ws=wb['업로드 양식']
    assert [c.value for c in ws[1]]==['상품주문번호','주문자']
    assert ws['A2'].value==order().item_id
    assert all(r['exported'] for r in service.db.orders())
    wb.close()
