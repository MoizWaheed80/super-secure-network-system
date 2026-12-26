#!/usr/bin/python3.12
"""Super Radius web panel. Listens only on this machine; nginx adds https in front of it."""
import base64, configparser, datetime as dt, hashlib, hmac, ipaddress, json, mimetypes, os, re, secrets, sys, threading, traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import psycopg2, psycopg2.extras
from decimal import Decimal
import billing
from superradius import hash_password, mac, radclient

CONFIG = configparser.ConfigParser(interpolation=None)
WEB = os.path.join(os.path.dirname(os.path.realpath(__file__)), 'web')
IDLE, LONGEST, COOKIE = '8 hours', '7 days', 'sr_session'
GET, POST = {}, {}
hashing = threading.BoundedSemaphore(2)   # password checks are heavy on purpose, so only two run at once
NO_USER = hash_password(secrets.token_hex(8))


class Bad(Exception):
    def __init__(self, message, status=400):
        super().__init__(message); self.status = status


def right_password(password, stored):
    _, salt, want = stored.split('$')
    with hashing:
        got = hashlib.scrypt(password.encode(), salt=base64.b64decode(salt), n=2**15, r=8, p=1, maxmem=2**26)
    return hmac.compare_digest(got, base64.b64decode(want))


def plain(v):
    if isinstance(v, dt.datetime):
        return round(v.timestamp() * 1000)
    if isinstance(v, dt.date):
        return v.isoformat()
    if isinstance(v, Decimal):
        return float(v)
    raise TypeError(type(v))


def rows(db, sql, args=()):
    db.execute(sql, args)
    return [dict(r) for r in db.fetchall()]


ALL, STAFF, ADMIN = ('admin', 'manager', 'viewer'), ('admin', 'manager'), ('admin',)


def route(table, path, who=None):
    """who may use it. Reading is open to everyone who signed in, and shows a manager only their own customers."""
    def add(fn):
        table[path] = (fn, who or (ALL if table is GET else ADMIN)); return fn
    return add


def text(b, key, limit=200, need=None):
    v = b.get(key)
    v = v.strip() if isinstance(v, str) else ''
    if need and not v:
        raise Bad(f'{need} is empty.')
    if len(v) > limit or any(ord(c) < 32 and c not in '\n\t' for c in v):
        raise Bad(f'{need or key} is not valid.')
    return v or None


def number(b, key, name, low, high, whole=True):
    v = b.get(key)
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not low <= v <= high or (whole and v != int(v)):
        raise Bad(f'{name} must be from {low:g} to {high:g}.')
    return int(v) if whole else v


def ids(b):
    v = b.get('ids')
    if not isinstance(v, list) or not v or len(v) > 5000 or not all(type(i) is int for i in v):
        raise Bad('Tick at least one user first.')
    return v


def team(db, me):
    """The managers whose customers this person may see. None means everyone's."""
    if me['role'] != 'manager':
        return None
    return [r['id'] for r in rows(db, 'WITH RECURSIVE t AS (SELECT id FROM panel_users WHERE id = %s UNION SELECT p.id FROM panel_users p JOIN t ON p.parent_id = t.id) SELECT id FROM t', (me['id'],))]


OWN = '(%(team)s::int[] IS NULL OR c.manager_id = ANY(%(team)s::int[]))'
OWN_NAME = f'(%(team)s::int[] IS NULL OR username IN (SELECT c.username FROM customers c WHERE {OWN}))'


# ---- reading ----

LIVE = 'SELECT DISTINCT ON (o.username) o.username, host(o.ip) AS ip, o.mac, o.started_at AS start, o.updated_at, o.down_bytes AS dl, o.up_bytes AS ul, host(o.nas) AS nas FROM online o JOIN customers c ON c.username = o.username WHERE ' + OWN + ' ORDER BY o.username, o.started_at DESC'


