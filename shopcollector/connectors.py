from __future__ import annotations

import base64
import hashlib
import hmac
import json
import re
import threading
import time
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from urllib.parse import quote, urlencode

import bcrypt
import requests
from defusedxml import ElementTree as ET

from .core import KST, Order, now


class ApiError(RuntimeError):
    pass


class UncertainError(ApiError):
    """A write may have reached the platform; reconcile, do not blindly retry."""


def string(v):
    return '' if v is None else str(v)


def money(v):
    if isinstance(v, dict):
        return string(v.get('units', 0))
    return string(v or 0)


def windows(start, end, hours=23):
    while start < end:
        stop = min(start + timedelta(hours=hours), end)
        yield start, stop
        start = stop


def b64(data):
    return base64.urlsafe_b64encode(data).rstrip(b'=').decode()


class Http:
    def __init__(self, secrets=()):
        self.session = requests.Session()
        self.secrets = [str(x) for x in secrets if x]

    def clean(self, text):
        text = str(text)
        for value in sorted(self.secrets, key=len, reverse=True):
            text = text.replace(value, '[인증정보]')
        return text[:350]

    def request(self, method, url, *, safe=True, **kwargs):
        for attempt in range(3 if safe else 1):
            try:
                r = self.session.request(method, url, timeout=(10, 45), allow_redirects=False, **kwargs)
            except requests.RequestException as e:
                if safe and attempt < 2:
                    time.sleep(1 + attempt*2)
                    continue
                error = ApiError if safe else UncertainError
                raise error('API 연결이 끊기거나 응답 시간이 초과되었습니다.' + ('' if safe else ' 반영 여부를 확인한 뒤 재처리합니다.')) from e
            if r.status_code in (429, 500, 502, 503, 504) and safe and attempt < 2:
                try:
                    wait = min(float(r.headers.get('Retry-After', 2 ** attempt)), 10)
                except ValueError:
                    wait = 2 ** attempt
                time.sleep(wait)
                continue
            if r.status_code >= 400 or r.status_code < 200 or r.status_code >= 300:
                code = ''
                try:
                    j = r.json()
                    code = self.clean(j.get('code', j.get('error', '')))
                except ValueError:
                    pass
                tip = {401: '인증정보 또는 유효기간 확인', 403: 'API 권한·허용 IP·판매자 연결 확인',
                       429: '호출 제한 초과'}.get(r.status_code, 'API 응답 오류')
                error = UncertainError if not safe and r.status_code >= 500 else ApiError
                raise error(f'HTTP {r.status_code} {code}: {tip}')
            return r

    def json(self, method, url, **kwargs):
        r = self.request(method, url, **kwargs)
        if not r.content:
            return {}
        try:
            return r.json()
        except ValueError as e:
            cls = ApiError if kwargs.get('safe', True) else UncertainError
            raise cls('API가 JSON 형식이 아닌 응답을 반환했습니다.') from e


class Connector:
    required = ()

    def __init__(self, channel, credentials):
        self.channel, self.c = channel, credentials
        self.http = Http(credentials.values())
        missing = [label for key, label in self.required if not credentials.get(key)]
        if missing:
            raise ApiError('설정 필요: ' + ', '.join(missing))

    def fetch(self, start, end):
        raise NotImplementedError

    def detail(self, order):
        raise NotImplementedError

    def prepare(self, order):
        return self.detail(order)

    def ship(self, order, tracking):
        raise NotImplementedError

    def test(self):
        list(self.fetch(now()-timedelta(minutes=5), now()))
        return '인증 및 최근 5분 주문 조회 성공 (발주·발송 상태 변경 없음)'


