from __future__ import annotations

import base64
import ctypes
import json
import os
import sqlite3
import sys
import threading
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path

KST = timezone(timedelta(hours=9))
CHANNELS = {'naver': '스마트스토어(엘와이엘)', 'coupang': '쿠팡(엘엘지점)',
            '11st': '11번가', 'auction': '옥션', 'gmarket': 'G마켓', 'kakao': '카카오톡스토어'}


def now():
    return datetime.now(KST)


def stamp():
    return now().isoformat(timespec='seconds')


def resource(name):
    return Path(getattr(sys, '_MEIPASS', Path(__file__).resolve().parent.parent)) / name


def default_home():
    return Path(os.environ.get('LOCALAPPDATA', str(Path.home()))) / 'ShoppingCollector'


def atomic_json(path, obj):
    path = Path(path)
    tmp = path.with_suffix('.tmp')
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding='utf-8')
    os.replace(tmp, path)


class SecretStore:
    """Windows 사용자 계정에 묶인 DPAPI 저장소. 평문 대체 저장 없음."""
    def __init__(self, path):
        self.path = Path(path)

    @staticmethod
    def crypt(data, decrypt=False):
        if os.name != 'nt':
            raise RuntimeError('인증정보 저장은 Windows DPAPI 환경에서만 지원합니다.')
        from ctypes import wintypes

        class Blob(ctypes.Structure):
            _fields_ = [('cbData', wintypes.DWORD), ('pbData', ctypes.POINTER(ctypes.c_byte))]

        buf = ctypes.create_string_buffer(data)
        src = Blob(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_byte)))
        dst = Blob()
        fn = ctypes.windll.crypt32.CryptUnprotectData if decrypt else ctypes.windll.crypt32.CryptProtectData
        if not fn(ctypes.byref(src), None, None, None, None, 1, ctypes.byref(dst)):
            raise ctypes.WinError()
        try:
            return ctypes.string_at(dst.pbData, dst.cbData)
        finally:
            ctypes.windll.kernel32.LocalFree(dst.pbData)

    def load(self):
        if not self.path.exists():
            return {}
        try:
            return json.loads(self.crypt(self.path.read_bytes(), True).decode('utf-8'))
        except Exception as e:
            raise RuntimeError('인증정보를 복호화할 수 없습니다. 저장한 Windows 사용자로 실행해 주세요.') from e

    def save(self, data):
        encrypted = self.crypt(json.dumps(data, ensure_ascii=False).encode('utf-8'))
        tmp = self.path.with_suffix('.tmp')
        tmp.write_bytes(encrypted)
        os.replace(tmp, self.path)


class Settings:
    def __init__(self, home):
        self.home = Path(home)
        self.home.mkdir(parents=True, exist_ok=True)
        self.path = self.home / 'settings.json'
        self.vault = SecretStore(self.home / 'credentials.dpapi')
        self.data = {'time': '09:30', 'schedule': False, 'lookback_days': 7,
                     'cs_days': 30, 'cs_schedule': True, 'close_action': 'ask',
                     'nicknames': dict(CHANNELS),
                     'output_dir': str(self.home / '출력'), 'amount_mode': 'api',
                     'boxes': 1, 'enabled': {c: False for c in CHANNELS}}
        if self.path.exists():
            self.data.update(json.loads(self.path.read_text(encoding='utf-8')))
        self.secrets = self.vault.load()
        self.lock = threading.RLock()

    def save(self):
        with self.lock:
            atomic_json(self.path, self.data)
            self.vault.save(self.secrets)

    def credentials(self, channel):
        with self.lock:
            return dict(self.secrets.get(channel, {}))


@dataclass
class Order:
    channel: str
    item_id: str
    order_id: str
    product_id: str = ''
    buyer: str = ''
    buyer_phone: str = ''
    receiver: str = ''
    phone: str = ''
    postcode: str = ''
    address: str = ''
    product: str = ''
    option: str = ''
    quantity: int = 1
    amount: str = '0'
    status: str = ''
    ready: bool = True
    tracking: str = ''
    memo: str = ''
    raw: dict = field(default_factory=dict)

    def validate(self):
        if self.channel not in CHANNELS or not self.item_id or not self.order_id:
            raise ValueError('API 주문의 채널·주문번호·상품주문번호가 누락되었습니다.')
        if self.quantity < 0:
            raise ValueError('주문 수량이 음수입니다.')