@route(GET, 'data')
def data(db, me, q):
    t = {'team': team(db, me)}
    out = {'now': dt.datetime.now(dt.timezone.utc), 'me': rows(db, 'SELECT id, username, role, balance, debt FROM panel_users WHERE id = %s', (me['id'],))[0]}
    out['users'] = rows(db, f'''SELECT c.id, c.username, c.full_name, c.phone, c.address, c.notes, c.profile_id, c.manager_id, c.enabled, c.expires_at AS expiration, host(c.static_ip) AS static_ip,
        c.mac_lock, c.max_sessions, c.created_at, coalesce(u.down_bytes, 0) AS today_dl, coalesce(u.up_bytes, 0) AS today_ul
        FROM customers c LEFT JOIN usage_daily u ON u.username = c.username AND u.day = current_date WHERE {OWN} ORDER BY c.id''', t)
    out['online'] = rows(db, LIVE, t)
    out['profiles'] = rows(db, 'SELECT id, name, down_kbps, up_kbps, pool, price, vat, period_amount, period_unit FROM profiles ORDER BY id')
    out['team'] = rows(db, 'SELECT id, username, role, enabled, parent_id, full_name, phone, discount_rate, balance, debt, created_at FROM panel_users WHERE %(team)s::int[] IS NULL OR id = ANY(%(team)s::int[]) ORDER BY id', t)
    out['nas'] = rows(db, 'SELECT n.id, n.nasname, n.shortname, n.coa_port, (SELECT max(updated_at) FROM sessions WHERE nas = n.nasname::inet) AS last_report FROM nas n ORDER BY n.id')
    out['settings'] = {r['key']: r['value'] for r in rows(db, 'SELECT key, value FROM settings')}
    out['hours'] = rows(db, f'''SELECT t AS at, (SELECT count(DISTINCT username) FROM sessions s WHERE s.started_at <= t AND coalesce(s.stopped_at, now()) >= t AND {OWN_NAME}) AS n
        FROM generate_series(now() - interval '23 hours', now(), interval '1 hour') t''', t)
    return out


@route(GET, 'health')
def health(db, me, q):
    attrs = {'Message-Authenticator': '0x00'}
    return {'radius': 'Access-Accept' in radclient('127.0.0.1:1812', 'status', CONFIG['local']['secret'], attrs)}


@route(GET, 'user')
def user(db, me, q):
    r = rows(db, f'SELECT c.username FROM customers c WHERE c.id = %(id)s AND {OWN}', {'id': int(q.get('id', 0)), 'team': team(db, me)})
    if not r:
        raise Bad('This user does not exist.', 404)
    u = (r[0]['username'],)
    return {'usage': rows(db, "SELECT day, down_bytes AS dl, up_bytes AS ul FROM usage_daily WHERE username = %s AND day > current_date - 31 ORDER BY day", u),
            'sessions': rows(db, SESSIONS + ' WHERE username = %s ORDER BY id DESC LIMIT 200', u),
            'logins': rows(db, 'SELECT id, at, mac, accepted, reason FROM auth_log WHERE username = %s ORDER BY id DESC LIMIT 100', u)}


SESSIONS = 'SELECT id, username, host(ip) AS ip, mac, host(nas) AS nas, started_at AS start, stopped_at AS stop, seconds, down_bytes AS dl, up_bytes AS ul, cause FROM sessions'


@route(GET, 'sessions')
def sessions(db, me, q):
    return rows(db, f'{SESSIONS} WHERE {OWN_NAME} ORDER BY id DESC LIMIT 5000', {'team': team(db, me)})


@route(GET, 'logins')
def logins(db, me, q):
    return rows(db, f'SELECT id, at, username, mac, nas, accepted, reason FROM auth_log WHERE {OWN_NAME} ORDER BY id DESC LIMIT 5000', {'team': team(db, me)})


@route(GET, 'usage')
def usage(db, me, q):
    a = {'days': max(1, min(int(q.get('days', 30)), 366)), 'team': team(db, me)}
    part = f'FROM usage_daily WHERE day > current_date - %(days)s AND {OWN_NAME}'
    return {'days': rows(db, f'SELECT day, sum(down_bytes)::bigint AS dl, sum(up_bytes)::bigint AS ul {part} GROUP BY day ORDER BY day', a),
            'users': rows(db, f'SELECT row_number() OVER () AS id, * FROM (SELECT username, sum(down_bytes)::bigint AS dl, sum(up_bytes)::bigint AS ul {part} GROUP BY username ORDER BY sum(down_bytes + up_bytes) DESC) x', a)}


@route(GET, 'log')
def log(db, me, q):
    own = me['username'] if me['role'] == 'manager' else None
    return rows(db, 'SELECT id, at, who, event, detail, ip FROM panel_log WHERE %s::text IS NULL OR who = %s ORDER BY id DESC LIMIT 5000', (own, own))


@route(GET, 'invoices')
def invoices(db, me, q):
    return rows(db, f'''SELECT i.id, i.number, i.customer_id, c.username, c.full_name, i.created_at, i.created_by, i.items, i.subtotal, i.discount, i.vat, i.total, i.due, i.paid_at, i.method, i.cancelled_at, i.note
        FROM invoices i JOIN customers c ON c.id = i.customer_id WHERE {OWN} AND (%(user)s::int IS NULL OR i.customer_id = %(user)s) ORDER BY i.id DESC LIMIT 10000''', {'team': team(db, me), 'user': int(q['user']) if 'user' in q else None})