class Naver(Connector):
    required = (('client_id', '애플리케이션 ID'), ('client_secret', '애플리케이션 시크릿'))
    base = 'https://api.commerce.naver.com/external'

    def __init__(self, channel, credentials):
        super().__init__(channel, credentials)
        self.token, self.expires = '', 0

    def auth(self):
        if self.token and time.time() < self.expires:
            return {'Authorization': 'Bearer ' + self.token}
        ts = int(time.time()*1000)
        try:
            signature = base64.b64encode(bcrypt.hashpw(f"{self.c['client_id']}_{ts}".encode(), self.c['client_secret'].encode())).decode()
        except ValueError as e:
            raise ApiError('네이버 애플리케이션 시크릿 형식이 올바르지 않습니다.') from e
        payload = {'client_id': self.c['client_id'], 'timestamp': ts, 'client_secret_sign': signature,
                   'grant_type': 'client_credentials', 'type': 'SELLER' if self.c.get('account_id') else 'SELF'}
        if self.c.get('account_id'):
            payload['account_id'] = self.c['account_id']
        j = self.http.json('POST', self.base+'/v1/oauth2/token', data=payload)
        if not j.get('access_token'):
            raise ApiError('네이버 인증 토큰을 받지 못했습니다.')
        self.token = j['access_token']
        self.http.secrets.append(self.token)
        self.expires = time.time() + int(j.get('expires_in', 3600))-60
        return {'Authorization': 'Bearer '+self.token}

    def call(self, method, path, **kwargs):
        return self.http.json(method, self.base+path, headers=self.auth(), **kwargs)

    @staticmethod
    def parse(j):
        o, p = j['order'], j['productOrder']
        addr = p.get('shippingAddress') or {}
        d = j.get('delivery') or {}
        qty = int(p.get('remainQuantity', p.get('quantity', 0)))
        claim = j.get('currentClaim') or {}
        active = any(isinstance(v, dict) and v.get('claimStatus') not in (None, 'CANCEL_DONE', 'CANCEL_REJECT', 'CANCEL_REJECTED')
                     for v in claim.values())
        ready = p.get('productOrderStatus') == 'PAYED' and qty > 0 and not active
        # Platform fulfilment and non-parcel orders are not merchant postal shipments.
        if p.get('logisticsCompanyId') or p.get('deliveryMethod') not in (None, 'DELIVERY'):
            ready = False
        return Order('naver', string(p['productOrderId']), string(o['orderId']), string(p.get('productId')),
                     string(o.get('ordererName')), string(o.get('ordererTel')), string(addr.get('name')),
                     string(addr.get('tel1') or addr.get('tel2')), string(addr.get('zipCode')),
                     ' '.join(str(addr.get(x) or '') for x in ('baseAddress', 'detailedAddress')).strip(),
                     string(p.get('productName')), string(p.get('productOption')), qty,
                     money(p.get('remainPaymentAmount', p.get('totalPaymentAmount', p.get('initialPaymentAmount', 0)))),
                     string(p.get('productOrderStatus')), ready, string(d.get('trackingNumber')),
                     string(p.get('shippingMemo')), j)

    def query(self, ids):
        j = self.call('POST', '/v1/pay-order/seller/product-orders/query',
                      json={'productOrderIds': ids, 'quantityClaimCompatibility': True})
        data = j.get('data')
        if not isinstance(data, list):
            raise ApiError('네이버 주문 상세 응답 형식이 다릅니다.')
        results = [self.parse(x) for x in data]
        if set(x.item_id for x in results) != set(ids):
            raise ApiError('네이버 주문 상세 일부 누락: 수집 완료로 기록하지 않습니다.')
        return results

    def fetch(self, start, end):
        for a, b in windows(start, end):
            params = {'lastChangedFrom': a.isoformat(timespec='milliseconds'),
                      'lastChangedTo': b.isoformat(timespec='milliseconds'), 'limitCount': 300}
            seen = set()
            for _ in range(10000):
                j = self.call('GET', '/v1/pay-order/seller/product-orders/last-changed-statuses', params=params)
                data = j.get('data')
                # Naver omits data entirely (or returns null) for a successful empty
                # interval. Require its success envelope so an error/malformed
                # response can never silently advance the collection cursor.
                if data is None and isinstance(j.get('timestamp'), str) and j.get('traceId') and set(j) <= {'timestamp', 'traceId', 'data'}:
                    break
                if not isinstance(data, dict) or 'lastChangeStatuses' not in data:
                    raise ApiError('네이버 변경 주문 목록 응답 형식이 다릅니다.')
                if not isinstance(data['lastChangeStatuses'], list):
                    raise ApiError('네이버 변경 주문 목록 응답 형식이 다릅니다.')
                ids = list(dict.fromkeys(string(x['productOrderId']) for x in data['lastChangeStatuses']))
                for i in range(0, len(ids), 300):
                    yield from self.query(ids[i:i+300])
                more = data.get('more')
                if not more:
                    break
                cursor = (more['moreFrom'], string(more['moreSequence']))
                if cursor in seen:
                    raise ApiError('네이버 다음 페이지 커서가 반복되었습니다.')
                seen.add(cursor)
                params.update(lastChangedFrom=cursor[0], moreSequence=cursor[1])
            else:
                raise ApiError('네이버 페이지 제한을 초과했습니다.')

    def detail(self, order):
        return self.query([order.item_id])[0]

    def prepare(self, order):
        order = self.detail(order)
        if order.ready and order.raw['productOrder'].get('placeOrderStatus') != 'OK':
            self.call('POST', '/v1/pay-order/seller/product-orders/confirm', safe=False, json={'productOrderIds': [order.item_id]})
            order = self.detail(order)
            if order.raw['productOrder'].get('placeOrderStatus') != 'OK':
                raise ApiError('네이버 발주 확인이 완료되지 않았습니다.')
        return order

    def ship(self, order, tracking):
        j = self.call('POST', '/v1/pay-order/seller/product-orders/dispatch', safe=False,
                      json={'dispatchProductOrders': [{'productOrderId': order.item_id, 'deliveryMethod': 'DELIVERY',
                            'deliveryCompanyCode': 'EPOST', 'trackingNumber': tracking,
                            'dispatchDate': now().isoformat(timespec='milliseconds')}]})
        d = j.get('data', {})
        if order.item_id not in d.get('successProductOrderIds', []):
            failures = d.get('failProductOrderInfos', [])
            raise ApiError('네이버 발송 실패: '+','.join(string(x.get('code')) for x in failures))