class Database:
    def __init__(self, path):
        self.path = str(path)
        with self.connect() as c:
            c.executescript('''
            PRAGMA journal_mode=WAL;
            CREATE TABLE IF NOT EXISTS orders(
              id INTEGER PRIMARY KEY, channel TEXT NOT NULL, item_id TEXT NOT NULL,
              order_id TEXT NOT NULL, alias TEXT UNIQUE, data TEXT NOT NULL,
              ready INTEGER NOT NULL, exported TEXT, batch TEXT, updated TEXT NOT NULL,
              UNIQUE(channel,item_id));
            CREATE TABLE IF NOT EXISTS state(key TEXT PRIMARY KEY,value TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY, at TEXT, level TEXT, message TEXT);
            CREATE TABLE IF NOT EXISTS shipments(
              order_pk INTEGER PRIMARY KEY, tracking TEXT NOT NULL, state TEXT NOT NULL,
              message TEXT NOT NULL, updated TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS batches(id TEXT PRIMARY KEY,path TEXT NOT NULL,count INTEGER,at TEXT);
            CREATE TABLE IF NOT EXISTS export_identifiers(
              batch TEXT NOT NULL,order_pk INTEGER NOT NULL,value TEXT NOT NULL,
              PRIMARY KEY(batch,order_pk,value));
            CREATE INDEX IF NOT EXISTS export_identifier_value ON export_identifiers(value);
            ''')
            if 'export_data' not in {r[1] for r in c.execute('PRAGMA table_info(orders)')}:
                c.execute('ALTER TABLE orders ADD COLUMN export_data TEXT')

    @contextmanager
    def connect(self):
        c = sqlite3.connect(self.path, timeout=30)
        c.row_factory = sqlite3.Row
        try:
            with c:
                yield c
        finally:
            c.close()

    def event(self, message, level='INFO'):
        with self.connect() as c:
            c.execute('INSERT INTO events(at,level,message) VALUES(?,?,?)', (stamp(), level, message))

    def get_state(self, key, default=None):
        with self.connect() as c:
            r = c.execute('SELECT value FROM state WHERE key=?', (key,)).fetchone()
            return r['value'] if r else default

    def set_state(self, key, value):
        with self.connect() as c:
            c.execute('INSERT INTO state VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value', (key, str(value)))

    def upsert(self, order):
        order.validate()
        with self.connect() as c:
            old = c.execute('SELECT * FROM orders WHERE channel=? AND item_id=?', (order.channel, order.item_id)).fetchone()
            data = json.dumps(asdict(order), ensure_ascii=False)
            if old:
                c.execute('UPDATE orders SET data=?,ready=?,updated=? WHERE id=?', (data, int(order.ready), stamp(), old['id']))
                return old['id'], False
            cur = c.execute('INSERT INTO orders(channel,item_id,order_id,data,ready,updated) VALUES(?,?,?,?,?,?)',
                            (order.channel, order.item_id, order.order_id, data, int(order.ready), stamp()))
            pk = cur.lastrowid
            # Numeric 18-digit ID avoids channel collisions and Excel floating point loss (stored as text).
            alias = str(810000000000000000 + pk)
            c.execute('UPDATE orders SET alias=? WHERE id=?', (alias, pk))
            return pk, True

    def orders(self, pending=False, ids=None):
        sql = 'SELECT o.*,s.state AS ship_state,s.tracking AS sent_tracking FROM orders o LEFT JOIN shipments s ON s.order_pk=o.id'
        args = []
        if pending:
            sql += " WHERE o.ready=1 AND o.exported IS NULL AND (s.state IS NULL OR s.state NOT IN ('confirmed','submitted','uncertain','sending'))"
        if ids is not None:
            if not ids:
                return []
            sql += (' AND ' if pending else ' WHERE ') + 'o.id IN (' + ','.join('?' for _ in ids) + ')'
            args += list(ids)
        sql += ' ORDER BY o.id DESC'
        with self.connect() as c:
            return [dict(r) for r in c.execute(sql, args)]

    def resolve(self, alias):
        with self.connect() as c:
            r = c.execute('SELECT * FROM orders WHERE alias=?', (alias,)).fetchone()
            return dict(r) if r else None

    def shipment(self, pk):
        with self.connect() as c:
            r = c.execute('SELECT * FROM shipments WHERE order_pk=?', (pk,)).fetchone()
            return dict(r) if r else None

    def get_order(self, pk):
        with self.connect() as c:
            r = c.execute('SELECT * FROM orders WHERE id=?', (pk,)).fetchone()
            return dict(r) if r else None

    def original_orders(self, number):
        with self.connect() as c:
            return [dict(r) for r in c.execute('SELECT * FROM orders WHERE order_id=? AND exported IS NOT NULL', (number,))]

    def set_shipment(self, pk, tracking, state, message):
        with self.connect() as c:
            c.execute('INSERT INTO shipments VALUES(?,?,?,?,?) ON CONFLICT(order_pk) DO UPDATE SET tracking=excluded.tracking,state=excluded.state,message=excluded.message,updated=excluded.updated',
                      (pk, tracking, state, message, stamp()))

    def mark_export(self, ids, batch, path):
        with self.connect() as c:
            c.executemany('UPDATE orders SET exported=?,batch=? WHERE id=?', [(stamp(), batch, i) for i in ids])
            c.execute('INSERT INTO batches VALUES(?,?,?,?)', (batch, str(path), len(ids), stamp()))

    def events(self, limit=200):
        with self.connect() as c:
            return [dict(r) for r in c.execute('SELECT * FROM events ORDER BY id DESC LIMIT ?', (limit,))]


class ProcessLock:
    def __init__(self, home, name='worker'):
        self.path = Path(home) / (name + '.lock')
        self.file = None

    def __enter__(self):
        self.file = self.path.open('a+b')
        self.file.seek(0)
        if self.path.stat().st_size == 0:
            self.file.write(b'0')
            self.file.flush()
        self.file.seek(0)
        try:
            if os.name == 'nt':
                import msvcrt
                msvcrt.locking(self.file.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(self.file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            self.file.close()
            self.file = None
            raise RuntimeError('다른 작업이 실행 중입니다. 완료 후 다시 실행해 주세요.')
        return self

    def __exit__(self, *args):
        if self.file:
            self.file.close()