@route(GET, 'renewals')
def renewals(db, me, q):
    return rows(db, f'''SELECT a.id, a.at, a.customer_id, c.username, p.name AS profile, m.username AS manager, a.user_price, a.cost, a.old_expires_at, a.new_expires_at, a.created_by, a.refunded_at
        FROM activations a JOIN customers c ON c.id = a.customer_id JOIN profiles p ON p.id = a.profile_id LEFT JOIN panel_users m ON m.id = a.manager_id WHERE {OWN} AND (NOT %(today)s OR a.at >= current_date) ORDER BY a.id DESC LIMIT 10000''', {'team': team(db, me), 'today': q.get('today') == '1'})


@route(GET, 'journal')
def journal(db, me, q):
    return rows(db, '''SELECT j.id, j.at, j.manager_id, m.username AS manager, j.operation, j.amount, j.balance, j.debt, j.detail, j.who FROM journal j JOIN panel_users m ON m.id = j.manager_id
        WHERE (%(team)s::int[] IS NULL OR j.manager_id = ANY(%(team)s::int[])) ORDER BY j.id DESC LIMIT 10000''', {'team': team(db, me)})


@route(GET, 'sales')
def sales(db, me, q):
    """Money per day. Billed counts invoices made that day, received counts payments that came in that day. Cancelled ones count in neither."""
    return rows(db, f'''SELECT d::date AS day, (SELECT coalesce(sum(i.total), 0) FROM invoices i JOIN customers c ON c.id = i.customer_id WHERE i.cancelled_at IS NULL AND i.created_at >= d AND i.created_at < d + interval '1 day' AND {OWN}) AS billed,
        (SELECT coalesce(sum(i.total), 0) FROM invoices i JOIN customers c ON c.id = i.customer_id WHERE i.cancelled_at IS NULL AND i.paid_at >= d AND i.paid_at < d + interval '1 day' AND {OWN}) AS received
        FROM generate_series(current_date::timestamptz - make_interval(days => %(days)s - 1), current_date::timestamptz, interval '1 day') d ORDER BY d''', {'team': team(db, me), 'days': max(1, min(int(q.get('days', 30)), 366))})


# ---- changing ----

def note(db, me, event, detail):
    db.execute('INSERT INTO panel_log (who, event, detail, ip) VALUES (%s, %s, %s, %s)', (me['username'], event, detail[:1000], me['ip']))


def drop(db, names):
    """Asks the router to disconnect these users. Returns how many it did, and a message if it could not do them all."""
    found = rows(db, 'SELECT o.username, coalesce(o.login, o.username) AS login, o.session_id, n.nasname, n.secret, n.coa_port FROM online o JOIN nas n ON n.nasname = host(o.nas) WHERE o.username = ANY(%s)', (names,))
    done, problem, silent = 0, None, set()
    for r in found:
        if r['nasname'] in silent:
            continue
        out = radclient(f"{r['nasname']}:{r['coa_port']}", 'disconnect', r['secret'], {'User-Name': r['login'], 'Acct-Session-Id': r['session_id']})
        if 'Disconnect-ACK' in out:
            done += 1
        elif 'Disconnect-NAK' in out:
            problem = f"The router refused to disconnect {r['username']}."
        else:
            silent.add(r['nasname']); problem = 'The router did not answer the disconnect request.'
    return done, problem


def names_of(db, me, chosen):
    found = rows(db, f'SELECT c.id, c.username, c.enabled, c.expires_at, c.profile_id, c.manager_id FROM customers c WHERE c.id = ANY(%(ids)s) AND {OWN} ORDER BY c.id FOR UPDATE', {'ids': chosen, 'team': team(db, me)})
    if len(found) != len(set(chosen)):
        raise Bad('Some of these users were deleted. Reload the page and choose again.')
    return found


def summary(found):
    n = [f['username'] for f in found]
    return ', '.join(n[:20]) + (f' and {len(n) - 20} more' if len(n) > 20 else '')


