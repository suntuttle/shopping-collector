"""Read-only marketplace CS collection, local tracking and Excel export."""
from __future__ import annotations

import json
import re
import uuid
from dataclasses import asdict, dataclass, field
from datetime import timedelta
from pathlib import Path

from defusedxml import ElementTree as ET
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill

from .connectors import ApiError, string, windows
from .core import CHANNELS, ProcessLock, now, stamp
from .excel import put, save_atomic

KINDS = {'product_inquiry':'상품문의', 'customer_inquiry':'주문문의', 'center_inquiry':'고객센터 문의',
         'urgent_inquiry':'긴급알리미', 'return':'반품', 'exchange':'교환', 'cancel':'취소'}
SOURCE_LABELS={**KINDS,'claims':'교환·반품·취소','withdrawals':'반품 철회'}
RESOURCES = {'naver': ('product_inquiry','customer_inquiry','claims'),
             'coupang': ('product_inquiry','center_inquiry','return','exchange','withdrawals'),
             '11st': ('product_inquiry','urgent_inquiry','return','exchange')}


@dataclass
class Case:
    channel: str
    source: str
    case_id: str
    kind: str
    remote_id: str = ''
    order_id: str = ''
    item_id: str = ''
    product: str = ''
    customer: str = ''
    title: str = ''
    content: str = ''
    reason: str = ''
    status: str = ''
    answer: str = ''
    created: str = ''
    modified: str = ''
    quantity: int | None = None
    phone: str = ''
    address: str = ''
    tracking: str = ''
    needs_attention: bool = True
    raw: dict = field(default_factory=dict)


def ensure_tables(db):
    with db.connect() as c:
        c.executescript('''
        CREATE TABLE IF NOT EXISTS cs_cases(
          id INTEGER PRIMARY KEY, channel TEXT NOT NULL, source TEXT NOT NULL,
          case_id TEXT NOT NULL, kind TEXT NOT NULL, data TEXT NOT NULL,
          attention INTEGER NOT NULL, local_status TEXT NOT NULL DEFAULT '미확인',
          memo TEXT NOT NULL DEFAULT '', first_seen TEXT NOT NULL,last_seen TEXT NOT NULL,
          UNIQUE(channel,source,case_id));
        CREATE TABLE IF NOT EXISTS cs_history(
          id INTEGER PRIMARY KEY, case_pk INTEGER NOT NULL,at TEXT NOT NULL,
          old_status TEXT,new_status TEXT);
        ''')


def save_case(db, case):
    if not case.case_id or case.channel not in CHANNELS or case.kind not in KINDS:
        raise ApiError('CS 응답의 고유번호·채널·유형을 확인할 수 없습니다.')
    data = asdict(case)
    encoded = json.dumps(data,ensure_ascii=False)
    with db.connect() as c:
        c.execute('BEGIN IMMEDIATE')
        old=c.execute('SELECT * FROM cs_cases WHERE channel=? AND source=? AND case_id=?',
                      (case.channel,case.source,case.case_id)).fetchone()
        if old:
            previous=json.loads(old['data'])
            if case.status=='철회':
                for k in ('product','customer','reason','created'):
                    if not data.get(k):data[k]=previous.get(k,'')
                encoded=json.dumps(data,ensure_ascii=False)
            changed=any(previous.get(k)!=data.get(k) for k in ('kind','order_id','item_id','product','customer','title','content','reason','status','answer','needs_attention','quantity','tracking'))
            c.execute('UPDATE cs_cases SET data=?,kind=?,attention=?,last_seen=?,local_status=? WHERE id=?',
                      (encoded,case.kind,int(case.needs_attention),stamp(),'미확인' if changed else old['local_status'],old['id']))
            if previous['status']!=case.status:
                c.execute('INSERT INTO cs_history(case_pk,at,old_status,new_status) VALUES(?,?,?,?)',
                          (old['id'],stamp(),previous['status'],case.status))
            return False
        pk=c.execute('INSERT INTO cs_cases(channel,source,case_id,kind,data,attention,first_seen,last_seen) VALUES(?,?,?,?,?,?,?,?)',
                     (case.channel,case.source,case.case_id,case.kind,encoded,int(case.needs_attention),stamp(),stamp())).lastrowid
        c.execute('INSERT INTO cs_history(case_pk,at,old_status,new_status) VALUES(?,?,?,?)',(pk,stamp(),'',case.status))
        return True


