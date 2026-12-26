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
    if isinstance(v, dt.time):
        return v.strftime('%H:%M')
    if isinstance(v, Decimal):
        return float(v)
    raise TypeError(type(v))


def rows(db, sql, args=()):
    db.execute(sql, args)
    return [dict(r) for r in db.fetchall()]


# Everything an account can be allowed to do. An admin may do all of it. The panel shows these as ticks, in this order.
PERMS = {
    'Users': [('users.view', 'See users'), ('users.add', 'Add users'), ('users.edit', 'Change name, phone, address, notes and allowed device'), ('users.password', 'Change a user’s password'), ('users.renew', 'Renew a profile'),
              ('users.plan', 'Change a user’s profile without a charge'), ('users.date', 'Change the end date'), ('users.extend', 'Give free extra time'), ('users.network', 'Set a fixed address and number of devices'),
              ('users.move', 'Move a user to another manager'), ('users.onoff', 'Turn users on and off'), ('users.disconnect', 'Disconnect users'), ('users.server', 'Move users between Daddy SAS and our server')],
    'Profiles': [('profiles.view', 'See profiles and prices'), ('profiles.edit', 'Add and change profiles')],
    'Money': [('bills.view', 'See bills'), ('bills.add', 'Make bills'), ('bills.pay', 'Take payment for bills'), ('bills.cancel', 'Cancel bills'), ('renewals.view', 'See renewals'), ('renewals.refund', 'Give money back for a renewal'), ('sales.view', 'See sales, and the money each person took')],
    'Staff': [('managers.view', 'See managers, their balance and money history'), ('managers.edit', 'Add and change staff logins below them'), ('managers.money', 'Add and take managers’ money')],
    'System': [('reports.view', 'See connections, internet use and login tries'), ('log.view', 'See what people did'), ('routers.view', 'See routers'), ('settings.edit', 'Change settings')]}
EVERY = [k for group in PERMS.values() for k, _ in group]
OFFICE = {'users.server', 'profiles.edit', 'managers.money', 'settings.edit'}   # these touch everyone, so they never work for a manager or a manager's staff
NEEDS = {'renewals.refund': 'renewals.view', 'bills.add': 'users.view', 'users.renew': 'profiles.view', 'users.add': 'profiles.view', 'users.plan': 'profiles.view'}


def complete(perms):
    """Adds what a tick cannot work without: changing users needs seeing users."""
    out = set(perms)
    for p in perms:
        out |= {q for q in (p.split('.')[0] + '.view', NEEDS.get(p)) if q in EVERY}
    return [p for p in EVERY if p in out]


def perms_of(u):
    """What a person may do. u has role, parent_id, perms (their own ticks, or empty) and role_perms."""
    if u['role'] == 'admin':
        return set(EVERY)
    p = set(complete(u['perms'] if u['perms'] is not None else u['role_perms'] or []))
    return p - OFFICE if u['role'] == 'manager' or u['parent_id'] else p


ACCOUNT = 'SELECT u.id, u.username, u.role, u.role_id, u.parent_id, u.perms, u.must_change, u.balance, u.debt, u.enabled, r.perms AS role_perms, r.name AS role_name FROM panel_users u LEFT JOIN roles r ON r.id = u.role_id'
ANYONE = ''   # everyone who signed in


def route(table, path, need):
    """need is the tick this takes, or ANYONE. Every reading and change also stays inside the person's own users."""
    def add(fn):
        table[path] = (fn, need); return fn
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


def boss(me):
    """The manager whose balance and users this person works with, or None for the main office."""
    return me['id'] if me['role'] == 'manager' else me['parent_id'] if me['role'] == 'staff' else None


def team(db, me):
    """The accounts whose customers this person may see. None means everyone's."""
    b = boss(me)
    if not b:
        return None
    return [r['id'] for r in rows(db, 'WITH RECURSIVE t AS (SELECT id FROM panel_users WHERE id = %s UNION SELECT p.id FROM panel_users p JOIN t ON p.parent_id = t.id) SELECT id FROM t', (b,))]


OWN = '(%(team)s::int[] IS NULL OR c.manager_id = ANY(%(team)s::int[]))'
OWN_NAME = f'(%(team)s::int[] IS NULL OR username IN (SELECT c.username FROM customers c WHERE {OWN}))'


# ---- reading ----

LIVE = 'SELECT DISTINCT ON (o.username) o.username, host(o.ip) AS ip, o.mac, o.started_at AS start, o.updated_at, o.down_bytes AS dl, o.up_bytes AS ul, host(o.nas) AS nas FROM online o JOIN customers c ON c.username = o.username WHERE ' + OWN + ' ORDER BY o.username, o.started_at DESC'


@route(GET, 'data', ANYONE)
def data(db, me, q):
    t, can = {'team': team(db, me)}, me['can']
    m = rows(db, 'SELECT id, username, full_name, role, balance, debt, email FROM panel_users WHERE id = %s', (boss(me) or me['id'],))[0]
    out = {'now': dt.datetime.now(dt.timezone.utc), 'me': {**rows(db, 'SELECT id, username, full_name, role, balance, debt, email, must_change FROM panel_users WHERE id = %s', (me['id'],))[0], 'can': sorted(can), 'role_name': me['role_name'] or 'Admin', 'boss': m['id'] if boss(me) else None}}
    if me['must_change']:
        return {**out, 'users': [], 'online': [], 'profiles': [], 'team': [], 'nas': [], 'settings': {}, 'hours': [], 'roles': []}
    see = 'users.view' in can
    out['users'] = rows(db, f'''SELECT c.id, c.username, c.full_name, c.phone, c.address, c.notes, c.profile_id, c.manager_id, c.enabled, c.expires_at AS expiration, host(c.static_ip) AS static_ip,
        c.mac_lock, c.max_sessions, c.created_at, c.moved_at IS NOT NULL AS moved, c.used_down, c.used_up, c.used_secs, c.extra_bytes, c.trial, c.points, coalesce(u.down_bytes, 0) AS today_dl, coalesce(u.up_bytes, 0) AS today_ul, coalesce(u.seconds, 0) AS today_secs, n.mode, n.allowed, n.rate
        FROM customers c LEFT JOIN usage_daily u ON u.username = c.username AND u.day = current_date CROSS JOIN LATERAL plan_now(c.username) n WHERE {OWN} ORDER BY c.id''', t) if see else []
    out['online'] = rows(db, LIVE, t) if see else []
    out['profiles'] = rows(db, 'SELECT p.*, (SELECT count(*) FROM profile_rules r WHERE r.profile_id = p.id) AS rules FROM profiles p ORDER BY p.id') if 'profiles.view' in can else rows(db, 'SELECT id, name, enabled, kind FROM profiles ORDER BY id')
    out['team'] = rows(db, 'SELECT u.id, u.username, u.role, u.role_id, r.name AS role_name, u.perms, u.enabled, u.parent_id, u.full_name, u.phone, u.email, u.notes, u.discount_rate, u.debt_limit, u.max_users, u.balance, u.debt, u.must_change, u.last_login, u.created_at FROM panel_users u LEFT JOIN roles r ON r.id = u.role_id WHERE %(team)s::int[] IS NULL OR u.id = ANY(%(team)s::int[]) ORDER BY u.id', t)
    if 'managers.view' not in can:   # only names, to show whose customer someone is
        out['team'] = [{k: m[k] for k in ('id', 'username', 'role', 'parent_id')} for m in out['team']]
    out['nas'] = rows(db, 'SELECT n.id, n.nasname, n.shortname, n.coa_port, (SELECT max(updated_at) FROM sessions WHERE nas = n.nasname::inet) AS last_report FROM nas n ORDER BY n.id')
    out['settings'] = {r['key']: r['value'] for r in rows(db, 'SELECT key, value FROM settings')} if 'settings.edit' in can else {}
    out['moving'] = bool(rows(db, "SELECT 1 FROM settings WHERE key = 'moving' AND value = '1'"))
    out['roles'] = rows(db, 'SELECT id, name, kind, perms FROM roles ORDER BY id') if 'managers.edit' in can else []
    out['groups'] = [[g, items] for g, items in PERMS.items()] if 'managers.edit' in can else []
    out['hours'] = rows(db, f'''SELECT t AS at, (SELECT count(DISTINCT username) FROM sessions s WHERE s.started_at <= t AND coalesce(s.stopped_at, now()) >= t AND {OWN_NAME}) AS n
        FROM generate_series(now() - interval '23 hours', now(), interval '1 hour') t''', t) if see else []
    return out