@route(POST, 'user', STAFF)
def save_user(db, me, b):
    v = dict(full_name=text(b, 'full_name'), phone=text(b, 'phone', 40), address=text(b, 'address', 300), notes=text(b, 'notes', 2000),
             profile_id=number(b, 'profile_id', 'Profile', 1, 2**31 - 1), max_sessions=number(b, 'max_sessions', 'Devices at the same time', 1, 50), enabled=b.get('enabled') is True)
    try:
        v['static_ip'] = str(ipaddress.IPv4Address(text(b, 'static_ip', 40))) if text(b, 'static_ip', 40) else None
    except ValueError:
        raise Bad('The fixed address is not right. Write it like 100.64.0.5.')
    try:
        v['mac_lock'] = mac(text(b, 'mac_lock', 40)) if text(b, 'mac_lock', 40) else None
    except ValueError:
        raise Bad('The device number is not right. Write it like AA:BB:CC:00:11:22.')
    boss = me['role'] == 'admin'
    if boss:
        v['manager_id'] = number(b, 'manager_id', 'Owner', 0, 2**31 - 1) or None
        if v['manager_id'] and not rows(db, "SELECT 1 FROM panel_users WHERE id = %s AND role = 'manager'", (v['manager_id'],)):
            raise Bad('Choose a manager for this user.')
    if boss and 'expires' in b:
        if b['expires']:
            try:
                v['expires_at'] = dt.datetime.fromisoformat(b['expires'])
            except (ValueError, TypeError):
                raise Bad('The expiry date is not valid.')
        else:
            v['expires_at'] = None
    password = b.get('password') or ''
    if not isinstance(password, str) or len(password) > 120:
        raise Bad('The password is not valid.')
    if password:
        v['password'] = password
    if b.get('id'):
        old = names_of(db, me, [number(b, 'id', 'User', 1, 2**31 - 1)])[0]
        if not boss:   # these cost money or affect the network, so a manager cannot change them by editing
            for k in ('profile_id', 'max_sessions', 'static_ip'):
                del v[k]
        db.execute('UPDATE customers SET ' + ', '.join(f'{k} = %s' for k in v) + ' WHERE id = %s', [*v.values(), old['id']])
        note(db, me, 'User edited', old['username'] + (', new password' if password else ''))
        return {'id': old['id'], 'drop': [old['username']] if old['enabled'] and not v['enabled'] else []}
    v['username'] = text(b, 'username', 100, 'Username').lower()
    if not password:
        raise Bad('Password is empty.')
    if not boss:   # a manager's new customer starts expired, and connects after the first paid renewal
        v.update(manager_id=me['id'], expires_at=dt.datetime.now(dt.timezone.utc), static_ip=None, max_sessions=1)
    v.setdefault('expires_at', None)
    db.execute(f"INSERT INTO customers ({', '.join(v)}) VALUES ({', '.join(['%s'] * len(v))}) RETURNING id", list(v.values()))
    new = db.fetchone()['id']; note(db, me, 'User added', v['username'])
    return {'id': new}


@route(POST, 'extend')
def extend(db, me, b):
    n, unit = number(b, 'amount', 'Length', 1, 366), b.get('unit')
    if unit not in ('days', 'months'):
        raise Bad('Choose days or months.')
    found = names_of(db, me, ids(b))
    never = [f['username'] for f in found if f['expires_at'] is None]
    if never:
        raise Bad(f'{never[0]} has no end date, so extra time is not needed. Take them out and try again. No one was changed.')
    ended = [f['username'] for f in found if f['expires_at'] <= dt.datetime.now(dt.timezone.utc)]
    # Unused time is kept: before expiry it adds to the old date, after expiry it starts now.
    db.execute(f"UPDATE customers SET expires_at = greatest(expires_at, now()) + make_interval({unit} => %s) WHERE id = ANY(%s)", (n, [f['id'] for f in found]))
    note(db, me, 'Extended without charge', f"{n} {unit}: {summary(found)}")
    return {'count': len(found), 'drop': ended}   # someone on the expired pool must reconnect to get their speed back


@route(POST, 'quote', STAFF)
def quote(db, me, b):
    lines = billing.quote(db, names_of(db, me, ids(b)), b.get('profile_id') and number(b, 'profile_id', 'Profile', 1, 2**31 - 1))
    charged = {}
    for q in lines:
        if q['manager']:
            m = charged.setdefault(q['manager']['id'], {'manager': q['manager']['username'], 'balance': q['manager']['balance'], 'cost': Decimal(0)}); m['cost'] += q['cost']
    return {'count': len(lines), 'total': sum(q['user'] for q in lines), 'until': lines[0]['until'] if len(lines) == 1 else None, 'charged': list(charged.values())}


