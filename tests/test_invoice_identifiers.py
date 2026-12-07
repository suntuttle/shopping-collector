import pytest

from shopcollector.service import Service
from test_workflow import Fake, invoice, order


def make_service(tmp_path,orders):
    api=Fake(orders);s=Service(tmp_path,factory=lambda c,settings:api)
    for o in orders:s.settings.data['enabled'][o.channel]=True
    return s,api


def test_pre_fix_coupang_combination_matches_only_exact_snapshot(tmp_path):
    o=order(channel='coupang',order_id='0012345678901234',item_id='757092121886795:96027430697',
            raw={'sheet':{'shipmentBoxId':757092121886795},'item':{'vendorItemId':96027430697}})
    s,api=make_service(tmp_path,[o]);s.collect()
    with s.db.connect() as c:c.execute('DELETE FROM export_identifiers')
    good=o.order_id+' 757092121886795'
    path=invoice(tmp_path/'legacy_combined.xlsx',[[good,'6097628354002',2,o.receiver]])
    assert s.preview(path)[0].status=='등록 가능'
    bad=invoice(tmp_path/'wrong_shipment.xlsx',[[o.order_id+' 000000000000000','6097628354002',2,o.receiver]])
    assert s.preview(bad)[0].status=='검증 오류'
    assert not api.sent


def test_exported_custom_identifier_survives_layout_change_and_restart(tmp_path):
    o=order();s,api=make_service(tmp_path,[o])
    s.settings.data['order_export_layout']=[{'key':'order_id','second_key':'buyer','header':'사용자 주문키'}]
    s.collect()
    s.settings.data['order_export_layout']=None
    restarted=Service(tmp_path,factory=lambda c,settings:api)
    path=invoice(tmp_path/'custom.xlsx',[[o.order_id+' '+o.buyer,'6097628354002',2,o.receiver]])
    assert restarted.preview(path)[0].status=='등록 가능'
    assert not api.sent


def test_combined_identifier_still_disambiguates_same_order_items(tmp_path):
    shipment=757092121886795
    orders=[order(channel='coupang',item_id=f'{shipment}:{i}',option=str(i),raw={'sheet':{'shipmentBoxId':shipment}}) for i in (1,2)]
    s,api=make_service(tmp_path,orders);s.collect()
    headers=['쇼핑몰주문번호','운송장번호','주문수량','수령자명','온라인 상품명','옵션명']
    path=invoice(tmp_path/'items.xlsx',[[orders[0].order_id+' '+str(shipment),'6097628354002',2,orders[0].receiver,orders[0].product,'2']],headers)
    result=s.preview(path)[0]
    assert result.status=='등록 가능' and result.item_id==orders[1].item_id
    ambiguous=invoice(tmp_path/'ambiguous.xlsx',[[orders[0].order_id+' '+str(shipment),'6097628354002',2,orders[0].receiver]])
    assert s.preview(ambiguous)[0].status=='검증 오류'


def test_original_number_collision_with_custom_identifier_is_not_guessed(tmp_path):
    orders=[order(order_id='AAA',item_id='1',product_id='BBB'),order(order_id='AAA BBB',item_id='2',product_id='CCC')]
    s,api=make_service(tmp_path,orders)
    s.settings.data['order_export_layout']=[{'key':'order_id','second_key':'product_id','header':'쇼핑몰주문번호'}]
    s.collect()
    path=invoice(tmp_path/'collision.xlsx',[['AAA BBB','6097628354002',2,orders[0].receiver]])
    assert s.preview(path)[0].status=='검증 오류'
    assert not api.sent


def test_failed_export_does_not_leave_identifier_records(tmp_path,monkeypatch):
    s,api=make_service(tmp_path,[order()]);s.collect(auto_export=False)
    def fail(*args,**kwargs):raise OSError('test write failure')
    monkeypatch.setattr('shopcollector.service.export_orders',fail)
    with pytest.raises(OSError):s.export()
    with s.db.connect() as c:assert c.execute('SELECT COUNT(*) FROM export_identifiers').fetchone()[0]==0
    assert not s.db.orders()[0]['exported']