@route(GET, 'health', ANYONE)
def health(db, me, q):
    attrs = {'Message-Authenticator': '0x00'}
    return {'radius': 'Access-Accept' in radclient('127.0.0.1:1812', 'status', CONFIG['local']['secret'], attrs)}


@route(GET, 'user', 'users.view')
def user(db, me, q):
    r = rows(db, f'SELECT c.username FROM customers c WHERE c.id = %(id)s AND {OWN}', {'id': int(q.get('id', 0)), 'team': team(db, me)})
    if not r:
        raise Bad('This user does not exist.', 404)
    u = (r[0]['username'],)
    return {'usage': rows(db, "SELECT day, down_bytes AS dl, up_bytes AS ul FROM usage_daily WHERE username = %s AND day > current_date - 31 ORDER BY day", u),
            'sessions': rows(db, SESSIONS + ' WHERE username = %s ORDER BY id DESC LIMIT 200', u),
            'logins': rows(db, 'SELECT id, at, mac, accepted, reason FROM auth_log WHERE username = %s ORDER BY id DESC LIMIT 100', u)}


SESSIONS = 'SELECT id, username, host(ip) AS ip, mac, host(nas) AS nas, started_at AS start, stopped_at AS stop, seconds, down_bytes AS dl, up_bytes AS ul, cause FROM sessions'


@route(GET, 'sessions', 'reports.view')
def sessions(db, me, q):
    return rows(db, f'{SESSIONS} WHERE {OWN_NAME} ORDER BY id DESC LIMIT 5000', {'team': team(db, me)})


@route(GET, 'logins', 'reports.view')
def logins(db, me, q):
    return rows(db, f'SELECT id, at, username, mac, nas, accepted, reason FROM auth_log WHERE {OWN_NAME} ORDER BY id DESC LIMIT 5000', {'team': team(db, me)})


@route(GET, 'usage', 'reports.view')
def usage(db, me, q):
    a = {'days': max(1, min(int(q.get('days', 30)), 366)), 'team': team(db, me)}
    part = f'FROM usage_daily WHERE day > current_date - %(days)s AND {OWN_NAME}'
    return {'days': rows(db, f'SELECT day, sum(down_bytes)::bigint AS dl, sum(up_bytes)::bigint AS ul {part} GROUP BY day ORDER BY day', a),
            'users': rows(db, f'SELECT row_number() OVER () AS id, * FROM (SELECT username, sum(down_bytes)::bigint AS dl, sum(up_bytes)::bigint AS ul {part} GROUP BY username ORDER BY sum(down_bytes + up_bytes) DESC) x', a)}


@route(GET, 'log', 'log.view')
def log(db, me, q):
    return rows(db, 'SELECT id, at, who, event, detail, ip FROM panel_log WHERE %(team)s::int[] IS NULL OR who IN (SELECT username FROM panel_users WHERE id = ANY(%(team)s::int[])) ORDER BY id DESC LIMIT 5000', {'team': team(db, me)})


@route(GET, 'taken', 'sales.view')
def taken(db, me, q):
    """The money each person took from customers, by day and by how it was paid. Points are not money."""
    return rows(db, f'''SELECT row_number() OVER () AS id, * FROM (SELECT i.paid_at::date AS day, coalesce(i.paid_by, '–') AS who, i.method, count(*) AS n, sum(i.total) AS total FROM invoices i JOIN customers c ON c.id = i.customer_id
        WHERE i.cancelled_at IS NULL AND i.paid_at >= current_date - %(days)s + 1 AND i.method <> 'Points' AND {OWN} GROUP BY 1, 2, 3 ORDER BY 1 DESC, 2, 3) x''', {'team': team(db, me), 'days': max(1, min(int(q.get('days', 30)), 366))})


@route(GET, 'profile', 'profiles.view')
def profile(db, me, q):
    n = (int(q.get('id', 0)),)
    return {'rules': rows(db, "SELECT id, name, to_char(from_time, 'HH24:MI') AS from_time, to_char(to_time, 'HH24:MI') AS to_time, days, used_bytes, target, down_kbps, up_kbps, burst, pool FROM profile_rules WHERE profile_id = %s ORDER BY used_bytes, id", n),
            'attributes': rows(db, 'SELECT id, attribute, value, enabled FROM profile_attributes WHERE profile_id = %s ORDER BY id', n) if 'profiles.edit' in me['can'] else []}


@route(GET, 'invoices', 'bills.view')
def invoices(db, me, q):
    return rows(db, f'''SELECT i.id, i.number, i.customer_id, c.username, c.full_name, i.created_at, i.created_by, i.items, i.subtotal, i.discount, i.vat, i.total, i.due, i.paid_at, i.method, i.cancelled_at, i.note
        FROM invoices i JOIN customers c ON c.id = i.customer_id WHERE {OWN} AND (%(user)s::int IS NULL OR i.customer_id = %(user)s) ORDER BY i.id DESC LIMIT 10000''', {'team': team(db, me), 'user': int(q['user']) if 'user' in q else None})