@route(POST, 'renew', STAFF)
def renew(db, me, b):
    found, key = names_of(db, me, ids(b)), b.get('key')
    if not isinstance(key, str) or not re.fullmatch(r'[\w-]{16,64}', key):
        raise Bad('Reload the page and try again.')
    lines = billing.activate(db, found, b.get('profile_id') and number(b, 'profile_id', 'Profile', 1, 2**31 - 1), b.get('paid') is True, b.get('method'), key, me['username'])
    if lines:
        note(db, me, 'Renewed', summary(found))
    now = dt.datetime.now(dt.timezone.utc)
    return {'count': len(found), 'drop': [f['username'] for f in found if lines and f['expires_at'] <= now]}


@route(POST, 'refund')
def refund(db, me, b):
    name = billing.refund(db, number(b, 'id', 'Renewal', 1, 2**31 - 1), me['username'])
    note(db, me, 'Refunded', name); return {}


@route(POST, 'invoice', STAFF)
def new_invoice(db, me, b):
    c, items = names_of(db, me, [number(b, 'customer_id', 'User', 1, 2**31 - 1)])[0], []
    if not isinstance(b.get('items'), list) or not 1 <= len(b['items']) <= 50:
        raise Bad('Add at least one line.')
    for i in b['items']:
        if not isinstance(i, dict):
            raise Bad('One of the lines is not valid.')
        items.append({'item': text(i, 'item', 200, 'Item'), 'qty': number(i, 'qty', 'Quantity', 1, 100000), 'price': str(billing.money(str(number(i, 'price', 'Price', 0, 99_999_999, whole=False))))})
    method = b.get('method')
    if b.get('paid') is True and method not in billing.METHODS:
        raise Bad('Choose how the customer paid.')
    due = b.get('due') and dt.date.fromisoformat(str(b['due']))
    n = billing.add_invoice(db, c, items, str(number(b, 'discount', 'Discount', 0, 999_999_999, whole=False)), str(number(b, 'vat', 'VAT', 0, 100, whole=False)), me['username'], b.get('paid') is True, method, due or None, text(b, 'note', 500))
    note(db, me, 'Invoice added', c['username']); return {'id': n}


@route(POST, 'pay', STAFF)
def pay(db, me, b):
    if b.get('method') not in billing.METHODS:
        raise Bad('Choose how the customer paid.')
    done = rows(db, f'UPDATE invoices i SET paid_at = now(), method = %(method)s FROM customers c WHERE c.id = i.customer_id AND i.id = ANY(%(ids)s) AND i.paid_at IS NULL AND i.cancelled_at IS NULL AND {OWN} RETURNING i.number', {'method': b['method'], 'ids': ids(b), 'team': team(db, me)})
    if not done:
        raise Bad('These bills are already paid or cancelled. Choose an unpaid bill.')
    note(db, me, 'Payment received', ', '.join(d['number'] for d in done)); return {'count': len(done)}


@route(POST, 'cancel-invoice')
def cancel_invoice(db, me, b):
    n = number(b, 'id', 'Invoice', 1, 2**31 - 1)
    if rows(db, 'SELECT 1 FROM activations WHERE invoice_id = %s AND refunded_at IS NULL', (n,)):
        raise Bad('This bill came from a renewal. Open Renewals and give the money back there.')
    done = rows(db, 'UPDATE invoices SET cancelled_at = now() WHERE id = %s AND cancelled_at IS NULL RETURNING number', (n,))
    if not done:
        raise Bad('This bill is already cancelled.')
    note(db, me, 'Invoice cancelled', done[0]['number']); return {}


