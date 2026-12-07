import copy

import pytest
from openpyxl import Workbook, load_workbook

from shopcollector.core import Order
from shopcollector.service import Service
from shopcollector.workflow import Workflow
from shopcollector.cs import Case, ensure_tables, save_case, export_cs


class Market:
    def __init__(self):
        self.orders={str(i):Order(channel='naver',item_id=str(i),order_id='ORDER-'+str(i),
                                buyer='테스트',receiver='테스트',phone='01012345678',postcode='01234',
                                address='서울 테스트로 1',product='테스트 상품',option=str(i),amount='10000',status='PAYED') for i in (1,2)}
        self.sent=[];self.fetches=0;self.prepared=[];self.fail=False

    def fetch(self,start,end):
        self.fetches+=1
        return list(copy.deepcopy(list(self.orders.values())))

    def detail(self,order):
        if self.fail:raise ValueError('조회 실패')
        return copy.deepcopy(self.orders[order.item_id])

    def prepare(self,order):
        self.prepared.append(order.item_id)
        return self.detail(order)

    def ship(self,order,tracking):
        self.sent.append((order.item_id,tracking));self.orders[order.item_id].tracking=tracking


@pytest.fixture
def flow(tmp_path):
    market=Market();service=Service(tmp_path,factory=lambda c,s:market)
    service.settings.data['enabled']['naver']=True
    workflow=Workflow(service)
    service.collect(auto_export=False)
    return workflow,service,market,tmp_path


def invoice_file(path, rows):
    book=Workbook();sheet=book.active
    sheet.append(['쇼핑몰주문번호','운송장번호','수령자명'])
    for ident,tracking in rows:sheet.append([ident,tracking,'테스트'])
    book.save(path);book.close()
    return path


def prepared(flow):
    workflow,service,market,path=flow
    ids=[r['id'] for r in workflow.rows()]
    workflow.transition(ids,'dispatch');workflow.export(ids)
    source=invoice_file(path/'source.xlsx',[(r['order_id'],'6097628354002' if index==0 else '6097628354003') for index,r in enumerate(workflow.rows())])
    manifest=workflow.preview_import(source)
    workflow.accept_import(manifest)
    return ids,manifest,source


def test_collection_dispatch_export_are_separate_and_persist(flow):
    w,s,api,path=flow
    assert all(r['stage']=='new' and not r['exported'] for r in w.rows())
    assert not api.prepared and not api.sent
    ids=[r['id'] for r in w.rows()]
    with pytest.raises(ValueError):w.export(ids)
    w.transition(ids,'dispatch')
    assert not api.prepared
    assert all(r['stage']=='waiting' for r in Workflow(s).rows())
    output=w.export(ids[:1])
    assert output.exists()
    assert len([r for r in w.rows() if r['exported']])==1
    assert not api.sent


def test_hold_blocks_output_and_mixed_transition_is_atomic(flow):
    w,s,api,path=flow;ids=[r['id'] for r in w.rows()]
    w.transition(ids[:1],'dispatch');w.transition(ids[:1],'hold')
    with pytest.raises(ValueError):w.export(ids)
    with pytest.raises(ValueError):w.transition(ids,'dispatch')
    assert {r['stage'] for r in w.rows()}=={'hold','new'}
    w.transition(ids[:1],'release')
    assert any(r['stage']=='waiting' for r in w.rows())


def test_upload_completion_and_transmission_are_separate_and_durable(flow):
    w,s,api,path=flow;ids,manifest,source=prepared(flow)
    assert not api.sent
    assert all(r['stage']=='invoice' for r in Workflow(s).rows())
    with pytest.raises(ValueError):w.send(ids)
    w.transition(ids,'complete')
    assert not api.sent
    source.write_bytes(b'original file changed')
    results=w.send(ids[:1])
    assert len(api.sent)==1 and len(results)==1
    rows={r['id']:r for r in w.rows()}
    assert rows[ids[0]]['stage']=='shipping' and rows[ids[1]]['stage']=='complete'


def test_modified_stored_invoice_is_rejected_before_transmission(flow):
    w,s,api,path=flow;ids,manifest,source=prepared(flow)
    w.transition(ids,'complete')
    from pathlib import Path
    Path(manifest['path']).write_bytes(b'changed')
    with pytest.raises(ValueError,match='변경'):w.send(ids)
    assert not api.sent


def test_changed_or_invalid_orders_stay_in_their_queue(flow):
    w,s,api,path=flow;ids=[r['id'] for r in w.rows()]
    api.orders['1'].ready=False
    count=s.sync_orders()
    assert count==2 and api.fetches==1
    row=next(r for r in w.rows() if r['item_id']=='1')
    assert row['stage']=='attention' and row['queue']=='new'
    with pytest.raises(ValueError):w.transition([row['id']],'dispatch')
    api.fail=True;s.sync_orders()
    assert all(r['stage']=='attention' for r in w.rows())


def test_sync_does_not_reclassify_shipped_nonready_as_new(flow):
    w,s,api,path=flow;ids,manifest,source=prepared(flow)
    w.transition(ids,'complete');w.send(ids)
    for order in api.orders.values():order.ready=False
    s.sync_orders()
    assert all(r['stage']=='shipping' and r['queue']=='delivery' for r in w.rows())


def test_export_contains_only_current_cs_queue_ids(flow):
    w,s,api,path=flow;ensure_tables(s.db)
    for i in (1,2):save_case(s.db,Case('naver','product_inquiry',str(i),'product_inquiry',title='테스트 '+str(i)))
    with s.db.connect() as c:ids=[r['id'] for r in c.execute('SELECT id FROM cs_cases')]
    output=export_cs(s.db,path,group='inquiries',ids=ids[:1])
    book=load_workbook(output);assert book.active.max_row==2;book.close()


def test_partial_marketplace_delivery_group_cannot_be_sent(flow):
    w,s,api,path=flow
    for index in (1,2):
        s.db.upsert(Order(channel='coupang',item_id='C'+str(index),order_id='CORDER',buyer='테스트',receiver='테스트',phone='01012345678',postcode='01234',address='서울 테스트로 1',product='상품',raw={'sheet':{'shipmentBoxId':'GROUP'}}))
    ids=[r['id'] for r in s.db.orders() if r['channel']=='coupang']
    with s.db.connect() as c:
        c.executemany('UPDATE orders SET exported=? WHERE id=?',[('test',pk) for pk in ids])
    rows=s.db.orders(ids=ids)
    source=invoice_file(path/'group.xlsx',[(r['alias'],'6097628354002') for r in rows])
    with pytest.raises(ValueError,match='모두 선택'):s.register(source,ids=ids[:1])
    assert not api.sent