@route(GET, 'renewals', 'renewals.view')
def renewals(db, me, q):
    return rows(db, f'''SELECT a.id, a.at, a.customer_id, c.username, p.name AS profile, m.username AS manager, a.user_price, a.cost, a.loan, a.points, a.old_expires_at, a.new_expires_at, a.created_by, a.refunded_at
        FROM activations a JOIN customers c ON c.id = a.customer_id JOIN profiles p ON p.id = a.profile_id LEFT JOIN panel_users m ON m.id = a.manager_id WHERE {OWN} AND (NOT %(today)s OR a.at >= current_date) ORDER BY a.id DESC LIMIT 10000''', {'team': team(db, me), 'today': q.get('today') == '1'})


@route(GET, 'journal', 'managers.view')
def journal(db, me, q):
    return rows(db, '''SELECT j.id, j.at, j.manager_id, m.username AS manager, j.operation, j.amount, j.balance, j.debt, j.detail, j.who FROM journal j JOIN panel_users m ON m.id = j.manager_id
        WHERE (%(team)s::int[] IS NULL OR j.manager_id = ANY(%(team)s::int[])) ORDER BY j.id DESC LIMIT 10000''', {'team': team(db, me)})


@route(GET, 'sales', 'sales.view')
def sales(db, me, q):
    """Money per day. Billed counts invoices made that day, received counts payments that came in that day. Cancelled ones count in neither."""
    return rows(db, f'''SELECT d::date AS day, (SELECT coalesce(sum(i.total), 0) FROM invoices i JOIN customers c ON c.id = i.customer_id WHERE i.cancelled_at IS NULL AND i.created_at >= d AND i.created_at < d + interval '1 day' AND {OWN}) AS billed,
        (SELECT coalesce(sum(i.total), 0) FROM invoices i JOIN customers c ON c.id = i.customer_id WHERE i.cancelled_at IS NULL AND i.paid_at >= d AND i.paid_at < d + interval '1 day' AND {OWN}) AS received
        FROM generate_series(current_date::timestamptz - make_interval(days => %(days)s - 1), current_date::timestamptz, interval '1 day') d ORDER BY d''', {'team': team(db, me), 'days': max(1, min(int(q.get('days', 30)), 366))})


# ---- changing ----

def note(db, me, event, detail):
    db.execute('INSERT INTO panel_log (who, event, detail, ip) VALUES (%s, %s, %s, %s)', (me['username'], event, detail[:1000], me['ip']))


def drop(db, names, elsewhere=False):
    """Asks the router to disconnect these users. Returns how many it did, and a message if it could not do them all.
    elsewhere also reaches connections that the other server let in, which this server knows only by name."""
    found = rows(db, 'SELECT o.username, coalesce(o.login, o.username) AS login, o.session_id, n.nasname, n.secret, n.coa_port FROM online o JOIN nas n ON n.nasname = host(o.nas) WHERE o.username = ANY(%s)', (names,))
    if elsewhere:
        here = {f['username'] for f in found}
        found = [{'username': n, 'login': n, 'session_id': None, **r} for r in rows(db, "SELECT nasname, secret, coa_port FROM nas WHERE shortname <> 'through-pc'") for n in names if n not in here]
    done, problem, silent = 0, None, set()
    for r in found:
        if r['nasname'] in silent:
            continue
        out = radclient(f"{r['nasname']}:{r['coa_port']}", 'disconnect', r['secret'], {'User-Name': r['login'], **({'Acct-Session-Id': r['session_id']} if r['session_id'] else {})})
        if 'Disconnect-ACK' in out:
            done += 1
        elif 'Disconnect-NAK' in out and elsewhere:
            pass   # not online at this router now
        elif 'Disconnect-NAK' in out:
            problem = f"The router refused to disconnect {r['username']}."
        else:
            silent.add(r['nasname']); problem = 'The router did not answer the disconnect request.'
    return done, problem


def names_of(db, me, chosen):
    found = rows(db, f'SELECT c.id, c.username, c.enabled, c.expires_at, c.profile_id, c.manager_id, c.used_down, c.used_up, c.used_secs, c.extra_bytes, c.trial, c.points, host(c.static_ip) AS static_ip, c.max_sessions, c.password, (SELECT mode FROM plan_now(c.username)) AS mode FROM customers c WHERE c.id = ANY(%(ids)s) AND {OWN} ORDER BY c.id FOR UPDATE', {'ids': chosen, 'team': team(db, me)})
    if len(found) != len(set(chosen)):
        raise Bad('Some of these users were deleted. Reload the page and choose again.')
    return found


def need(me, perm):
    if perm not in me['can']:
        what = next((t for g in PERMS.values() for k, t in g if k == perm), 'do this')
        raise Bad(f'Your account may not do this: {what}. Ask the main admin.', 403)


def summary(found):
    n = [f['username'] for f in found]
    return ', '.join(n[:20]) + (f' and {len(n) - 20} more' if len(n) > 20 else '')