@route(POST, 'account')
def save_account(db, me, b):
    v = {'full_name': text(b, 'full_name'), 'phone': text(b, 'phone', 40), 'role': b.get('role'), 'enabled': b.get('enabled') is True,
         'discount_rate': str(number(b, 'discount_rate', 'Discount', 0, 100, whole=False)), 'parent_id': number(b, 'parent_id', 'Above them', 0, 2**31 - 1) or None}
    if v['role'] not in ALL:
        raise Bad('Choose a role.')
    password, n = b.get('password') or '', b.get('id') and number(b, 'id', 'Account', 1, 2**31 - 1)
    if password and (not isinstance(password, str) or not 10 <= len(password) <= 200):
        raise Bad('The password must have at least 10 characters.')
    if v['role'] != 'manager':
        v['parent_id'] = None
    if password:
        v['password_hash'] = hash_password(password)
    if not n:
        if not password:
            raise Bad('Password is empty.')
        v['username'] = text(b, 'username', 60, 'Username').lower()
        db.execute(f"INSERT INTO panel_users ({', '.join(v)}) VALUES ({', '.join(['%s'] * len(v))}) RETURNING id", list(v.values())); n = db.fetchone()['id']
        note(db, me, 'Account added', v['username']); return {'id': n}
    old = rows(db, 'SELECT username, role, balance, debt FROM panel_users WHERE id = %s FOR UPDATE', (n,))
    if not old:
        raise Bad('This account does not exist.', 404)
    if n == me['id'] and (v['role'] != 'admin' or not v['enabled']):
        raise Bad('You cannot take away your own admin access.')
    if old[0]['role'] == 'manager' and v['role'] != 'manager' and (old[0]['balance'] or old[0]['debt'] or rows(db, 'SELECT 1 FROM customers WHERE manager_id = %s UNION SELECT 1 FROM panel_users WHERE parent_id = %s', (n, n))):
        raise Bad('This manager still has users, managers or money. Move or clear those first.')
    if v['parent_id'] and rows(db, 'WITH RECURSIVE t AS (SELECT id FROM panel_users WHERE id = %s UNION SELECT p.id FROM panel_users p JOIN t ON p.parent_id = t.id) SELECT 1 FROM t WHERE id = %s', (n, v['parent_id'])):
        raise Bad('A manager cannot be placed under themselves.')
    db.execute('UPDATE panel_users SET ' + ', '.join(f'{k} = %s' for k in v) + ' WHERE id = %s', [*v.values(), n])
    if password or not v['enabled']:
        db.execute('DELETE FROM panel_sessions WHERE user_id = %s AND token_hash <> %s', (n, me['token']))
    note(db, me, 'Account edited', old[0]['username'] + (', new password' if password else '')); return {'id': n}


@route(POST, 'money')
def manager_money(db, me, b):
    n, kind, amount = number(b, 'id', 'Manager', 1, 2**31 - 1), b.get('kind'), billing.money(str(number(b, 'amount', 'Amount', 0.01, 99_999_999, whole=False)))
    m = rows(db, "SELECT username FROM panel_users WHERE id = %s AND role = 'manager'", (n,))
    if not m:
        raise Bad('Choose a manager.')
    moves = {'deposit': ('Deposit', amount, 0), 'loan': ('Deposit on credit', amount, amount), 'withdraw': ('Withdrawal', -amount, 0), 'debt': ('Debt paid', Decimal(0), -amount)}
    if kind not in moves:
        raise Bad('Choose what to do.')
    name, change, debt = moves[kind]
    billing.move(db, n, name, change, me['username'], text(b, 'comment') or '', debt)
    note(db, me, name, f"{billing.pkr(amount)}, {m[0]['username']}"); return {}


@route(POST, 'enable', STAFF)
def enable(db, me, b):
    on, found = b.get('on') is True, names_of(db, me, ids(b))
    db.execute('UPDATE customers SET enabled = %s WHERE id = ANY(%s)', (on, [f['id'] for f in found]))
    note(db, me, 'Enabled' if on else 'Disabled', summary(found))
    return {'count': len(found), 'drop': [] if on else [f['username'] for f in found]}


@route(POST, 'disconnect', STAFF)
def disconnect(db, me, b):
    found = names_of(db, me, ids(b)); note(db, me, 'Disconnected', summary(found))
    return {'drop': [f['username'] for f in found], 'must': True}


@route(POST, 'profile')
def save_profile(db, me, b):
    if b.get('period_unit') not in ('months', 'days'):
        raise Bad('Choose months or days.')
    v = (text(b, 'name', 100, 'Name'), number(b, 'down_kbps', 'Download', 1, 100_000_000), number(b, 'up_kbps', 'Upload', 1, 100_000_000), text(b, 'pool', 100), str(number(b, 'price', 'Price', 0, 99_999_999, whole=False)),
         str(number(b, 'vat', 'VAT', 0, 100, whole=False)), number(b, 'period_amount', 'Lasts for', 1, 366), b['period_unit'])
    if b.get('id'):
        db.execute('UPDATE profiles SET name=%s, down_kbps=%s, up_kbps=%s, pool=%s, price=%s, vat=%s, period_amount=%s, period_unit=%s WHERE id=%s', (*v, number(b, 'id', 'Profile', 1, 2**31 - 1)))
        if not db.rowcount:
            raise Bad('This plan was deleted. Reload the page.', 404)
    else:
        db.execute('INSERT INTO profiles (name, down_kbps, up_kbps, pool, price, vat, period_amount, period_unit) VALUES (%s,%s,%s,%s,%s,%s,%s,%s)', v)
    note(db, me, 'Profile saved', v[0]); return {}