class Kakao(Connector):
    required = (('admin_key', '권한 있는 연동대행사 ADMIN 키'), ('seller_key', '판매자 API 인증키'))
    base = 'https://kapi.kakao.com'

    def call(self, method, path, **kwargs):
        return self.http.json(method, self.base+path, headers={
            'Authorization': 'KakaoAK '+self.c['admin_key'],
            'Target-Authorization': 'KakaoAK '+self.c['seller_key'], 'channel-ids': '101'}, **kwargs)

    @staticmethod
    def parse(j):
        b, p = j['orderBase'], j['orderProduct']
        a = j.get('orderDeliveryRequest') or {}
        d = j.get('orderDelivery') or {}
        ready = b['status'] in ('ShippingRequest', 'ShippingWaiting') and d.get('shippingMethod') == 'SHIPPING'
        if any(j.get(k) for k in ('orderClaimCancel', 'orderClaimReturn', 'orderClaimExchange')):
            ready = False
        qty = int(p['quantity'])
        amount = (Decimal(str(p.get('productPrice', 0))) + Decimal(str(p.get('optionPrice', 0)))
                  - Decimal(str(p.get('sellerDiscountPrice', 0)))) * qty
        return Order('kakao', string(j.get('id', b['id'])), string(b.get('paymentId', b['id'])), string(p['id']),
                     string((j.get('orderer') or {}).get('name')), string((j.get('orderer') or {}).get('phoneNumber')),
                     string(a.get('receiverName')), string(a.get('receiverMobileNumber') or a.get('receiverPhoneNumber')),
                     string(a.get('roadZipCode') or a.get('zipcode')), string(a.get('receiverAddress') or
                       ' '.join(str(a.get(k) or '') for k in ('receiverAddress1', 'receiverAddress2')).strip()),
                     string(p.get('name')), string(p.get('optionContent')), qty, str(amount), b['status'], ready,
                     string(d.get('invoiceNumber')), string(a.get('requirement')), j)

    def fetch(self, start, end):
        for a, b in windows(start, end):
            params = {'size': 100, 'orderModifiedAtStart': a.strftime('%Y-%m-%d %H:%M:%S'),
                      'orderModifiedAtEnd': b.strftime('%Y-%m-%d %H:%M:%S')}
            seen = set()
            for _ in range(10000):
                j = self.call('GET', '/v2/shopping/orders', params=params)
                if not isinstance(j.get('contents'), list):
                    raise ApiError('카카오 주문 목록 응답 형식이 다릅니다.')
                for row in j['contents']:
                    yield self.get_order(string(row['orderId']))
                token = j.get('token')
                if not token:
                    break
                cursor = (string(token.get('lastOrderId')), string(token.get('lastModifiedAt')))
                if cursor in seen or not all(cursor):
                    raise ApiError('카카오 다음 페이지 커서가 유효하지 않습니다.')
                seen.add(cursor)
                params.update(lastOrderId=cursor[0], lastModifiedAt=cursor[1])
            else:
                raise ApiError('카카오 페이지 제한을 초과했습니다.')

    def get_order(self, item_id):
        return self.parse(self.call('GET', '/v1/shopping/order', params={'order_id': item_id}))

    def detail(self, order):
        return self.get_order(order.item_id)

    def prepare(self, order):
        order = self.detail(order)
        if order.ready and order.status == 'ShippingRequest':
            self.call('POST', '/v1/shopping/orders/deliveries/status/confirm', safe=False, json={'orderIds': [int(order.item_id)]})
            order = self.detail(order)
            if order.status != 'ShippingWaiting':
                raise ApiError('카카오 주문 확인이 완료되지 않았습니다.')
        return order

    def ship(self, order, tracking):
        self.call('POST', '/v1/shopping/orders/deliveries/invoices', safe=False,
                  json=[{'orderId': int(order.item_id), 'shippingMethod': 'SHIPPING',
                         'deliveryInvoiceInfo': {'deliveryCompanyCode': 'EPOST', 'invoiceNumber': tracking}}])