@route(POST, 'user', ANYONE)
def save_user(db, me, b):
    if not me['can'] & ({'users.edit', 'users.plan', 'users.network', 'users.onoff', 'users.password', 'users.date', 'users.move'} if b.get('id') else {'users.add'}):
        raise Bad('Your account may not change users. Ask the main admin.', 403)
    v = dict(full_name=text(b, 'full_name'), phone=text(b, 'phone', 40), address=text(b, 'address', 300), notes=text(b, 'notes', 2000),
             profile_id=number(b, 'profile_id', 'Profile', 1, 2**31 - 1), max_sessions=number(b, 'max_sessions', 'Devices at the same time', 1, 50), enabled=b.get('enabled') is True)
    can, mine = me['can'], boss(me)
    try:
        v['static_ip'] = str(ipaddress.IPv4Address(text(b, 'static_ip', 40))) if text(b, 'static_ip', 40) else None
    except ValueError:
        raise Bad('The fixed address is not right. Write it like 100.64.0.5.')
    try:
        v['mac_lock'] = mac(text(b, 'mac_lock', 40)) if text(b, 'mac_lock', 40) else None
    except ValueError:
        raise Bad('The device number is not right. Write it like AA:BB:CC:00:11:22.')
    if 'users.move' in can and 'manager_id' in b:
        v['manager_id'] = number(b, 'manager_id', 'Owner', 0, 2**31 - 1) or None
        if v['manager_id'] and not rows(db, "SELECT 1 FROM panel_users WHERE id = %(id)s AND role = 'manager' AND (%(team)s::int[] IS NULL OR id = ANY(%(team)s::int[]))", {'id': v['manager_id'], 'team': team(db, me)}):
            raise Bad('Choose a manager for this user.')
        if mine and not v['manager_id']:
            raise Bad('Choose a manager for this user.')
    if 'users.date' in can and 'expires' in b:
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
        # Each part of the form belongs to its own tick. A part this person may not change stays as it is.
        for tick, keys in {'users.plan': ('profile_id',), 'users.network': ('max_sessions', 'static_ip'), 'users.onoff': ('enabled',), 'users.edit': ('full_name', 'phone', 'address', 'notes', 'mac_lock')}.items():
            if tick not in can:
                for k in keys:
                    v.pop(k, None)
        if password:
            need(me, 'users.password')
        if not v:
            raise Bad('Your account may not change users. Ask the main admin.', 403)
        if v.get('profile_id', old['profile_id']) != old['profile_id']:
            allowed_profile(db, v['profile_id'], v.get('manager_id', old['manager_id']))
            v.update(used_down=0, used_up=0, used_secs=0, extra_bytes=0, trial=False)   # another profile has other limits, so its counting starts again
        db.execute('UPDATE customers SET ' + ', '.join(f'{k} = %s' for k in v) + ' WHERE id = %s', [*v.values(), old['id']])
        changed = [w for k, w in {'profile_id': 'profile', 'expires_at': 'end date', 'manager_id': 'manager', 'static_ip': 'fixed address', 'max_sessions': 'number of devices', 'enabled': 'on or off', 'password': 'password'}.items() if k in v and v[k] != old[k]]
        note(db, me, 'User edited', old['username'] + (': ' + ', '.join(changed) if changed else ''))
        return {'id': old['id'], 'drop': [old['username']] if old['enabled'] and not v.get('enabled', True) else []}
    need(me, 'users.add')
    v['username'] = text(b, 'username', 100, 'Username').lower()
    if not password:
        raise Bad('Password is empty.')
    if mine and not v.get('manager_id'):
        v['manager_id'] = mine
    if 'users.network' not in can:
        v.update(static_ip=None, max_sessions=1)
    if v.get('manager_id'):
        limit = rows(db, 'SELECT username, max_users, (SELECT count(*) FROM customers WHERE manager_id = p.id) AS n FROM panel_users p WHERE id = %s FOR UPDATE', (v['manager_id'],))[0]
        if limit['max_users'] and limit['n'] >= limit['max_users']:
            raise Bad(f"{limit['username']} may have {limit['max_users']} users, and has {limit['n']}. An admin can raise this number.")
    p = allowed_profile(db, v['profile_id'], v.get('manager_id'))
    if not v.get('expires_at') and p['free_hours']:   # the free start that the profile gives a new customer
        v.update(expires_at=dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=p['free_hours']), trial=True)
    elif 'expires_at' not in v:   # someone who may not set the date: the customer connects after the first renewal
        v['expires_at'] = dt.datetime.now(dt.timezone.utc)
    db.execute(f"INSERT INTO customers ({', '.join(v)}) VALUES ({', '.join(['%s'] * len(v))}) RETURNING id", list(v.values()))
    new = db.fetchone()['id']; note(db, me, 'User added', v['username'])
    return {'id': new}


def allowed_profile(db, profile_id, manager_id):
    p = rows(db, 'SELECT * FROM profiles WHERE id = %s', (profile_id,))
    if not p:
        raise Bad('This profile was deleted. Reload the page.')
    m = rows(db, 'SELECT id, username FROM panel_users WHERE id = %s', (manager_id,)) if manager_id else []
    billing.check_sale(p[0], m and m[0]['id'], m and m[0]['username'])
    return p[0]


@route(POST, 'extend', 'users.extend')
def extend(db, me, b):
    n, unit = number(b, 'amount', 'Length', 1, 366), b.get('unit')
    if unit not in ('days', 'months'):
        raise Bad('Choose days or months.')
    found = names_of(db, me, ids(b))
    never = [f['username'] for f in found if f['expires_at'] is None]
    if never:
        raise Bad(f'{never[0]} has no end date, so extra time is not needed. Take them out and try again. No one was changed.')
    ended = [f['username'] for f in found if f['mode'] == 'ended']
    # Unused time is kept: before expiry it adds to the old date, after expiry it starts now.
    db.execute(f"UPDATE customers SET expires_at = greatest(expires_at, now()) + make_interval({unit} => %s) WHERE id = ANY(%s)", (n, [f['id'] for f in found]))
    note(db, me, 'Extended without charge', f"{n} {unit}: {summary(found)}")
    return {'count': len(found), 'drop': ended}   # someone on the expired pool must reconnect to get their speed back


@route(POST, 'quote', 'users.renew')
def quote(db, me, b):
    lines = billing.quote(db, names_of(db, me, ids(b)), b.get('profile_id') and number(b, 'profile_id', 'Profile', 1, 2**31 - 1), sell_price(b), b.get('method') == 'Points')
    charged, see = {}, 'managers.view' in me['can'] or boss(me)
    for q in lines:
        if q['manager']:
            m = charged.setdefault(q['manager']['id'], {'manager': q['manager']['username'], 'balance': q['manager']['balance'] if see else None, 'cost': Decimal(0), 'loan': Decimal(0)}); m['cost'] += q['cost']; m['loan'] += q['loan']
    p = lines[0]['profile']
    return {'count': len(lines), 'total': sum(q['user'] for q in lines), 'until': lines[0]['until'] if len(lines) == 1 else None, 'charged': list(charged.values()), 'points': lines[0]['customer']['points'],
            'profile': {k: p[k] for k in ('price', 'max_price', 'points', 'points_price', 'kind', 'pay_days', 'limit_time')} if len(lines) == 1 else None}


def sell_price(b):
    """What the customer pays, when someone sells one renewal for more than the normal price."""
    if b.get('sell') in (None, ''):
        return None
    if len(ids(b)) != 1:
        raise Bad('Another price works for one user at a time.')
    return str(number(b, 'sell', 'Price', 0, 99_999_999, whole=False))


@route(POST, 'renew', 'users.renew')
def renew(db, me, b):
    found, key = names_of(db, me, ids(b)), b.get('key')
    if not isinstance(key, str) or not re.fullmatch(r'[\w-]{16,64}', key):
        raise Bad('Reload the page and try again.')
    lines = billing.activate(db, found, b.get('profile_id') and number(b, 'profile_id', 'Profile', 1, 2**31 - 1), b.get('paid') is True, b.get('method'), key, me['username'], sell_price(b))
    if lines:
        note(db, me, 'Renewed', summary(found))
    return {'count': len(found), 'drop': [f['username'] for f in found if lines and f['mode'] != 'normal']}   # they dial in again and get the full speed


@route(POST, 'refund', 'renewals.refund')
def refund(db, me, b):
    n = number(b, 'id', 'Renewal', 1, 2**31 - 1)
    if not rows(db, f'SELECT 1 FROM activations a JOIN customers c ON c.id = a.customer_id WHERE a.id = %(id)s AND {OWN}', {'id': n, 'team': team(db, me)}):
        raise Bad('This renewal does not exist.', 404)
    name = billing.refund(db, n, me['username'])
    note(db, me, 'Refunded', name); return {}