def case_rows(db, group=None, channel=None, keyword='', attention=False):
    ensure_tables(db)
    clauses,args=[],[]
    if group=='inquiries':
        clauses.append("kind LIKE '%inquiry'")
    elif group=='claims':
        clauses.append("kind IN ('return','exchange','cancel')")
    if channel:
        clauses.append('channel=?');args.append(channel)
    if attention:
        clauses.append('attention=1')
    sql='SELECT * FROM cs_cases'+(' WHERE '+' AND '.join(clauses) if clauses else '')+' ORDER BY id DESC'
    with db.connect() as c:
        rows=[dict(r) for r in c.execute(sql,args)]
    if keyword:
        k=keyword.casefold()
        rows=[r for r in rows if k in (' '.join(str(v) for key,v in json.loads(r['data']).items() if key!='raw')+' '+r['memo']).casefold()]
    return rows


def update_local(db, pk, status, memo):
    if status not in ('미확인','확인중','확인완료'):
        raise ValueError('내부 확인 상태가 올바르지 않습니다.')
    with db.connect() as c:
        if c.execute('UPDATE cs_cases SET local_status=?,memo=? WHERE id=?',(status,memo,pk)).rowcount!=1:
            raise ValueError('선택한 CS 항목을 찾을 수 없습니다.')


def date_windows(start,end,days=6):
    a=start.date()
    while a<=end.date():
        b=min(a+timedelta(days=days-1),end.date())
        yield str(a),str(b)
        a=b+timedelta(days=1)


def paged(call,path,params,array,wrapper=False,size_key='size',size=100,page_key='page'):
    for page in range(1,10001):
        j=call('GET',path,params={**params,page_key:page,size_key:size})
        d=j.get('data') if wrapper else j
        if not isinstance(d,dict) or not isinstance(d.get(array),list):
            raise ApiError('CS 목록 API 응답 형식이 다릅니다.')
        rows=d[array]
        yield from rows
        pagination=d.get('pagination') or d
        total=pagination.get('totalPages')
        if total is not None:
            if page>=int(total):return
        elif d.get('last') is True or len(rows)<size:
            return
        if not rows:
            raise ApiError('CS 페이지 전체 건수와 빈 페이지 응답이 일치하지 않습니다.')
    raise ApiError('CS 목록 페이지 한도를 초과했습니다.')


def token_list(api,path,params):
    seen=set()
    params=dict(params)
    for _ in range(10000):
        j=api.call('GET',path,params=params)
        if not isinstance(j.get('data'),list):
            raise ApiError('클레임 목록 API 응답 형식이 다릅니다.')
        yield from j['data']
        token=j.get('nextToken')
        if not token:return
        if token in seen:raise ApiError('클레임 API 다음 페이지 커서가 반복되었습니다.')
        seen.add(token);params['nextToken']=token
    raise ApiError('클레임 API 페이지 한도를 초과했습니다.')


def naver_claims(order):
    j=order.raw;p=j['productOrder'];current=j.get('currentClaim') or {}
    entries=[]
    for key,kind in [('return','return'),('exchange','exchange'),('cancel','cancel')]:
        if isinstance(current.get(key),dict):entries.append((kind,current[key]))
    # Older responses may include the deprecated top-level structures.
    if not entries:
        for key in ('return','exchange','cancel'):
            if isinstance(j.get(key),dict) and j[key]:entries.append((key,j[key]))
    done=j.get('completedClaims') or []
    for completed in done:
        nested=False
        for key in ('return','exchange','cancel'):
            if isinstance(completed.get(key),dict):entries.append((key,completed[key]));nested=True
        kind=string(completed.get('claimType')).lower()
        if not nested and kind in ('return','exchange','cancel'):entries.append((kind,completed))
    for kind,v in entries:
        claim_id=string(v.get('claimId') or p.get('claimId'))
        if not claim_id:raise ApiError('네이버 클레임 고유번호가 없습니다.')
        status=string(v.get('claimStatus') or p.get('claimStatus') or p.get('productOrderStatus'))
        terminal=status.endswith(('_DONE','_REJECT','_REJECTED','_CANCEL','_CANCELED'))
        address=v.get('collectAddress') or {}
        yield Case('naver','claims',claim_id+':'+order.item_id,kind,remote_id=claim_id,
                   order_id=order.order_id,item_id=order.item_id,product=order.product,customer=order.buyer,
                   title=KINDS[kind]+' 요청',content=string(v.get(kind+'DetailedReason') or v.get('claimRequestDetailContent')),
                   reason=string(v.get(kind+'Reason') or v.get('claimRequestReason') or v.get('claimReason')),status=status,
                   created=string(v.get('claimRequestDate')),modified=string(v.get('claimCompleteDate')),
                   quantity=v.get('requestQuantity'),phone=string(address.get('tel1') or address.get('tel2')),
                   address=' '.join(str(address.get(k) or '') for k in ('baseAddress','detailedAddress')).strip(),
                   tracking=string(v.get('collectTrackingNumber')),
                   needs_attention=not terminal,raw=j)