@route(POST, 'settings')
def save_settings(db, me, b):
    rate = text(b, 'expired_rate', 100, 'Speed for expired users')
    if not re.fullmatch(r'\d+[kM]?/\d+[kM]?', rate):
        raise Bad('Write the speed as upload/download, for example 256k/256k.')
    new = {'interim_seconds': str(number(b, 'interim_minutes', 'Usage report', 1, 60) * 60), 'expired_pool': text(b, 'expired_pool', 100) or '', 'expired_rate': rate}
    for k, v in new.items():
        db.execute('UPDATE settings SET value = %s WHERE key = %s', (v, k))
    note(db, me, 'Settings changed', ', '.join(f'{k} {v or "off"}' for k, v in new.items())); return {}


@route(POST, 'password', ALL)
def own_password(db, me, b):
    r = rows(db, 'SELECT password_hash FROM panel_users WHERE id = %s', (me['id'],))[0]
    new = b.get('new')
    too_many(db, me['username'], me['ip'])
    if not right_password(str(b.get('old') or ''), r['password_hash']):
        db.execute('INSERT INTO panel_tries (username, ip) VALUES (%s, %s)', (me['username'], me['ip'])); db.connection.commit()
        raise Bad('Your current password is not right.')
    if not isinstance(new, str) or not 10 <= len(new) <= 200:
        raise Bad('The new password must have at least 10 characters.')
    db.execute('UPDATE panel_users SET password_hash = %s WHERE id = %s', (hash_password(new), me['id']))
    db.execute('DELETE FROM panel_sessions WHERE user_id = %s AND token_hash <> %s', (me['id'], me['token']))
    note(db, me, 'Panel password changed', me['username']); return {}


# ---- signing in ----

sha = lambda t: hashlib.sha256(t.encode()).hexdigest()


def too_many(db, name, ip):
    r = rows(db, "SELECT count(*) FILTER (WHERE username = %s AND ip = %s) AS u, count(*) FILTER (WHERE ip = %s) AS i, count(*) FILTER (WHERE username = %s) AS a FROM panel_tries WHERE at > now() - interval '15 minutes'", (name, ip, ip, name))[0]
    if r['u'] >= 5 or r['i'] >= 20 or r['a'] >= 50:
        raise Bad('Too many wrong passwords. Wait 15 minutes and try again.', 429)


def sign_in(db, b, ip):
    name, password = (text(b, 'username', 100) or '').lower(), b.get('password')
    if not isinstance(password, str) or len(password) > 200:
        password = ''
    too_many(db, name, ip)
    found = rows(db, 'SELECT id, password_hash, enabled FROM panel_users WHERE username = %s', (name,))
    ok = right_password(password, found[0]['password_hash'] if found else NO_USER)
    if not (ok and found and found[0]['enabled']):
        db.execute('INSERT INTO panel_tries (username, ip) VALUES (%s, %s)', (name, ip)); db.connection.commit()
        raise Bad('The username or password is not right. Check both and try again.', 401)
    db.execute('DELETE FROM panel_tries WHERE username = %s AND ip = %s', (name, ip))
    token = secrets.token_urlsafe(32)
    db.execute('INSERT INTO panel_sessions (token_hash, user_id) VALUES (%s, %s)', (sha(token), found[0]['id']))
    note(db, {'username': name, 'ip': ip}, 'Signed in', '')
    return token


def who(db, token, ip):
    if not token:
        return None
    r = rows(db, f'''UPDATE panel_sessions s SET seen_at = now() FROM panel_users u WHERE u.id = s.user_id AND u.enabled AND s.token_hash = %s
        AND s.seen_at > now() - interval '{IDLE}' AND s.created_at > now() - interval '{LONGEST}' RETURNING u.id, u.username, u.role''', (sha(token),))
    return {**r[0], 'token': sha(token), 'ip': ip} if r else None