@route(POST, 'invoice', 'bills.add')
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


@route(POST, 'pay', 'bills.pay')
def pay(db, me, b):
    if b.get('method') not in billing.METHODS:
        raise Bad('Choose how the customer paid.')
    done = rows(db, f'UPDATE invoices i SET paid_at = now(), paid_by = %(who)s, method = %(method)s FROM customers c WHERE c.id = i.customer_id AND i.id = ANY(%(ids)s) AND i.paid_at IS NULL AND i.cancelled_at IS NULL AND {OWN} RETURNING i.number', {'who': me['username'], 'method': b['method'], 'ids': ids(b), 'team': team(db, me)})
    if not done:
        raise Bad('These bills are already paid or cancelled. Choose an unpaid bill.')
    note(db, me, 'Payment received', ', '.join(d['number'] for d in done)); return {'count': len(done)}


@route(POST, 'cancel-invoice', 'bills.cancel')
def cancel_invoice(db, me, b):
    n = number(b, 'id', 'Invoice', 1, 2**31 - 1)
    if not rows(db, f'SELECT 1 FROM invoices i JOIN customers c ON c.id = i.customer_id WHERE i.id = %(id)s AND {OWN}', {'id': n, 'team': team(db, me)}):
        raise Bad('This bill does not exist.', 404)
    if rows(db, 'SELECT 1 FROM activations WHERE invoice_id = %s AND refunded_at IS NULL', (n,)):
        raise Bad('This bill came from a renewal. Open Renewals and give the money back there.')
    done = rows(db, 'UPDATE invoices SET cancelled_at = now() WHERE id = %s AND cancelled_at IS NULL RETURNING number', (n,))
    if not done:
        raise Bad('This bill is already cancelled.')
    note(db, me, 'Invoice cancelled', done[0]['number']); return {}


def ticks(b, key='perms'):
    v = b.get(key)
    if not isinstance(v, list) or not all(x in EVERY for x in v):
        raise Bad('Choose what they may do.')
    return complete(v)


@route(POST, 'role', 'managers.edit')
def save_role(db, me, b):
    if me['role'] != 'admin':
        raise Bad('Only an admin can change roles.', 403)
    n = b.get('id') and number(b, 'id', 'Role', 1, 2**31 - 1)
    if b.get('delete') is True:
        if rows(db, 'SELECT 1 FROM panel_users WHERE role_id = %s', (n,)):
            raise Bad('Some people still have this role. Give them another role first.')
        gone = rows(db, 'DELETE FROM roles WHERE id = %s AND key IS NULL RETURNING name', (n,))
        if not gone:
            raise Bad('This ready-made role cannot be deleted. You can change its ticks.')
        note(db, me, 'Role deleted', gone[0]['name']); return {}
    name, perms = text(b, 'name', 60, 'Name'), ticks(b)
    if name.lower() == 'admin' or rows(db, 'SELECT 1 FROM roles WHERE lower(name) = lower(%s) AND id IS DISTINCT FROM %s', (name, n)):
        raise Bad('That name is already in use. Choose another one.', 409)
    if n:   # the kind stays, because a manager's balance and users depend on it
        db.execute('UPDATE roles SET name = %s, perms = %s WHERE id = %s', (name, perms, n))
        if not db.rowcount:
            raise Bad('This role was deleted. Reload the page.', 404)
    else:
        if b.get('kind') not in ('manager', 'staff'):
            raise Bad('Choose if this role has its own users and balance.')
        db.execute('INSERT INTO roles (name, kind, perms) VALUES (%s, %s, %s) RETURNING id', (name, b['kind'], perms)); n = db.fetchone()['id']
    note(db, me, 'Role saved', name); return {'id': n}


@route(POST, 'account', 'managers.edit')
def save_account(db, me, b):
    admin, mine, n = me['role'] == 'admin', team(db, me), b.get('id') and number(b, 'id', 'Account', 1, 2**31 - 1)
    old = rows(db, ACCOUNT + ' WHERE u.id = %s FOR UPDATE OF u', (n,)) if n else []
    if n and (not old or mine is not None and n not in mine):
        raise Bad('This account does not exist.', 404)
    old = old and old[0]
    if not admin and old and (n == me['id'] or n == boss(me) or old['role'] == 'admin' or not perms_of(old) <= me['can']):
        raise Bad('This person can do more than you, so you cannot change their account. Ask the main admin.', 403)
    v = {'full_name': text(b, 'full_name'), 'phone': text(b, 'phone', 40), 'notes': text(b, 'notes', 1000), 'enabled': b.get('enabled') is True, 'must_change': b.get('must_change') is True}
    v['email'] = (text(b, 'email', 200) or '').lower() or None
    if v['email'] and not re.fullmatch(r'[^@\s]+@[^@\s]+\.[^@\s]+', v['email']):
        raise Bad('The email is not right. Write it like name@example.com.')
    if b.get('role') == 'admin':
        v.update(role='admin', role_id=None, perms=None)
    else:
        r = rows(db, 'SELECT id, kind, perms FROM roles WHERE id = %s', (number(b, 'role_id', 'Role', 1, 2**31 - 1),))
        if not r:
            raise Bad('Choose a role.')
        v.update(role=r[0]['kind'], role_id=r[0]['id'], perms=ticks(b) if b.get('perms') is not None else None)
    if v['role'] == 'admin' and not admin:
        raise Bad('Only an admin can make another admin.', 403)
    v['parent_id'] = None if v['role'] == 'admin' else number(b, 'parent_id', 'Works under', 0, 2**31 - 1) or boss(me)
    if v['parent_id'] and (not rows(db, "SELECT 1 FROM panel_users WHERE id = %s AND role = 'manager'", (v['parent_id'],)) or mine is not None and v['parent_id'] not in mine):
        raise Bad('Choose the manager they work under.')
    if not admin and not perms_of({**v, 'role_perms': r[0]['perms']}) <= me['can']:
        raise Bad('You can only give ticks that you have yourself. Choose fewer ticks or another role.', 403)
    if admin:   # these decide about money, so only an admin sets them
        v.update(discount_rate=str(number(b, 'discount_rate', 'Discount', 0, 100, whole=False)), debt_limit=str(number(b, 'debt_limit', 'Most they can owe', 0, 99_999_999, whole=False)), max_users=number(b, 'max_users', 'Most users', 0, 1_000_000))
    password = b.get('password') or ''
    if password and (not isinstance(password, str) or not 10 <= len(password) <= 200):
        raise Bad('The password must have at least 10 characters.')
    if password:
        v['password_hash'] = hash_password(password)
    if not n:
        if not password:
            raise Bad('Password is empty.')
        v['username'] = text(b, 'username', 60, 'Username').lower()
        if '@' in v['username']:
            raise Bad('Write the email in its own box. The username cannot have @ in it.')
        db.execute(f"INSERT INTO panel_users ({', '.join(v)}) VALUES ({', '.join(['%s'] * len(v))}) RETURNING id", list(v.values())); n = db.fetchone()['id']
        note(db, me, 'Account added', v['username']); return {'id': n}
    if n == me['id'] and (v['role'] != 'admin' or not v['enabled']):
        raise Bad('You cannot take away your own admin access.')
    if old['role'] == 'manager' and v['role'] != 'manager' and (old['balance'] or old['debt'] or rows(db, 'SELECT 1 FROM customers WHERE manager_id = %s UNION SELECT 1 FROM panel_users WHERE parent_id = %s', (n, n))):
        raise Bad('This manager still has users, staff or money. Move or clear those first.')
    if v['parent_id'] and rows(db, 'WITH RECURSIVE t AS (SELECT id FROM panel_users WHERE id = %s UNION SELECT p.id FROM panel_users p JOIN t ON p.parent_id = t.id) SELECT 1 FROM t WHERE id = %s', (n, v['parent_id'])):
        raise Bad('A manager cannot be placed under themselves.')
    db.execute('UPDATE panel_users SET ' + ', '.join(f'{k} = %s' for k in v) + ' WHERE id = %s', [*v.values(), n])
    if password or not v['enabled']:
        db.execute('DELETE FROM panel_sessions WHERE user_id = %s AND token_hash <> %s', (n, me['token']))
    note(db, me, 'Account edited', old['username'] + (', new password' if password else '')); return {'id': n}