class Esm(Connector):
    required = (('master_id', 'ESM 마스터 ID'), ('seller_id', '판매자 ID'), ('secret_key', 'ESM Secret Key'))
    base = 'https://sa2.esmplus.com'
    _order_lookup_path = '/shipping/v1/Order/RequestOrders'
    _order_lookup_interval = 6.0
    _order_lookup_finished = None
    _order_lookup_lock = threading.Lock()

    def auth(self):
        header = {'alg': 'HS256', 'typ': 'JWT', 'kid': self.c['master_id']}
        payload = {'iss': self.c.get('issuer') or 'www.esmplus.com', 'sub': 'sell',
                   'aud': 'sa.esmplus.com', 'iat': int(time.time()),
                   'ssi': ('A:' if self.channel == 'auction' else 'G:')+self.c['seller_id']}
        body = '.'.join(b64(json.dumps(x, separators=(',', ':')).encode()) for x in (header, payload))
        signature = b64(hmac.new(self.c['secret_key'].encode(), body.encode(), hashlib.sha256).digest())
        return {'Authorization': 'Bearer '+body+'.'+signature}

    def call(self, method, path, **kwargs):
        if method == 'POST' and path == self._order_lookup_path:
            j = self._lookup_orders(**kwargs)
        else:
            j = self.http.json(method, self.base+path, headers=self.auth(), **kwargs)
        if str(j.get('ResultCode')) not in ('0', 'Success'):
            if self._is_lookup_throttle(j):
                raise ApiError('ESM 주문 조회 호출 제한 (3000): 잠시 후 다시 조회해 주세요.')
            raise ApiError('ESM 오류 코드: '+string(j.get('ResultCode', '응답 형식 확인 필요')))
        return j.get('Data')

    @staticmethod
    def _is_lookup_throttle(response):
        return (str(response.get('ResultCode')) == '3000'
                and re.search(r'5\s*초당\s*1\s*회', string(response.get('Message'))) is not None)

    def _lookup_orders(self, **kwargs):
        # List and detail share the same ESM endpoint and request interval.
        with Esm._order_lookup_lock:
            for attempt in range(2):
                if Esm._order_lookup_finished is not None:
                    remaining = self._order_lookup_interval - (time.monotonic() - Esm._order_lookup_finished)
                    if remaining > 0:
                        time.sleep(remaining)
                try:
                    response = self.http.json('POST', self.base+self._order_lookup_path,
                                              headers=self.auth(), **kwargs)
                finally:
                    Esm._order_lookup_finished = time.monotonic()
                if attempt == 1 or not self._is_lookup_throttle(response):
                    return response

    def parse(self, j):
        options = j.get('ItemOptionSelectList') or []
        additions = j.get('ItemOptionAdditionList') or []
        ready = int(j['OrderStatus']) in (1, 2)
        if j.get('GiftOrderStatus') not in (None, 0, 2) or j.get('OrderType') in (2, 3):
            ready = False
        # Additional component quantities need their own mapping; don't silently omit goods.
        if additions:
            ready = False
        return Order(self.channel, string(j['OrderNo']), string(j['OrderNo']), string(j.get('SiteGoodsNo')),
                     string(j.get('BuyerName')), string(j.get('BuyerMobileTel') or j.get('BuyerTel')),
                     string(j.get('ReceiverName')), string(j.get('HpNo') or j.get('TelNo')), string(j.get('ZipCode')),
                     string(j.get('DelFullAddress') or ' '.join(str(j.get(k) or '') for k in ('DelFrontAddress','DelBackAddress')).strip()),
                     string(j.get('GoodsName')), ' / '.join(string(x.get('ItemOptionValue')) for x in options),
                     int(j['ContrAmount']), money(j.get('AcntMoney')), string(j['OrderStatus']), ready,
                     string(j.get('NoSongjang')), string(j.get('DelMemo')), j)

    def fetch(self, start, end):
        for a, b in windows(start, end, hours=24*7):
            for status in (1, 2):
                page = 1
                while page <= 10000:
                    d = self.call('POST', '/shipping/v1/Order/RequestOrders', json={
                        'siteType': 1 if self.channel == 'auction' else 2, 'orderStatus': status,
                        'requestDateType': 2, 'requestDateFrom': a.strftime('%Y-%m-%d %H:%M'),
                        'requestDateTo': (b+timedelta(minutes=1)).strftime('%Y-%m-%d %H:%M'),
                        'pageIndex': page, 'pageSize': 100})
                    if not isinstance(d, dict) or not isinstance(d.get('RequestOrders'), list):
                        raise ApiError('ESM 주문 목록 응답 형식이 다릅니다.')
                    rows = d['RequestOrders']
                    yield from (self.parse(x) for x in rows)
                    if page*100 >= int(d['TotalCount']):
                        break
                    if not rows:
                        raise ApiError('ESM 전체 건수와 페이지 응답이 다릅니다.')
                    page += 1
                else:
                    raise ApiError('ESM 페이지 제한을 초과했습니다.')

    def detail(self, order):
        d = self.call('POST', '/shipping/v1/Order/RequestOrders', json={
            'siteType': 1 if self.channel == 'auction' else 2, 'orderStatus': 0, 'orderNo': int(order.item_id)})
        rows = (d or {}).get('RequestOrders') or []
        if len(rows) != 1 or string(rows[0]['OrderNo']) != order.item_id:
            raise ApiError('ESM 주문이 조회되지 않습니다. 취소·클레임·권한을 확인해 주세요.')
        return self.parse(rows[0])

    def prepare(self, order):
        order = self.detail(order)
        if order.ready and order.status == '1':
            self.call('POST', '/shipping/v1/Order/OrderCheck/'+order.item_id, safe=False, json={})
            order = self.detail(order)
            if order.status != '2':
                raise ApiError('ESM 주문 확인이 완료되지 않았습니다.')
        return order

    def ship(self, order, tracking):
        # Resolve postal service code from the platform, never share another mall's code.
        d = self.http.json('GET', self.base+'/item/v1/shipping/delivery-company', headers=self.auth())
        candidates = []
        def scan(v):
            if isinstance(v, list):
                for item in v:
                    scan(item)
            elif isinstance(v, dict):
                if '우체국택배' in v.values():
                    code = v.get('deliveryCompCode', v.get('DeliveryCompanyCode', v.get('Code', v.get('deliveryCompanyCode'))))
                    if code is not None:
                        candidates.append(code)
                for val in v.values():
                    if isinstance(val, (list, dict)):
                        scan(val)
        scan(d)
        if len(set(map(str, candidates))) != 1:
            raise ApiError('ESM 우체국 택배사 코드를 하나로 확인할 수 없습니다.')
        self.call('POST', '/shipping/v1/Delivery/ShippingInfo', safe=False, json={
            'OrderNo': int(order.item_id), 'ShippingDate': now().strftime('%Y-%m-%dT%H:%M:%S'),
            'DeliveryCompanyCode': int(candidates[0]), 'InvoiceNo': tracking})