class Handler(BaseHTTPRequestHandler):
    server_version, sys_version, protocol_version, timeout = 'SuperRadius', '', 'HTTP/1.1', 60

    def log_message(self, *a):
        pass

    def reply(self, status, body, kind='application/json', extra=()):
        if kind == 'application/json':
            body = json.dumps(body, default=plain, ensure_ascii=False).encode()
        self.send_response(status)
        for k, v in [('Content-Type', kind + ('; charset=utf-8' if kind.startswith('text/') else '')), ('Content-Length', str(len(body))), ('Cache-Control', 'no-store' if kind == 'application/json' else 'no-cache'), *extra]:
            self.send_header(k, v)
        self.end_headers()
        if self.command != 'HEAD':
            self.wfile.write(body)

    def cookie(self):
        m = re.search(rf'(?:^|;\s*){COOKIE}=([\w-]+)', self.headers.get('Cookie', '')); return m and m[1]

    def set_cookie(self, token, age):
        return [('Set-Cookie', f'{COOKIE}={token}; Path=/; HttpOnly; Secure; SameSite=Strict; Max-Age={age}')]

    def do_GET(self):
        path, _, query = self.path.partition('?')
        if path.startswith('/api/'):
            return self.api(GET, path[5:], dict(re.findall(r'(\w+)=(\w+)', query)))
        full = os.path.realpath(os.path.join(WEB, path.lstrip('/') or 'index.html'))
        if not full.startswith(WEB + os.sep) or not os.path.isfile(full):
            return self.reply(404, b'Not found', 'text/plain')
        with open(full, 'rb') as f:
            self.reply(200, f.read(), mimetypes.guess_type(full)[0] or 'application/octet-stream')

    do_HEAD = do_GET

    def do_POST(self):
        size = self.headers.get('Content-Length', '')
        if not size.isdigit() or int(size) > 200_000:
            self.close_connection = True
            return self.reply(413, {'error': 'Too large.'})
        raw = self.rfile.read(int(size))
        # A page on another site cannot send this header, so it cannot act for someone who is signed in.
        if self.headers.get('X-Super-Radius') != '1' or not self.path.startswith('/api/'):
            return self.reply(403, {'error': 'Not allowed.'})
        try:
            body = json.loads(raw or b'{}')
            assert isinstance(body, dict)
        except (ValueError, AssertionError):
            return self.reply(400, {'error': 'Not valid.'})
        self.api(POST, self.path[5:], body)

    def api(self, table, name, args):
        ip = (self.headers.get('X-Real-IP') or self.client_address[0])[:60]
        db = None
        try:
            d = CONFIG['db']
            db = psycopg2.connect(host='127.0.0.1', dbname='superradius', user='srpanel', password=d['panel_password'], cursor_factory=psycopg2.extras.RealDictCursor, connect_timeout=5)
            with db, db.cursor() as c:
                if table is POST and name == 'login':
                    return self.after(db, 200, {}, self.set_cookie(sign_in(c, args, ip), 7 * 86400))
                me = who(c, self.cookie(), ip)
                if not me:
                    raise Bad('Sign in first.', 401)
                if table is POST and name == 'logout':
                    c.execute('DELETE FROM panel_sessions WHERE token_hash = %s', (me['token'],))
                    return self.after(db, 200, {}, self.set_cookie('', 0))
                if name not in table:
                    raise Bad('Not found.', 404)
                fn, allowed = table[name]
                if me['role'] not in allowed:
                    raise Bad('Your account cannot do this. Ask the main admin.', 403)
                out = fn(c, me, args)
                # Save first. The router is asked only after that, so it always sees the new state when the customer dials in again.
                names = out.pop('drop', None) if isinstance(out, dict) else None
                if names:
                    db.commit()
                    must = out.pop('must', False)
                    out['dropped'], problem = drop(c, names)
                    if problem and must:
                        raise Bad(problem, 502)
                    out['warning'] = problem
                self.after(db, 200, out)
        except billing.Refused as e:
            self.reply(400, {'error': str(e)})
        except Bad as e:
            self.reply(e.status, {'error': str(e)})
        except psycopg2.errors.UniqueViolation:
            self.reply(409, {'error': 'That name is already in use. Choose another one.'})
        except (psycopg2.errors.ForeignKeyViolation, psycopg2.errors.CheckViolation, psycopg2.DataError, ValueError):
            self.reply(400, {'error': 'One of the values is not valid. Nothing was saved.'})
        except (BrokenPipeError, ConnectionResetError):
            pass
        except psycopg2.OperationalError:
            self.reply(503, {'error': 'The server is busy or restarting. Try again in a minute.'})
        except Exception:
            traceback.print_exc(); self.reply(500, {'error': 'That did not work and nothing was saved. Please try again.'})
        finally:
            if db:
                db.close()

    def after(self, db, *reply):
        db.commit(); self.reply(*reply[:2], 'application/json', *reply[2:])


if __name__ == '__main__':
    if not CONFIG.read(os.environ.get('SR_PANEL_CONFIG', '/etc/superradius-panel.ini')):
        sys.exit('The panel settings are missing. Run install.sh again.')
    ThreadingHTTPServer.daemon_threads = True
    ThreadingHTTPServer(('127.0.0.1', 8091), Handler).serve_forever()