@route(POST, 'money', 'managers.money')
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


@route(POST, 'enable', 'users.onoff')
def enable(db, me, b):
    on, found = b.get('on') is True, names_of(db, me, ids(b))
    db.execute('UPDATE customers SET enabled = %s WHERE id = ANY(%s)', (on, [f['id'] for f in found]))
    note(db, me, 'Enabled' if on else 'Disabled', summary(found))
    return {'count': len(found), 'drop': [] if on else [f['username'] for f in found]}


@route(POST, 'moved', 'users.server')
def moved(db, me, b):
    """Says which server lets these users in, then disconnects them once so that they dial in there."""
    on, found = b.get('on') is True, names_of(db, me, ids(b))
    if len(found) > 50:
        raise Bad('Move at most 50 users at a time.')
    if on:
        # The router does not ask the other server after a refusal, so nobody moves who would be refused here.
        bad = [f['username'] for f in found if not f['enabled'] or not f['password'] or not rows(db, "SELECT 1 FROM plan_now(%s) WHERE allowed AND mode <> 'ended'", (f['username'],))]
        if bad:
            raise Bad(f"These users would have no internet here: {', '.join(bad[:10])}. Check that they are on, have a password and have not ended. Nobody was moved.")
    todo = [f for f in found if rows(db, 'UPDATE customers SET moved_at = CASE WHEN %s THEN now() END WHERE id = %s AND (moved_at IS NULL) = %s RETURNING id', (on, f['id'], on))]
    if todo:
        note(db, me, 'Moved to our server' if on else 'Moved back to Daddy SAS', summary(todo))
    online = {r['username'] for r in rows(db, 'SELECT username FROM online WHERE username = ANY(%s)', ([f['username'] for f in found],))} if on else set()
    # Someone who moved earlier can be with the other server again, after our server was off. Pressing it once more brings them back.
    names = [f['username'] for f in (found if on else todo) if f['username'] not in online]
    return {'count': len({*names, *(f['username'] for f in todo)}), 'drop': names, 'elsewhere': on}


@route(POST, 'disconnect', 'users.disconnect')
def disconnect(db, me, b):
    found = names_of(db, me, ids(b)); note(db, me, 'Disconnected', summary(found))
    return {'drop': [f['username'] for f in found], 'must': True}


GB, MB, KBPS = 2**30, 2**20, 100_000_000
FREE = ('Filter-Id', 'Framed-Route', 'Framed-IP-Netmask', 'Framed-MTU', 'Idle-Timeout', 'Port-Limit', 'Class', 'Reply-Message', 'Framed-IPv6-Prefix', 'Framed-IPv6-Pool', 'Delegated-IPv6-Prefix', 'Delegated-IPv6-Prefix-Pool',
        'Mikrotik-Group', 'Mikrotik-Address-List', 'Mikrotik-Delegated-IPv6-Pool', 'Mikrotik-Recv-Limit', 'Mikrotik-Xmit-Limit', 'Mikrotik-Mark-Id', 'Cisco-AVPair')   # settings that may be added by hand
COUNTS, ADDRESS = ('Framed-MTU', 'Idle-Timeout', 'Port-Limit', 'Mikrotik-Recv-Limit', 'Mikrotik-Xmit-Limit'), ('Framed-IP-Netmask',)


def clock(b, key, name):
    try:
        return dt.time.fromisoformat(b.get(key) or '').strftime('%H:%M')
    except (ValueError, TypeError):
        raise Bad(f'{name} is not a time. Write it like 18:30.')


def boost(b, down, up):
    """The short speed boost: all six numbers, or none."""
    if b.get('burst_on') is not True:
        return []
    v = [number(b, 'burst_' + k, n, 1, KBPS) for k, n in (('down', 'Boost download'), ('up', 'Boost upload'), ('at_down', 'Boost works below, download'), ('at_up', 'Boost works below, upload'))] + [number(b, 'burst_' + k, n, 1, 3600) for k, n in (('secs_down', 'Boost seconds, download'), ('secs_up', 'Boost seconds, upload'))]
    if v[0] < down or v[1] < up:
        raise Bad('The boost speed must be at least the normal speed.')
    return v