def fetch_naver(api,source,start,end):
    if source=='claims':
        for o in api.fetch(start,end):yield from naver_claims(o)
        return
    for a,b in date_windows(start,end):
        if source=='product_inquiry':
            path='/v1/contents/qnas'
            params={'fromDate':a+'T00:00:00.000+09:00','toDate':b+'T23:59:59.999+09:00'}
            for v in paged(api.call,path,params,'contents'):
                answer=string(v.get('answer')) or '\n'.join(string(x.get('answer')) for x in v.get('answers') or [])
                yield Case('naver',source,string(v['questionId']),source,remote_id=string(v['questionId']),
                           product=string(v.get('productName')),customer=string(v.get('maskedWriterId')),
                           title='상품 문의',content=string(v.get('question')),status='답변완료' if v.get('answered') else '미답변',
                           answer=answer,created=string(v.get('createDate')),needs_attention=not v.get('answered',False),raw=v)
        else:
            for v in paged(api.call,'/v1/pay-user/inquiries',{'startSearchDate':a,'endSearchDate':b},'content'):
                yield Case('naver',source,string(v['inquiryNo']),source,remote_id=string(v['inquiryNo']),
                           order_id=string(v.get('orderId')),item_id=string(v.get('productOrderIdList')),product=string(v.get('productName')),
                           customer=string(v.get('customerName')),title=string(v.get('title')),content=string(v.get('inquiryContent')),
                           status='답변완료' if v.get('answered') else '미답변',answer=string(v.get('answerContent')),
                           created=string(v.get('inquiryRegistrationDateTime')),modified=string(v.get('answerRegistrationDateTime')),
                           needs_attention=not v.get('answered',False),raw=v)


def coupang_inquiry(v,source):
    center=source=='center_inquiry'
    replies=v.get('replies') if center else v.get('commentDtoList')
    replies=replies or []
    status=string(v.get('csPartnerCounselingStatus')) if center else ('답변완료' if replies else '미답변')
    attention=status.casefold() not in ('answered','answer','답변완료')
    return Case('coupang',source,string(v['inquiryId']),source,remote_id=string(v['inquiryId']),
                order_id=string(v.get('orderId')) if center else ','.join(map(str,v.get('orderIds') or [])),
                item_id=string(v.get('vendorItemId')),product=string(v.get('itemName') or v.get('sellerProductName')),
                title=string(v.get('receiptCategory')) or ('고객센터 문의' if center else '상품 문의'),
                content=string(v.get('content')),status=status,answer='\n\n'.join(string(x.get('content')) for x in replies),
                created=string(v.get('inquiryAt')),modified=string(v.get('answeredAt')),needs_attention=attention,raw=v)


def coupang_claim(v,source):
    exchange=source=='exchange'
    remote=string(v['exchangeId'] if exchange else v['receiptId'])
    items=v.get('exchangeItemDtoV1s' if exchange else 'returnItems')
    if not isinstance(items,list) or not items:raise ApiError('쿠팡 클레임 상품 내역이 없습니다.')
    status=string(v.get('exchangeStatus') if exchange else v.get('receiptStatus'))
    reason=' / '.join(string(x) for x in [v.get('reasonCodeText'),v.get('reasonEtcDetail')] if x) if exchange else ' / '.join(string(x) for x in [v.get('cancelReasonCategory1'),v.get('cancelReasonCategory2'),v.get('cancelReason')] if x)
    for item in items:
        item_id=string(item.get('orderItemId') if exchange else item.get('vendorItemId'))
        if not item_id:raise ApiError('쿠팡 클레임 상품 고유번호가 없습니다.')
        terminal=status.upper() in ('SUCCESS','REJECT','CANCEL','RETURNS_COMPLETED','RETURN_COMPLETE','CANCEL_COMPLETE','CC')
        addr=v.get('exchangeAddressDtoV1') or {}
        tracking=' / '.join(string(x.get('deliveryInvoiceNo')) for x in v.get('returnDeliveryDtos') or [])
        yield Case('coupang',source,remote+':'+item_id,source,remote_id=remote,order_id=string(v.get('orderId')),
                   item_id=item_id,product=string(item.get('orderItemName') or item.get('targetItemName') or item.get('sellerProductName') or item.get('vendorItemName')),
                   customer=string(v.get('requesterName') or (v.get('exchangeAddressDtoV1') or {}).get('returnCustomerName')),
                   title=KINDS[source]+' 요청',content=string(v.get('releaseStopStatus') or v.get('collectStatus')),
                   reason=reason,status=status,created=string(v.get('createdAt')),modified=string(v.get('modifiedAt')),
                   quantity=item.get('quantity' if exchange else 'cancelCount'),
                   phone=string(addr.get('returnMobile') or addr.get('returnPhone')) if exchange else string(v.get('requesterPhoneNumber')),
                   address=' '.join(str(addr.get(k) or '') for k in ('returnAddress','returnAddressDetail')).strip() if exchange else ' '.join(str(v.get(k) or '') for k in ('requesterAddress','requesterAddressDetail')).strip(),
                   tracking=tracking,
                   needs_attention=not terminal,raw=v)