class Coupang(Connector):
    required = (('vendor_id', '업체코드(Vendor ID)'), ('access_key', 'Access Key'), ('secret_key', 'Secret Key'))
    base = 'https://api-gateway.coupang.com'

    def call(self, method, path, params=None, **kwargs):
        query = urlencode(params or {})
        ts = datetime.now(timezone.utc).strftime('%y%m%dT%H%M%SZ')
        sign = hmac.new(self.c['secret_key'].encode(), (ts+method+path+query).encode(), hashlib.sha256).hexdigest()
        headers = {'Authorization': f"CEA algorithm=HmacSHA256, access-key={self.c['access_key']}, signed-date={ts}, signature={sign}",
                   'X-EXTENDED-TIMEOUT': '90000'}
        j = self.http.json(method, self.base+path+('?' + query if query else ''), headers=headers, **kwargs)
        if str(j.get('code')) not in ('200', 'SUCCESS'):
            raise ApiError('쿠팡 오류 코드: '+string(j.get('code', '응답 형식 확인 필요')))
        return j

    def path(self, version=5):
        return f"/v2/providers/openapi/apis/api/v{version}/vendors/{quote(self.c['vendor_id'], safe='')}"

    @staticmethod
    def parse(j):
        results = []
        a, b = j.get('receiver') or {}, j.get('orderer') or {}
        for p in j.get('orderItems', []):
            qty = int(p['shippingCount'])-int(p.get('cancelCount') or 0)
            ready = j['status'] in ('ACCEPT', 'INSTRUCT') and not p.get('canceled') and not p.get('holdCountForCancel') and qty > 0
            if j.get('shipmentType') not in (None, '', 'THIRD_PARTY'):
                ready = False
            results.append(Order('coupang', string(j['shipmentBoxId'])+':'+string(p['vendorItemId']), string(j['orderId']),
                                 string(p.get('sellerProductId')), string(b.get('name')), string(b.get('safeNumber') or b.get('ordererNumber')),
                                 string(a.get('name')), string(a.get('safeNumber') or a.get('receiverNumber')),
                                 string(a.get('postCode')), ' '.join(str(a.get(k) or '') for k in ('addr1','addr2')).strip(),
                                 string(p.get('sellerProductName') or p.get('vendorItemName')),
                                 string(p.get('sellerProductItemName')), qty, money(p.get('orderPrice')), string(j['status']), ready,
                                 string(j.get('invoiceNumber')), string(j.get('parcelPrintMessage')),
                                 {'sheet': j, 'item': p}))
        return results

    def fetch(self, start, end):
        for a, b in windows(start, end):
            for status in ('ACCEPT', 'INSTRUCT'):
                params = {'createdAtFrom': a.isoformat(timespec='minutes'), 'createdAtTo': b.isoformat(timespec='minutes'),
                          'status': status, 'searchType': 'timeFrame', 'maxPerPage': 50}
                seen = set()
                for _ in range(10000):
                    j = self.call('GET', self.path()+'/ordersheets', params=params)
                    if not isinstance(j.get('data'), list):
                        raise ApiError('쿠팡 주문 목록 응답 형식이 다릅니다.')
                    for sheet in j['data']:
                        yield from self.parse(sheet)
                    token = j.get('nextToken')
                    if not token:
                        break
                    if token in seen:
                        raise ApiError('쿠팡 다음 페이지 커서가 반복되었습니다.')
                    seen.add(token)
                    params['nextToken'] = token
                else:
                    raise ApiError('쿠팡 페이지 제한을 초과했습니다.')

    def detail(self, order):
        shipment = order.raw['sheet']['shipmentBoxId']
        j = self.call('GET', self.path()+'/ordersheets/'+string(shipment))
        sheets = j.get('data')
        if isinstance(sheets, dict):
            sheets = [sheets]
        matches = [o for sheet in (sheets or []) for o in self.parse(sheet) if o.item_id == order.item_id]
        if len(matches) != 1:
            raise ApiError('쿠팡 상품 주문을 하나로 조회할 수 없습니다. 분리배송·취소 여부 확인 필요')
        return matches[0]

    def prepare(self, order):
        order = self.detail(order)
        if order.ready and order.status == 'ACCEPT':
            shipment = int(order.raw['sheet']['shipmentBoxId'])
            self.call('PATCH', self.path(4)+'/ordersheets/acknowledgement', safe=False,
                      json={'vendorId': self.c['vendor_id'], 'shipmentBoxIds': [shipment]})
            order = self.detail(order)
            if order.status != 'INSTRUCT':
                raise ApiError('쿠팡 상품준비중 처리가 완료되지 않았습니다.')
        return order

    def ship(self, order, tracking):
        sheet, item = order.raw['sheet'], order.raw['item']
        # Only all-items single-invoice fulfilment is automatic in v1.
        if len(sheet.get('orderItems', [])) != 1:
            raise ApiError('쿠팡 묶음 주문은 묶음 전체 송장 검증 후 그룹 등록이 필요합니다.')
        self.ship_group([order], tracking)

    def ship_group(self, orders, tracking):
        sheet = orders[0].raw['sheet']
        requested = {int(o.raw['item']['vendorItemId']) for o in orders}
        required = {int(p['vendorItemId']) for p in sheet['orderItems'] if not p.get('canceled') and int(p['shippingCount'])-int(p.get('cancelCount') or 0) > 0}
        if requested != required:
            raise ApiError('쿠팡 묶음배송번호에 속한 일부 상품의 송장이 누락되었습니다. 전체 상품을 같은 송장으로 업로드해 주세요.')
        if sheet.get('splitShipping'):
            raise ApiError('이미 분리배송 중인 쿠팡 주문은 자동 등록하지 않습니다.')
        dtos = [{'shipmentBoxId': int(sheet['shipmentBoxId']), 'orderId': int(o.order_id),
                 'vendorItemId': int(o.raw['item']['vendorItemId']), 'deliveryCompanyCode': 'EPOST',
                 'invoiceNumber': tracking, 'splitShipping': False, 'preSplitShipped': False, 'estimatedShippingDate': ''} for o in orders]
        j = self.call('POST', self.path(4)+'/orders/invoices', safe=False,
                      json={'vendorId': self.c['vendor_id'], 'orderSheetInvoiceApplyDtos': dtos})
        data = j.get('data') or {}
        if data.get('responseCode') != 0 or not data.get('responseList') or not all(x.get('succeed') is True for x in data['responseList']):
            raise ApiError('쿠팡 송장 처리 실패/부분 실패: '+','.join(string(x.get('resultCode')) for x in data.get('responseList', [])))