@route(POST, 'profile', 'profiles.edit')
def save_profile(db, me, b):
    n = b.get('id') and number(b, 'id', 'Profile', 1, 2**31 - 1)
    if b.get('delete') is True:
        p = rows(db, 'SELECT name FROM profiles WHERE id = %s', (n,))
        if not p:
            raise Bad('This profile was already deleted.', 404)
        if rows(db, 'SELECT 1 FROM customers WHERE profile_id = %(id)s UNION ALL SELECT 1 FROM activations WHERE profile_id = %(id)s UNION ALL SELECT 1 FROM profiles WHERE next_profile_id = %(id)s LIMIT 1', {'id': n}):
            raise Bad('This profile is in use or was sold before, so it stays for your records. Turn it off instead.')
        db.execute('DELETE FROM profiles WHERE id = %s', (n,)); note(db, me, 'Profile deleted', p[0]['name']); return {}
    if 'enabled' in b and len(b) == 2:   # only the switch
        p = rows(db, 'UPDATE profiles SET enabled = %s WHERE id = %s RETURNING name', (b['enabled'] is True, n))
        if not p:
            raise Bad('This profile was deleted. Reload the page.', 404)
        note(db, me, 'Profile turned on' if b['enabled'] is True else 'Profile turned off', p[0]['name']); return {}
    if b.get('period_unit') not in ('months', 'days', 'hours'):
        raise Bad('Choose months, days or hours.')
    on = lambda k: b.get(k) is True
    size = lambda k, name, unit: round(number(b, k, name, 0, 10_000_000, whole=False) * unit)
    down, up = number(b, 'down_kbps', 'Download', 1, KBPS), number(b, 'up_kbps', 'Upload', 1, KBPS)
    v = dict(name=text(b, 'name', 100, 'Name'), enabled=on('enabled'), kind=b.get('kind'), description=text(b, 'description', 500), down_kbps=down, up_kbps=up, burst=boost(b, down, up), priority=number(b, 'priority', 'Priority', 0, 8),
             price=str(number(b, 'price', 'Price', 0, 99_999_999, whole=False)), vat=str(number(b, 'vat', 'VAT', 0, 100, whole=False)), max_price=str(number(b, 'max_price', 'Highest price', 0, 99_999_999, whole=False)), pay_days=number(b, 'pay_days', 'Days to pay', 0, 90),
             limit_time=on('limit_time'), period_amount=number(b, 'period_amount', 'Lasts for', 1, 8784), period_unit=b['period_unit'], end_time=clock(b, 'end_time', 'The hour it ends') if b.get('end_time') else None, month_day=number(b, 'month_day', 'Day of the month', 0, 28), grace_days=number(b, 'grace_days', 'Extra days', 0, 60),
             limit_down=size('limit_down', 'Download allowed', GB), limit_up=size('limit_up', 'Upload allowed', GB), limit_total=size('limit_total', 'Total data allowed', GB), limit_secs=size('limit_secs', 'Online hours allowed', 3600), carry=on('carry'),
             daily_down=size('daily_down', 'Download in a day', MB), daily_up=size('daily_up', 'Upload in a day', MB), daily_total=size('daily_total', 'Total data in a day', MB), daily_secs=size('daily_secs', 'Online minutes in a day', 60),
             daily_then=b.get('daily_then'), slow_down_kbps=number(b, 'slow_down_kbps', 'Slow download', 0, KBPS), slow_up_kbps=number(b, 'slow_up_kbps', 'Slow upload', 0, KBPS),
             pool=text(b, 'pool', 100), address_list=text(b, 'address_list', 100), qos_in=text(b, 'qos_in', 100), qos_out=text(b, 'qos_out', 100), expired_pool=text(b, 'expired_pool', 100), next_profile_id=number(b, 'next_profile_id', 'Profile after the end', 0, 2**31 - 1) or None,
             allowed_managers=b.get('allowed_managers') or [], allow_loan=on('allow_loan'), allow_refund=on('allow_refund'), points=number(b, 'points', 'Points for a renewal', 0, 1_000_000), points_price=number(b, 'points_price', 'Points needed', 0, 100_000_000),
             free_hours=number(b, 'free_hours', 'Free hours', 0, 8784), free_bytes=size('free_bytes', 'Free data', GB), free_secs=size('free_secs', 'Free online hours', 3600))
    if v['kind'] not in ('Prepaid', 'Postpaid', 'Expired') or v['daily_then'] not in ('stop', 'slow'):
        raise Bad('Choose the type, and what happens at the daily limit.')
    if v['period_amount'] > 366 and v['period_unit'] != 'hours':
        raise Bad('Lasts for must be from 1 to 366.')
    if v['daily_then'] == 'slow' and (v['daily_down'] or v['daily_up'] or v['daily_total'] or v['daily_secs']) and not (v['slow_down_kbps'] and v['slow_up_kbps']):
        raise Bad('Write the slow speed for people who reach the daily limit.')
    if v['end_time'] and v['period_unit'] == 'hours':
        raise Bad('A profile that lasts for hours cannot always end at the same time of day. Choose days or months.')
    if v['month_day'] and (v['period_unit'] != 'months' or not v['limit_time']):
        raise Bad('A fixed day of the month needs a profile that lasts for months.')
    if float(v['max_price']) and float(v['max_price']) < float(v['price']):
        raise Bad('The highest price is lower than the normal price.')
    a = v['allowed_managers']
    if not isinstance(a, list) or not all(type(i) is int for i in a) or len(rows(db, "SELECT id FROM panel_users WHERE id = ANY(%s) AND role = 'manager'", (a,))) != len(set(a)):
        raise Bad('Choose the managers again.')
    if v['next_profile_id'] and (v['next_profile_id'] == n or not rows(db, 'SELECT 1 FROM profiles WHERE id = %s', (v['next_profile_id'],))):
        raise Bad('Choose another profile for after the end.')
    if n:
        db.execute('UPDATE profiles SET ' + ', '.join(f'{k} = %s' for k in v) + ' WHERE id = %s', [*v.values(), n])
        if not db.rowcount:
            raise Bad('This profile was deleted. Reload the page.', 404)
    else:
        db.execute(f"INSERT INTO profiles ({', '.join(v)}) VALUES ({', '.join(['%s'] * len(v))}) RETURNING id", list(v.values())); n = db.fetchone()['id']
        if b.get('copy_of'):   # a copy also gets the speed rules and router settings
            c = number(b, 'copy_of', 'Profile', 1, 2**31 - 1)
            db.execute('INSERT INTO profile_rules (profile_id, name, from_time, to_time, days, used_bytes, target, down_kbps, up_kbps, burst, pool) SELECT %s, name, from_time, to_time, days, used_bytes, target, down_kbps, up_kbps, burst, pool FROM profile_rules WHERE profile_id = %s ORDER BY id', (n, c))
            db.execute('INSERT INTO profile_attributes (profile_id, attribute, value, enabled) SELECT %s, attribute, value, enabled FROM profile_attributes WHERE profile_id = %s ORDER BY id', (n, c))
    note(db, me, 'Profile saved', v['name']); return {'id': n}


def part(db, me, table, b, v, label):
    """Saves or deletes one line that belongs to a profile."""
    p = rows(db, 'SELECT id, name FROM profiles WHERE id = %s', (number(b, 'profile_id', 'Profile', 1, 2**31 - 1),))
    if not p:
        raise Bad('This profile was deleted. Reload the page.', 404)
    n = b.get('id') and number(b, 'id', label, 1, 2**31 - 1)
    if v is None:
        db.execute(f'DELETE FROM {table} WHERE id = %s AND profile_id = %s', (n, p[0]['id']))
    elif n:
        db.execute(f"UPDATE {table} SET {', '.join(f'{k} = %s' for k in v)} WHERE id = %s AND profile_id = %s", [*v.values(), n, p[0]['id']])
    else:
        db.execute(f"INSERT INTO {table} (profile_id, {', '.join(v)}) VALUES (%s, {', '.join(['%s'] * len(v))})", [p[0]['id'], *v.values()])
    if not db.rowcount:
        raise Bad('This was already deleted. Reload the page.', 404)
    note(db, me, label + (' deleted' if v is None else ' saved'), p[0]['name']); return {}