def fetch_coupang(api,source,start,end):
    for a,b in date_windows(start,end):
        if source in ('product_inquiry','center_inquiry'):
            center=source=='center_inquiry'
            path=api.path(5 if center else 4)+('/callCenterInquiries' if center else '/onlineInquiries')
            params={'inquiryStartAt':a,'inquiryEndAt':b,('partnerCounselingStatus' if center else 'answeredType'):('NONE' if center else 'ALL')}
            for v in paged(api.call,path,params,'content',True,'pageSize',30 if center else 50,'pageNum'):
                yield coupang_inquiry(v,source)
        elif source=='return':
            for status in ('RU','UC','CC','PR'):
                for v in token_list(api,api.path(6)+'/returnRequests',{'createdAtFrom':a,'createdAtTo':b,'status':status,'maxPerPage':50}):
                    yield from coupang_claim(v,source)
        elif source=='exchange':
            for v in token_list(api,api.path(4)+'/exchangeRequests',{'createdAtFrom':a+'T00:00:00','createdAtTo':b+'T23:59:59','maxPerPage':50}):
                yield from coupang_claim(v,source)
        elif source=='withdrawals':
            # A separate stream: never infer that a missing return request was withdrawn.
            seen=set();page='1'
            for _ in range(10000):
                j=api.call('GET',api.path(4)+'/returnWithdrawRequests',params={'dateFrom':a,'dateTo':b,'pageIndex':page,'sizePerPage':100})
                if not isinstance(j.get('data'),list):raise ApiError('반품 철회 응답 형식이 다릅니다.')
                for v in j['data']:
                    for item in v.get('vendorItemIds') or []:
                        yield Case('coupang','return',string(v['cancelId'])+':'+string(item),'return',remote_id=string(v['cancelId']),
                                   item_id=string(item),order_id=string(v.get('orderId')),title='반품 철회',status='철회',
                                   modified=string(v.get('createdAt')),needs_attention=False,raw=v)
                page=string(j.get('nextPageIndex'))
                if not page:break
                if page in seen:raise ApiError('반품 철회 페이지가 반복되었습니다.')
                seen.add(page)
            else:raise ApiError('반품 철회 페이지 한도를 초과했습니다.')


def eleven_rows(api,path):
    r=api.http.request('GET',api.base+path,headers={'openapikey':api.c['api_key']})
    m=re.search(br'encoding=[\"\x27]([^\"\x27]+)',r.content[:150])
    root=ET.fromstring(r.content.decode(m[1].decode() if m else 'utf-8'))
    fields={x.tag.rsplit('}',1)[-1]:(x.text or '').strip() for x in root.iter() if not len(x)}
    code=fields.get('result_code',fields.get('resultCode'))
    message=fields.get('result_message',fields.get('result_text',''))
    # Verified against the user's account: these are three distinct empty envelopes.
    if (code,message) in {('500','검색된 대상이 없습니다.'),('-1','해당 건이 없습니다.'),('0','조회된 결과가 없습니다.')}:
        return []
    if code is not None and code not in ('0','1','200'):
        raise ApiError('11번가 CS 오류 코드: '+string(code))
    rows=[]
    for node in root.iter():
        row={x.tag.rsplit('}',1)[-1]:(x.text or '').strip() for x in node if not len(x)}
        if any(row.get(k) for k in ('brdInfoNo','qnaNo','prodQnaNo','emerNtceSeq','clmReqSeq','ordPrdCnSeq')):
            rows.append(row)
    if not rows:raise ApiError('11번가 CS 응답 필드 확인이 필요합니다. 0건으로 처리하지 않습니다.')
    return rows