class Elevenst(Connector):
    required = (('api_key', '11번가 Open API Key'),)
    base = 'https://api.11st.co.kr/rest'

    def call(self, path, safe=True):
        r = self.http.request('GET', self.base+path, safe=safe, headers={'openapikey': self.c['api_key']})
        content = r.content
        # Expat doesn't support EUC-KR multibyte XML directly; decode before parsing.
        m = re.search(br'encoding=[\"\x27]([^\"\x27]+)', content[:150])
        enc = m[1].decode() if m else 'utf-8'
        try:
            root = ET.fromstring(content.decode(enc))
        except Exception as e:
            raise ApiError('11번가 XML 응답을 해석하지 못했습니다.') from e
        if root.tag.rsplit('}',1)[-1].lower() == 'html':
            raise ApiError('11번가 API 대신 HTML 페이지가 반환되었습니다.')
        codes = [x.text for x in root.iter() if x.tag.rsplit('}',1)[-1].lower() in ('result_code','resultcode')]
        for code in codes:
            if code not in ('0', '1', '200', 'Success', 'SUCCESS'):
                raise ApiError('11번가 오류 코드: '+string(code))
        if not codes and not self.records(root):
            raise ApiError('11번가 응답 구조를 확인할 수 없습니다. 빈 주문 목록으로 간주하지 않습니다.')
        return root

    @staticmethod
    def records(root):
        result = []
        for node in root.iter():
            fields = {x.tag.rsplit('}', 1)[-1]: (x.text or '').strip() for x in node if len(x) == 0}
            if fields.get('ordNo') and fields.get('ordPrdSeq'):
                result.append(fields)
        return result

    @staticmethod
    def parse(j, status):
        def first(*keys):
            return next((j[k] for k in keys if j.get(k)), '')
        add = first('addPrdYn') or 'N'
        item = ':'.join([j['ordNo'], j['ordPrdSeq'], add, first('addPrdNo') or 'null'])
        return Order('11st', item, j['ordNo'], first('prdNo'), first('ordNm','ordName'),
                     first('ordPrtblTel','ordPrtblNo','ordTel'), first('rcvrNm','rcvrName'),
                     first('rcvrPrtblNo','rcvrPrtblTel','rcvrTlphn'), first('rcvrMailNo','rcvrZipCode'),
                     first('rcvrBaseAddr','rcvrAddr')+' '+first('rcvrDtlsAddr'), first('prdNm'),
                     first('slctPrdOptNm','optNm'), int(first('ordQty') or 0), first('ordAmt','selPrc') or '0',
                     status, status in ('complete','packaging') and add != 'Y', first('invcNo'), first('dlvCn'), j)

    def fetch(self, start, end):
        for a, b in windows(start, end, hours=24):
            for status in ('complete', 'packaging'):
                root = self.call(f"/ordservices/{status}/{a:%Y%m%d%H%M}/{b:%Y%m%d%H%M}")
                records = self.records(root)
                # This API caps results. Split full days rather than silently truncate at 3,000.
                if len(records) >= 3000:
                    yield from self._split_fetch(a, b, status)
                else:
                    yield from (self.parse(x,status) for x in records)

    def _split_fetch(self, a, b, status):
        if b-a <= timedelta(minutes=1):
            raise ApiError('11번가 1분 조회 한도 3,000건에 도달했습니다. 수집을 완료로 기록하지 않습니다.')
        mid = a+(b-a)/2
        for x,y in ((a,mid),(mid,b)):
            root = self.call(f'/ordservices/{status}/{x:%Y%m%d%H%M}/{y:%Y%m%d%H%M}')
            rows = self.records(root)
            if len(rows) >= 3000:
                yield from self._split_fetch(x,y,status)
            else:
                yield from (self.parse(v,status) for v in rows)

    def detail(self, order):
        root = self.call('/claimservice/orderlistalladdr/'+quote(order.order_id, safe=''))
        rows = self.records(root)
        matches = [x for x in rows if x.get('ordPrdSeq') == order.raw['ordPrdSeq']]
        if len(matches) != 1:
            raise ApiError('11번가 주문 상태를 하나로 조회할 수 없습니다.')
        j = matches[0]
        # Only explicitly recognised status text can authorize shipment.
        status_text = j.get('ordStatNm') or j.get('ordPrdStatNm') or ''
        status = {'결제완료':'complete','배송준비중':'packaging','배송중':'shipping','배송완료':'delivered'}.get(status_text, 'unknown')
        merged = dict(order.raw)
        merged.update(j)
        return self.parse(merged, status)

    def prepare(self, order):
        order = self.detail(order)
        if order.ready and order.status == 'complete':
            j = order.raw
            values = [j['ordNo'], j['ordPrdSeq'], j.get('addPrdYn') or 'N', j.get('addPrdNo') or 'null', j['dlvNo']]
            self.call('/ordservices/reqpackaging/'+'/'.join(quote(v,safe='') for v in values), safe=False)
            order = self.detail(order)
            if order.status != 'packaging':
                raise ApiError('11번가 발주확인이 완료되지 않았습니다.')
        return order

    def ship(self, order, tracking):
        self.ship_group([order],tracking)

    def ship_group(self, orders, tracking):
        j = orders[0].raw
        dlv = j.get('dlvNo')
        if not dlv:
            raise ApiError('11번가 배송번호가 누락되었습니다.')
        root = self.call('/claimservice/orderlistalladdr/'+quote(orders[0].order_id,safe=''))
        rows = [v for v in self.records(root) if v.get('dlvNo') == dlv]
        requested = {o.raw['ordPrdSeq'] for o in orders}
        required = {v['ordPrdSeq'] for v in rows}
        if not rows or requested != required:
            raise ApiError('11번가 동일 배송번호의 전체 상품 송장이 필요합니다. 부분발송은 자동 처리하지 않습니다.')
        if any((v.get('ordStatNm') or v.get('ordPrdStatNm')) != '배송준비중' for v in rows):
            raise ApiError('11번가 묶음 주문 전체가 배송준비중이 아닙니다.')
        path = f"/ordservices/reqdelivery/{now():%Y%m%d%H%M}/01/00007/{tracking}/{quote(dlv,safe='')}"
        self.call(path, safe=False)


FACTORY = {'naver': Naver, 'coupang': Coupang, 'auction': Esm, 'gmarket': Esm, 'kakao': Kakao, '11st': Elevenst}


def connector(channel, settings):
    return FACTORY[channel](channel, settings.credentials(channel))