@route(POST, 'rule', 'profiles.edit')
def save_rule(db, me, b):
    if b.get('delete') is True:
        return part(db, me, 'profile_rules', b, None, 'Speed rule')
    days, target = b.get('days'), b.get('target')
    if not isinstance(days, list) or not days or not all(type(d) is int and 0 <= d <= 6 for d in days):
        raise Bad('Choose at least one day.')
    if target not in ('speed', 'stop', 'pool'):
        raise Bad('Choose what the rule does.')
    v = dict(name=text(b, 'name', 100, 'Name'), from_time=clock(b, 'from_time', 'The start'), to_time=clock(b, 'to_time', 'The end'), days=sorted(set(days)), used_bytes=round(number(b, 'used_mb', 'Used today', 0, 100_000_000, whole=False) * MB), target=target, down_kbps=0, up_kbps=0, burst=[], pool=None)
    if target == 'speed':
        v.update(down_kbps=number(b, 'down_kbps', 'Download', 1, KBPS), up_kbps=number(b, 'up_kbps', 'Upload', 1, KBPS)); v['burst'] = boost(b, v['down_kbps'], v['up_kbps'])
    if target == 'pool':
        v['pool'] = text(b, 'pool', 100, 'Address group')
    return part(db, me, 'profile_rules', b, v, 'Speed rule')


@route(POST, 'attribute', 'profiles.edit')
def save_attribute(db, me, b):
    if b.get('delete') is True:
        return part(db, me, 'profile_attributes', b, None, 'Router setting')
    a, value = b.get('attribute'), text(b, 'value', 240, 'Value')
    if a not in FREE:
        raise Bad('Choose a setting from the list.')
    # A value of the wrong kind would make the login system refuse the whole answer, so check it first.
    try:
        if a in COUNTS:
            value = str(int(value)); assert 0 <= int(value) < 2**32
        elif a in ADDRESS:
            value = str(ipaddress.IPv4Address(value))
        elif a in ('Framed-IPv6-Prefix', 'Delegated-IPv6-Prefix'):
            value = str(ipaddress.IPv6Network(value))
        elif a == 'Mikrotik-Mark-Id' or a in FREE:
            assert '\n' not in value and '%' not in value and '`' not in value
    except (ValueError, AssertionError):
        raise Bad(f'This value does not fit {a}. Check it and try again.')
    return part(db, me, 'profile_attributes', b, dict(attribute=a, value=value, enabled=b.get('enabled') is True), 'Router setting')


@route(POST, 'settings', 'settings.edit')
def save_settings(db, me, b):
    rate = text(b, 'expired_rate', 100, 'Speed for expired users')
    if not re.fullmatch(r'\d+[kM]?/\d+[kM]?', rate):
        raise Bad('Write the speed as upload/download, for example 256k/256k.')
    new = {'interim_seconds': str(number(b, 'interim_minutes', 'Usage report', 1, 60) * 60), 'expired_pool': text(b, 'expired_pool', 100) or '', 'expired_rate': rate}
    for k, v in new.items():
        db.execute('UPDATE settings SET value = %s WHERE key = %s', (v, k))
    note(db, me, 'Settings changed', ', '.join(f'{k} {v or "off"}' for k, v in new.items())); return {}


@route(POST, 'password', ANYONE)
def own_password(db, me, b):
    r = rows(db, 'SELECT password_hash FROM panel_users WHERE id = %s', (me['id'],))[0]
    new = b.get('new')
    too_many(db, me['username'], me['ip'])
    if not right_password(str(b.get('old') or ''), r['password_hash']):
        db.execute('INSERT INTO panel_tries (username, ip) VALUES (%s, %s)', (me['username'], me['ip'])); db.connection.commit()
        raise Bad('Your current password is not right.')
    if not isinstance(new, str) or not 10 <= len(new) <= 200:
        raise Bad('The new password must have at least 10 characters.')
    if new == b.get('old'):
        raise Bad('Choose a password that is different from the old one.')
    db.execute('UPDATE panel_users SET password_hash = %s, must_change = false WHERE id = %s', (hash_password(new), me['id']))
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
    found = rows(db, 'SELECT id, username, password_hash, enabled FROM panel_users WHERE username = %s OR email = %s', (name, name))
    ok = right_password(password, found[0]['password_hash'] if found else NO_USER)
    if not (ok and found and found[0]['enabled']):
        db.execute('INSERT INTO panel_tries (username, ip) VALUES (%s, %s)', (name, ip)); db.connection.commit()
        raise Bad('The username, email or password is not right. Check both and try again.', 401)
    db.execute('DELETE FROM panel_tries WHERE username = %s AND ip = %s', (name, ip))
    token = secrets.token_urlsafe(32)
    db.execute('INSERT INTO panel_sessions (token_hash, user_id) VALUES (%s, %s)', (sha(token), found[0]['id']))
    db.execute('UPDATE panel_users SET last_login = now() WHERE id = %s', (found[0]['id'],))
    note(db, {'username': found[0]['username'], 'ip': ip}, 'Signed in', '')
    return token


def who(db, token, ip):
    if not token:
        return None
    r = rows(db, f'''UPDATE panel_sessions s SET seen_at = now() FROM panel_users u WHERE u.id = s.user_id AND u.enabled AND s.token_hash = %s
        AND s.seen_at > now() - interval '{IDLE}' AND s.created_at > now() - interval '{LONGEST}' RETURNING u.id''', (sha(token),))
    if not r:
        return None
    me = rows(db, ACCOUNT + ' WHERE u.id = %s', (r[0]['id'],))[0]
    return {**me, 'can': perms_of(me), 'token': sha(token), 'ip': ip}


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
                fn, tick = table[name]
                if me['must_change'] and name not in ('data', 'password'):
                    raise Bad('Choose your own password first.', 403)
                if tick:
                    need(me, tick)
                out = fn(c, me, args)
                # Save first. The router is asked only after that, so it always sees the new state when the customer dials in again.
                names = out.pop('drop', None) if isinstance(out, dict) else None
                if names:
                    db.commit()
                    must = out.pop('must', False)
                    out['dropped'], problem = drop(c, names, out.pop('elsewhere', False))
                    if problem and must:
                        raise Bad(problem, 502)
                    out['warning'] = problem
                self.after(db, 200, out)
        except billing.Refused as e:
            self.reply(400, {'error': str(e)})
        except Bad as e:
            self.reply(e.status, {'error': str(e)})
        except psycopg2.errors.UniqueViolation:
            self.reply(409, {'error': 'That name or email is already in use. Choose another one.'})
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