def fetch_eleven(api,source,start,end):
    if source=='urgent_inquiry':
        for a,b in date_windows(start,end):
            for status in ('01','02','03','04','05','06'):
                rows=eleven_rows(api,f"/alimi/getalimilist/{a.replace('-','')}/{b.replace('-','')}/{status}/0")
                for v in rows:
                    rid=string(v.get('emerNtceSeq'))
                    if not rid:raise ApiError('11번가 긴급알리미 번호 확인 필요')
                    yield Case('11st',source,rid,source,remote_id=rid,order_id=string(v.get('ordNo')),
                               title=string(v.get('emerNtceTitle')),content=string(v.get('emerNtceCont')),
                               status=status,needs_attention=status in ('01','02','04'),raw=v)
        return
    for a,b in date_windows(start,end):
        if source=='product_inquiry':
            path=f"/prodqnaservices/prodqnalist/{a.replace('-','')}/{b.replace('-','')}/00"
        else:
            action='returnorders' if source=='return' else 'exchangeorders'
            path=f"/claimservice/{action}/{a.replace('-','')}0000/{b.replace('-','')}2359"
        rows=eleven_rows(api,path)
        if len(rows)>=3000:raise ApiError('11번가 CS 조회 3,000건 한도: 조회 기간을 줄여주세요.')
        for v in rows:
            def first(*keys):return next((v[k] for k in keys if v.get(k)),'')
            if source=='product_inquiry':
                rid=first('brdInfoNo','qnaNo','prodQnaNo')
                answer=first('ansCont','answerCont','answer')
                yield Case('11st',source,rid,source,remote_id=rid,product=first('prdNm'),customer=first('memNm','wrtrId'),
                           title=first('brdNm','title') or '상품 문의',content=first('brdCont','qnaCont'),answer=answer,
                           status='답변완료' if answer else '미답변',created=first('brdRegDt','regDt'),needs_attention=not bool(answer),raw=v)
            else:
                rid=first('clmReqSeq','ordPrdCnSeq');item=first('ordPrdSeq');status=first('clmStatNm','clmStatCd','ordStatNm')
                if not rid or not item:raise ApiError('11번가 클레임 번호·상품순번 확인 필요')
                yield Case('11st',source,rid+':'+item,source,remote_id=rid,order_id=first('ordNo'),item_id=item,
                           product=first('prdNm'),customer=first('ordNm','rcvrNm'),title=KINDS[source]+' 요청',
                           reason=first('clmReqCont','clmReqRsnNm'),status=status or '신청 목록에서 조회됨',
                           created=first('clmReqDt'),needs_attention=True,raw=v)


FETCHERS={'naver':fetch_naver,'coupang':fetch_coupang,'11st':fetch_eleven}


def status_label(case):
    status=case['status']
    common={'RETURNS_UNCHECKED':'반품 접수','RETURNS_COMPLETED':'반품 완료','RELEASE_STOP_UNCHECKED':'출고 중지 요청',
            'VENDOR_WILL_CHECK':'쿠팡 확인 요청','answered':'답변완료','answer':'답변완료','noanswer':'미답변',
            'no_answer':'미답변','transfer':'확인 필요(답변 불필요)','철회':'철회'}
    if case['kind']=='exchange':
        common.update(RECEIPT='교환 접수',PROGRESS='교환 진행',SUCCESS='교환 완료',REJECT='교환 불가',CANCEL='교환 철회')
    if case['kind']=='urgent_inquiry':
        common.update({'01':'미확인','02':'답변대기','03':'답변완료','04':'재답변요청','05':'재답변완료','06':'처리완료'})
    return common.get(status,status)


def collect_cs(service,channels=None,days=None,scheduled=False):
    with ProcessLock(service.home):
        ensure_tables(service.db)
        channels=channels or [c for c in CHANNELS if service.settings.data['enabled'].get(c)]
        if not channels:raise ValueError('활성화된 채널이 없습니다.')
        days=int(days or service.settings.data.get('cs_days',30))
        if not 1<=days<=90:raise ValueError('CS 수집 기간은 1~90일이어야 합니다.')
        end=now();start=end-timedelta(days=days-1)
        messages=[]
        for channel in channels:
            if channel not in FETCHERS:
                messages.append(CHANNELS[channel]+': CS 연동 준비 중')
                continue
            try:api=service.api(channel)
            except Exception as e:
                message=CHANNELS[channel]+': '+service.safe_error(e);messages.append(message);service.log(message,'ERROR');continue
            for source in RESOURCES[channel]:
                count=fresh=0
                try:
                    service.log(f'{CHANNELS[channel]} {SOURCE_LABELS[source]} 수집 중')
                    seen=set()
                    for case in FETCHERS[channel](api,source,start,end):
                        identity=(case.channel,case.source,case.case_id)
                        fresh+=int(save_case(service.db,case))
                        if identity not in seen:count+=1;seen.add(identity)
                    # Existing Naver open claims older than the rolling window also need refresh.
                    if channel=='naver' and source=='claims':
                        ids=set()
                        for row in case_rows(service.db,'claims',channel,attention=True):
                            old=json.loads(row['data'])
                            if old['item_id']:ids.add(old['item_id'])
                        ids=list(ids)
                        for i in range(0,len(ids),300):
                            for o in api.query(ids[i:i+300]):
                                for case in naver_claims(o):save_case(service.db,case)
                    service.db.set_state('cs_ok:'+channel+':'+source,stamp())
                    if scheduled:service.db.set_state('cs_schedule:'+channel+':'+source,end.date().isoformat())
                    message=f'{CHANNELS[channel]} {SOURCE_LABELS[source]}: 조회 {count}건 / 신규 {fresh}건'
                    messages.append(message);service.log(message)
                except Exception as e:
                    message=f'{CHANNELS[channel]} {SOURCE_LABELS[source]} 실패: {service.safe_error(e)}'
                    messages.append(message);service.log(message,'ERROR')
        return messages


def cs_due_channels(service,at=None):
    at=at or now();s=service.settings.data
    if not s['schedule'] or not s.get('cs_schedule',True) or at.strftime('%H:%M')<s['time']:return []
    return [c for c in RESOURCES if s['enabled'].get(c) and any(service.db.get_state('cs_schedule:'+c+':'+source)!=str(at.date()) for source in RESOURCES[c])]


def export_cs(db,output_dir,group=None,channel=None,keyword='',attention=False,ids=None):
    rows=case_rows(db,group,channel,keyword,attention)
    if ids is not None:
        selected=set(ids)
        rows=[r for r in rows if r['id'] in selected]
    wb=Workbook();wb.remove(wb.active)
    for name,wanted in [('문의 목록','inquiries'),('교환·반품·취소','claims')]:
        if group and group!=wanted:continue
        ws=wb.create_sheet(name)
        ws.append(['쇼핑몰','유형','접수번호','원주문번호','상품주문번호','상품명','고객명','제목','문의/요청 내용',
                   '사유','쇼핑몰 상태','기존 답변','접수일','변경일','확인 필요','내부 확인','업무 메모','마지막 수집','요청수량','연락처','수거주소','수거송장'])
        for row in rows:
            v=json.loads(row['data']);inquiry=v['kind'].endswith('inquiry')
            if (wanted=='inquiries')!=inquiry:continue
            values=[CHANNELS[v['channel']],KINDS[v['kind']],v['remote_id'] or v['case_id'],v['order_id'],v['item_id'],v['product'],v['customer'],v['title'],v['content'],
                    v['reason'],status_label(v),v['answer'],v['created'],v['modified'],'예' if v['needs_attention'] else '아니오',row['local_status'],row['memo'],row['last_seen'],
                    v.get('quantity'),v.get('phone',''),v.get('address',''),v.get('tracking','')]
            for col,value in enumerate(values,1):put(ws.cell(ws.max_row+1 if col==1 else ws.max_row,col),value)
        for c in ws[1]:c.fill=PatternFill('solid',fgColor='18364B');c.font=Font(color='FFFFFF',bold=True)
        for col,width in zip('ABCDEFGHIJKLMNOPQRSTUV',[25,18,24,24,24,40,15,30,65,35,24,65,25,25,12,15,40,25,12,22,65,25]):ws.column_dimensions[col].width=width
        for row in ws:
            for c in row:c.alignment=Alignment(vertical='top',wrap_text=True)
        ws.freeze_panes='A2';ws.auto_filter.ref=ws.dimensions
    path=Path(output_dir)/f'CS목록_{now():%Y%m%d_%H%M%S}_{uuid.uuid4().hex[:4]}.xlsx'
    save_atomic(wb,path)
    return path
