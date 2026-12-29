#!/usr/bin/python3.12
"""Super Radius web panel. Listens only on this machine; nginx adds https in front of it."""
import argparse, base64, configparser, datetime as dt, hashlib, hmac, ipaddress, json, mimetypes, os, re, secrets, shutil, sys, tempfile, threading, traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import psycopg2, psycopg2.extras
from decimal import Decimal
import billing
from superradius import Stop, hash_password, import_csv, radclient

CONFIG = configparser.ConfigParser(interpolation=None)
WEB = os.path.join(os.path.dirname(os.path.realpath(__file__)), 'web')
IDLE, LONGEST, COOKIE = '8 hours', '7 days', 'sr_session'
GET, POST = {}, {}
VERSION, DOWNLOADS = '8', '/var/lib/superradius'
LARGE = {'import-users': 8_000_000}   # what may be sent, in bytes. Everything else: 200,000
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
    'Users': [('users.view', 'See users'), ('users.add', 'Add users'), ('users.edit', 'Change name, phone, address and notes'), ('users.password', 'Change a user’s password'), ('users.renew', 'Renew a profile'),
              ('users.plan', 'Change the profile of a user whose profile has ended, without a charge'), ('users.date', 'Change the end date'), ('users.extend', 'Give free extra time'), ('users.network', 'Set a fixed address and number of devices'),
              ('users.move', 'Move a user to another manager'), ('users.onoff', 'Turn users on and off'), ('users.rename', 'Change usernames'), ('users.delete', 'Delete users and bring them back'), ('users.disconnect', 'Disconnect users'), ('users.server', 'Move users between Daddy SAS and our server')],
    'Profiles': [('profiles.view', 'See profiles and prices'), ('profiles.edit', 'Add and change profiles'), ('profiles.prices', 'Set prices for managers and customers')],
    'Money': [('bills.view', 'See bills'), ('bills.add', 'Make bills'), ('bills.pay', 'Take payment for bills'), ('bills.check', 'Compare payments with the bank account'), ('bills.cancel', 'Cancel bills'), ('renewals.view', 'See renewals'), ('renewals.refund', 'Give money back for a renewal'), ('sales.view', 'See sales, and the money each person took')],
    'Staff': [('managers.view', 'See managers, their balance and money history'), ('managers.edit', 'Add, change and delete staff logins below them'), ('managers.transfer', 'Send their own balance to people below them, and take it back'), ('managers.money', 'Add and take the money of managers and cashiers')],
    'Help requests': [('tickets.view', 'See help requests'), ('tickets.edit', 'Write and answer help requests')],
    'System': [('reports.view', 'See connections, internet use and login tries'), ('log.view', 'See what people did'), ('routers.view', 'See routers'), ('settings.edit', 'Change settings, offices and address groups')]}
EVERY = [k for group in PERMS.values() for k, _ in group]
OFFICE = {'users.server', 'profiles.edit', 'managers.money', 'settings.edit', 'bills.check'}   # these touch everyone, so they never work for a manager or a manager's staff
NEEDS = {'renewals.refund': 'renewals.view', 'bills.add': 'users.view', 'users.renew': 'profiles.view', 'users.add': 'profiles.view', 'users.plan': 'profiles.view', 'profiles.prices': 'managers.view', 'tickets.edit': 'users.view'}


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
    return p - OFFICE if u['role'] in ('manager', 'cashier') or u['parent_id'] else p


ACCOUNT = 'SELECT u.id, u.username, u.role, u.role_id, u.parent_id, u.perms, u.must_change, u.balance, u.debt, u.enabled, r.perms AS role_perms, r.name AS role_name FROM panel_users u LEFT JOIN roles r ON r.id = u.role_id'   # deleted people are left out by each caller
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
    return me['id'] if me['role'] == 'manager' else me['parent_id'] if me['role'] in ('staff', 'cashier') else None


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
    out = {'now': dt.datetime.now(dt.timezone.utc), 'me': {**rows(db, 'SELECT id, username, full_name, role, balance, debt, email, must_change FROM panel_users WHERE id = %s', (me['id'],))[0], 'can': sorted(can), 'role_name': me['role_name'] or 'Admin', 'boss': m['id'] if boss(me) else None, 'seen_by': me.get('seen_by')}}
    if me['must_change']:
        return {**out, 'users': [], 'online': [], 'profiles': [], 'team': [], 'nas': [], 'settings': {}, 'hours': [], 'roles': [], 'sites': [], 'pools': [], 'prices': [], 'accounts': []}
    see = 'users.view' in can
    out['users'] = rows(db, f'''SELECT c.id, c.username, c.full_name, c.phone, c.address, c.notes, c.profile_id, c.manager_id, c.enabled, c.expires_at AS expiration, host(c.static_ip) AS static_ip,
        c.max_sessions, coalesce(b.unpaid, 0) AS unpaid, b.promise, c.created_at, c.created_by, c.wa_off, wa_number(c.phone) AS wa, c.email, c.city, c.national_id, c.company, c.contract_id, c.site_id, c.auto_renew, c.moved_at IS NOT NULL AS moved, c.used_down, c.used_up, c.used_secs, c.extra_bytes, c.trial, c.points, coalesce(u.down_bytes, 0) AS today_dl, coalesce(u.up_bytes, 0) AS today_ul, coalesce(u.seconds, 0) AS today_secs, n.mode, n.allowed, n.rate
        FROM customers c LEFT JOIN usage_daily u ON u.username = c.username AND u.day = current_date LEFT JOIN (SELECT customer_id, sum(total) AS unpaid, min(promise) AS promise FROM invoices WHERE paid_at IS NULL AND cancelled_at IS NULL GROUP BY 1) b ON b.customer_id = c.id CROSS JOIN LATERAL plan_now(c.username) n WHERE c.deleted_at IS NULL AND {OWN} ORDER BY c.id''', t) if see else []
    out['online'] = rows(db, LIVE, t) if see else []
    out['profiles'] = rows(db, 'SELECT p.*, (SELECT count(*) FROM profile_rules r WHERE r.profile_id = p.id) AS rules FROM profiles p ORDER BY p.id') if 'profiles.view' in can else rows(db, 'SELECT id, name, enabled, kind FROM profiles ORDER BY id')
    if me['role'] != 'admin':   # their own prices, and no profiles that they may not sell. Those of their users keep a name.
        t.update(me=me['id'], boss=boss(me)); mine = {r['id']: r for r in rows(db, f'SELECT p.id, may_sell(%(me)s, p.id) AS sell, (list_price(%(boss)s, p.id)).*, EXISTS (SELECT 1 FROM customers c WHERE c.profile_id = p.id AND c.deleted_at IS NULL AND {OWN}) AS used FROM profiles p', t)}
        out['profiles'] = [{**{k: v for k, v in x.items() if k != 'allowed_managers'}, 'hidden': not mine[x['id']]['sell'], **({'price': mine[x['id']]['user_price'], 'cost': mine[x['id']]['price'] if boss(me) and 'managers.view' in can else None} if 'price' in x else {})} for x in out['profiles'] if mine[x['id']]['sell'] or mine[x['id']]['used'] and see or 'profiles.edit' in can]
    out['team'] = rows(db, 'SELECT u.profile_ids, u.id, u.username, u.role, u.role_id, r.name AS role_name, u.perms, u.enabled, u.parent_id, u.full_name, u.phone, u.whatsapp, u.wa_paid, u.email, u.address, u.company, u.site_id, u.points, u.created_by, u.notes, u.discount_rate, u.debt_limit, u.max_users, u.balance, u.debt, u.must_change, u.last_login, u.created_at FROM panel_users u LEFT JOIN roles r ON r.id = u.role_id WHERE u.deleted_at IS NULL AND (%(team)s::int[] IS NULL OR u.id = ANY(%(team)s::int[])) ORDER BY u.id', t)
    if 'managers.view' not in can:   # only names, to show whose customer someone is
        out['team'] = [{k: m[k] for k in ('id', 'username', 'role', 'parent_id')} for m in out['team']]
    out['accounts'] = rows(db, 'SELECT id, name, holder, number, enabled FROM accounts ORDER BY name') if can & {'users.renew', 'bills.view', 'settings.edit'} else []
    out['sites'] = rows(db, 'SELECT id, name FROM sites ORDER BY name')
    out['pools'] = rows(db, "SELECT p.id, p.name, host(p.first_ip) AS first_ip, host(p.last_ip) AS last_ip, p.last_ip - p.first_ip + 1 AS size, (SELECT count(*) FROM sessions s WHERE s.stopped_at IS NULL AND s.ip BETWEEN p.first_ip AND p.last_ip) AS used FROM ip_pools p ORDER BY p.name") if can & {'settings.edit', 'profiles.edit'} else []
    # What each customer pays can differ by manager, so the pages show these and not the price in the profile.
    out['prices'] = rows(db, f'SELECT x.manager_id, x.profile_id, l.user_price FROM (SELECT DISTINCT c.manager_id, c.profile_id FROM customers c WHERE c.deleted_at IS NULL AND {OWN}) x CROSS JOIN LATERAL list_price(x.manager_id, x.profile_id) l', t) if see and 'profiles.view' in can else []
    out['nas'] = rows(db, 'SELECT n.id, n.nasname, n.shortname, n.coa_port, (SELECT max(updated_at) FROM sessions WHERE nas = n.nasname::inet) AS last_report FROM nas n ORDER BY n.id')
    out['settings'] = {r['key']: r['value'] for r in rows(db, 'SELECT key, value FROM settings')} if 'settings.edit' in can else {}
    out['whatsapp'] = {**rows(db, "SELECT enabled AND EXISTS (SELECT 1 FROM wa_numbers WHERE status IN ('on', 'off')) AS enabled, paid_shown FROM whatsapp")[0], 'contacts': {str(r['m']): r['contact'] for r in rows(db, 'SELECT coalesce(x.m, 0) AS m, wa_contact(x.m) AS contact FROM (SELECT DISTINCT manager_id AS m FROM customers WHERE deleted_at IS NULL) x')}, 'texts': {r['kind']: r['body'] for r in rows(db, 'SELECT kind, body FROM wa_texts')}}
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
            'months': rows(db, "SELECT date_trunc('month', day)::date AS month, sum(down_bytes)::bigint AS dl, sum(up_bytes)::bigint AS ul, sum(seconds)::bigint AS seconds, count(*) AS days FROM usage_daily WHERE username = %s GROUP BY 1 ORDER BY 1 DESC LIMIT 24", u),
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
    return {'rules': rows(db, "SELECT id, name, to_char(from_time, 'HH24:MI') AS from_time, to_char(to_time, 'HH24:MI') AS to_time, days, used_bytes, target, times, down_kbps, up_kbps, burst, pool FROM profile_rules WHERE profile_id = %s ORDER BY used_bytes, id", n),
            'attributes': rows(db, 'SELECT id, attribute, value, enabled FROM profile_attributes WHERE profile_id = %s ORDER BY id', n) if 'profiles.edit' in me['can'] else []}


@route(GET, 'invoices', 'bills.view')
def invoices(db, me, q):
    return rows(db, f'''SELECT i.id, i.number, i.customer_id, c.username, c.full_name, i.created_at, i.created_by, i.items, i.subtotal, i.discount, i.vat, i.total, i.due, i.paid_at, i.paid_by, i.method, i.cancelled_at, i.note, c.phone, i.account_id, b.name AS account, a.old_expires_at, a.new_expires_at AS ends, a.at AS renewed_at, i.reference, i.checked_at, i.checked_by, i.promise, i.promise_note
        FROM invoices i JOIN customers c ON c.id = i.customer_id LEFT JOIN accounts b ON b.id = i.account_id LEFT JOIN activations a ON a.invoice_id = i.id AND a.refunded_at IS NULL WHERE {OWN} AND (%(user)s::int IS NULL OR i.customer_id = %(user)s) AND (%(id)s::int IS NULL OR i.id = %(id)s) ORDER BY i.id DESC LIMIT 10000''', {'team': team(db, me), 'user': int(q['user']) if 'user' in q else None, 'id': int(q['id']) if 'id' in q else None})


RENEWAL = 'a.id, a.at, a.customer_id, c.username, p.name AS profile, m.username AS manager, y.username AS payer, a.payer_id, a.times, a.user_price, a.cost, a.loan, a.points, a.old_expires_at, a.new_expires_at, a.created_by, a.refunded_at, a.part_refunded_at, a.given_back, a.invoice_id, i.paid_at'


def own_costs(me, found):
    """What a manager was charged is for that manager and those above, not for a cashier."""
    if 'managers.view' not in me['can']:
        for r in found:
            if r['payer_id'] != me['id']:
                r.update(cost=None, loan=0)
    return found


@route(GET, 'renewals', 'renewals.view')
def renewals(db, me, q):
    return own_costs(me, rows(db, f'''SELECT {RENEWAL}
        FROM activations a JOIN customers c ON c.id = a.customer_id JOIN profiles p ON p.id = a.profile_id LEFT JOIN panel_users m ON m.id = a.manager_id LEFT JOIN panel_users y ON y.id = a.payer_id LEFT JOIN invoices i ON i.id = a.invoice_id WHERE {OWN} AND (NOT %(today)s OR a.at >= current_date) ORDER BY a.id DESC LIMIT 10000''', {'team': team(db, me), 'today': q.get('today') == '1'}))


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
    found = rows(db, f'SELECT c.id, c.username, c.enabled, c.expires_at, c.profile_id, c.manager_id, c.used_down, c.used_up, c.used_secs, c.extra_bytes, c.trial, c.points, host(c.static_ip) AS static_ip, c.max_sessions, c.site_id, c.password, (SELECT mode FROM plan_now(c.username)) AS mode FROM customers c WHERE c.id = ANY(%(ids)s) AND c.deleted_at IS NULL AND {OWN} ORDER BY c.id FOR UPDATE', {'ids': chosen, 'team': team(db, me)})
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
    v = dict(full_name=text(b, 'full_name'), phone=text(b, 'phone', 40), address=text(b, 'address', 300), notes=text(b, 'notes', 2000), email=text(b, 'email'), city=text(b, 'city', 100), national_id=text(b, 'national_id', 40), company=text(b, 'company'), contract_id=text(b, 'contract_id', 100),
             site_id=office(db, b), auto_renew=b.get('auto_renew') is True, wa_off=b.get('wa_off') is True, profile_id=number(b, 'profile_id', 'Profile', 1, 2**31 - 1), max_sessions=number({'max_sessions': 1, **b}, 'max_sessions', 'Devices at the same time', 1, 50), enabled=b.get('enabled') is True)
    can, mine = me['can'], boss(me)
    if b.get('id'):   # boxes that are not on the form keep what was saved
        for k in ('email', 'city', 'national_id', 'company', 'contract_id', 'site_id', 'auto_renew', 'max_sessions', 'wa_off'):
            if k not in b:
                del v[k]
    try:
        v['static_ip'] = str(ipaddress.IPv4Address(text(b, 'static_ip', 40))) if text(b, 'static_ip', 40) else None
    except ValueError:
        raise Bad('The fixed address is not right. Write it like 100.64.0.5.')
    if b.get('id') and 'static_ip' not in b:
        del v['static_ip']
    if 'users.move' in can and 'manager_id' in b:
        v['manager_id'] = number(b, 'manager_id', 'Owner', 0, 2**31 - 1) or None
        if v['manager_id'] and not rows(db, "SELECT 1 FROM panel_users WHERE id = %(id)s AND role = 'manager' AND deleted_at IS NULL AND (%(team)s::int[] IS NULL OR id = ANY(%(team)s::int[]))", {'id': v['manager_id'], 'team': team(db, me)}):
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
        for tick, keys in {'users.plan': ('profile_id',), 'users.network': ('max_sessions', 'static_ip'), 'users.onoff': ('enabled',), 'users.renew': ('auto_renew',), 'users.edit': ('full_name', 'phone', 'address', 'notes', 'email', 'city', 'national_id', 'company', 'contract_id', 'site_id', 'wa_off')}.items():
            if tick not in can:
                for k in keys:
                    v.pop(k, None)
        if password:
            need(me, 'users.password')
        if not v:
            raise Bad('Your account may not change users. Ask the main admin.', 403)
        if v.get('profile_id', old['profile_id']) != old['profile_id']:
            only_admin(me, [old]); allowed_profile(db, v['profile_id'], v.get('manager_id', old['manager_id']), v.get('site_id', old['site_id']), me)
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
    v['created_by'] = me['username']
    room(db, v.get('manager_id'))
    p = allowed_profile(db, v['profile_id'], v.get('manager_id'), v['site_id'], me)
    if me['role'] != 'admin':   # someone else's new user starts ended, and gets internet with the first renewal
        v.pop('expires_at', None)
    if not v.get('expires_at') and p['free_hours']:   # the free start that the profile gives a new customer
        v.update(expires_at=dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=p['free_hours']), trial=True)
    elif 'expires_at' not in v:   # someone who may not set the date: the customer connects after the first renewal
        v['expires_at'] = dt.datetime.now(dt.timezone.utc)
    db.execute(f"INSERT INTO customers ({', '.join(v)}) VALUES ({', '.join(['%s'] * len(v))}) RETURNING id", list(v.values()))
    new = db.fetchone()['id']; note(db, me, 'User added', v['username'])
    return {'id': new}


def room(db, manager_id, more=1):
    """Stops when this manager would have more users than they may."""
    m = manager_id and rows(db, 'SELECT username, max_users, (SELECT count(*) FROM customers WHERE manager_id = p.id AND deleted_at IS NULL) AS n FROM panel_users p WHERE id = %s FOR UPDATE', (manager_id,))[0]
    if m and m['max_users'] and m['n'] + more > m['max_users']:
        raise Bad(f"{m['username']} may have {m['max_users']} users, and has {m['n']}. An admin can raise this number.")


def office(db, b):
    n = b.get('site_id') and number(b, 'site_id', 'Office', 0, 2**31 - 1) or None
    if n and not rows(db, 'SELECT 1 FROM sites WHERE id = %s', (n,)):
        raise Bad('This office was deleted. Choose another one.')
    return n


def running(f):
    return f['enabled'] and f['mode'] not in ('ended', 'expired') and (f['expires_at'] is None or f['expires_at'] > dt.datetime.now(dt.timezone.utc))


def only_admin(me, found):
    busy = next((f['username'] for f in found if running({**f, 'enabled': True})), None)
    if busy and me['role'] != 'admin':
        raise Bad(f"The profile of {busy} is still running, so only an admin can change it.", 403)


def allowed_profile(db, profile_id, manager_id, site_id=None, me=None):
    p = rows(db, 'SELECT * FROM profiles WHERE id = %s', (profile_id,))
    if not p:
        raise Bad('This profile was deleted. Reload the page.')
    billing.check_sale(db, p[0], manager_id, site_id, me)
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
    why = text(b, 'reason', 300)
    for f in found:
        db.execute('INSERT INTO extra_time (customer_id, amount, unit, reason, who) VALUES (%s, %s, %s, %s, %s)', (f['id'], n, unit, why, me['username']))
    note(db, me, 'Extended without charge', f"{n} {unit}: {summary(found)}")
    return {'count': len(found), 'drop': ended}   # someone on the expired pool must reconnect to get their speed back


@route(POST, 'quote', 'users.renew')
def quote(db, me, b):
    lines = billing.quote(db, names_of(db, me, ids(b)), b.get('profile_id') and number(b, 'profile_id', 'Profile', 1, 2**31 - 1), sell_price(b), b.get('method') == 'Points', months(b), me)
    charged, see, one = {}, 'managers.view' in me['can'], lines[0]
    for q in lines:
        if q['payer']:
            m = charged.setdefault(q['payer']['id'], {'manager': q['payer']['username'], 'me': q['payer']['id'] == me['id'], 'balance': q['payer']['balance'] if see or q['payer']['id'] in (me['id'], boss(me)) else None, 'cost': Decimal(0), 'loan': Decimal(0)}); m['cost'] += q['cost']; m['loan'] += q['loan']
    p = one['profile']
    return {'count': len(lines), 'total': sum(q['user'] for q in lines), 'until': one['until'] if len(lines) == 1 else None, 'charged': [m for m in charged.values() if see or m['balance'] is not None], 'points': one['customer']['points'],
            'days': one['days'] if len(lines) == 1 else None, 'of_days': one['of_days'], 'parts': sum(1 for q in lines if q['days'] and q['days'] < q['of_days']),
            'unpaid': rows(db, "SELECT i.id, i.number, i.customer_id, c.username, i.created_at, i.total, i.promise, i.promise_note, (SELECT string_agg(x->>'item', ', ') FROM jsonb_array_elements(i.items) x) AS what FROM invoices i JOIN customers c ON c.id = i.customer_id WHERE i.customer_id = ANY(%s) AND i.paid_at IS NULL AND i.cancelled_at IS NULL ORDER BY i.id", ([q['customer']['id'] for q in lines],)),
            'profile': {'price': one['normal'], **{k: p[k] for k in ('max_price', 'points', 'points_price', 'kind', 'pay_days', 'limit_time', 'bill_mode', 'month_day', 'full_to_day', 'period_amount', 'period_unit')}} if len(lines) == 1 else None}


def months(b):
    return number({'times': 1, **b}, 'times', 'How many times', 1, 12)


def day(b, key, name):
    try:
        return b.get(key) and dt.date.fromisoformat(str(b[key])) or None
    except ValueError:
        raise Bad(f'{name} is not a date.')


def way(db, b):
    """How the customer paid: by hand or another way, or to one of the bank accounts."""
    n = b.get('account_id') and number(b, 'account_id', 'Bank account', 0, 2**31 - 1) or None
    if n and not rows(db, 'SELECT 1 FROM accounts WHERE id = %s AND enabled', (n,)):
        raise Bad('This bank account is turned off or deleted. Choose another one.')
    method = 'Bank' if n else b.get('method')
    if method not in billing.METHODS + ('Points',):
        raise Bad('Choose how the customer paid.')
    return method, {'account_id': n, 'reference': text(b, 'reference', 100)}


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
    paid = b.get('paid') is True; method, bill = way(db, b) if paid or b.get('method') == 'Points' else (None, {})
    bill.update(promise=day(b, 'promise', 'The day they will pay'), promise_note=text(b, 'promise_note', 500))
    lines = billing.activate(db, found, b.get('profile_id') and number(b, 'profile_id', 'Profile', 1, 2**31 - 1), paid, method, key, me['username'], sell_price(b), months(b), me, **bill)
    if lines:
        note(db, me, 'Renewed', summary(found))
    return {'count': len(found), 'invoices': [q['invoice_id'] for q in lines] if 'bills.view' in me['can'] else [], 'drop': [f['username'] for f in found if lines and f['mode'] != 'normal']}   # they dial in again and get the full speed


@route(POST, 'refund', 'renewals.refund')
def refund(db, me, b):
    n = number(b, 'id', 'Renewal', 1, 2**31 - 1)
    if not rows(db, f'SELECT 1 FROM activations a JOIN customers c ON c.id = a.customer_id WHERE a.id = %(id)s AND {OWN}', {'id': n, 'team': team(db, me)}):
        raise Bad('This renewal does not exist.', 404)
    r = billing.refund(db, n, me['username'], b.get('by_days') is True)
    note(db, me, 'Refunded', r['username'] + (f", {r['days']} unused days, {billing.pkr(r['customer'])}" if r['days'] else ''))
    return {'customer': r['customer'], 'days': r['days'], 'drop': [r['username']]}


@route(POST, 'refund-quote', 'renewals.refund')
def refund_quote(db, me, b):
    """What both ways of giving money back would do. Nothing is saved."""
    n, out = number(b, 'id', 'Renewal', 1, 2**31 - 1), {}
    if not rows(db, f'SELECT 1 FROM activations a JOIN customers c ON c.id = a.customer_id WHERE a.id = %(id)s AND {OWN}', {'id': n, 'team': team(db, me)}):
        raise Bad('This renewal does not exist.', 404)
    for way_ in ('all', 'by_days'):
        db.execute('SAVEPOINT look')
        try:
            out[way_] = billing.refund(db, n, me['username'], way_ == 'by_days')
        except billing.Refused as e:
            out[way_] = {'error': str(e)}
        db.execute('ROLLBACK TO look')
    return out


@route(POST, 'invoice', 'bills.add')
def new_invoice(db, me, b):
    c, items = names_of(db, me, [number(b, 'customer_id', 'User', 1, 2**31 - 1)])[0], []
    if not isinstance(b.get('items'), list) or not 1 <= len(b['items']) <= 50:
        raise Bad('Add at least one line.')
    for i in b['items']:
        if not isinstance(i, dict):
            raise Bad('One of the lines is not valid.')
        items.append({'item': text(i, 'item', 200, 'Item'), 'qty': number(i, 'qty', 'Quantity', 1, 100000), 'price': str(billing.money(str(number(i, 'price', 'Price', 0, 99_999_999, whole=False))))})
    method, bill = way(db, {**b, 'method': b.get('method') if b.get('method') != 'Points' else ''}) if b.get('paid') is True else (None, {})
    n = billing.add_invoice(db, c, items, str(number(b, 'discount', 'Discount', 0, 999_999_999, whole=False)), str(number(b, 'vat', 'VAT', 0, 100, whole=False)), me['username'], b.get('paid') is True, method, day(b, 'due', 'Pay before'), text(b, 'note', 500), promise=day(b, 'promise', 'The day they will pay'), promise_note=text(b, 'promise_note', 500), **bill)
    note(db, me, 'Invoice added', c['username']); return {'id': n}


@route(POST, 'pay', 'bills.pay')
def pay(db, me, b):
    method, bill = way(db, {**b, 'method': b.get('method') if b.get('method') != 'Points' else ''})
    done = rows(db, f'UPDATE invoices i SET paid_at = now(), paid_by = %(who)s, method = %(method)s, account_id = %(account_id)s, reference = %(reference)s FROM customers c WHERE c.id = i.customer_id AND i.id = ANY(%(ids)s) AND i.paid_at IS NULL AND i.cancelled_at IS NULL AND {OWN} RETURNING i.number', {'who': me['username'], 'method': method, 'ids': ids(b), 'team': team(db, me), **bill})
    if not done:
        raise Bad('These bills are already paid or cancelled. Choose an unpaid bill.')
    note(db, me, 'Payment received', ', '.join(d['number'] for d in done)); return {'count': len(done)}


@route(POST, 'promise', 'bills.pay')
def promise(db, me, b):
    done = rows(db, f'UPDATE invoices i SET promise = %(day)s, promise_note = %(note)s FROM customers c WHERE c.id = i.customer_id AND i.id = ANY(%(ids)s) AND i.paid_at IS NULL AND i.cancelled_at IS NULL AND {OWN} RETURNING i.number', {'day': day(b, 'promise', 'The day they will pay'), 'note': text(b, 'promise_note', 500), 'ids': ids(b), 'team': team(db, me)})
    if not done:
        raise Bad('This bill is already paid or cancelled.')
    note(db, me, 'Payment promised', ', '.join(d['number'] for d in done)); return {}


@route(POST, 'check-payment', 'bills.check')
def check_payment(db, me, b):
    """Someone saw this money in the bank account, or takes that back."""
    on = b.get('on') is not False
    done = rows(db, 'UPDATE invoices SET checked_at = CASE WHEN %(on)s THEN now() END, checked_by = CASE WHEN %(on)s THEN %(who)s END WHERE id = ANY(%(ids)s) AND paid_at IS NOT NULL AND cancelled_at IS NULL AND (checked_at IS NULL) = %(on)s RETURNING number', {'on': on, 'who': me['username'], 'ids': ids(b)})
    if not done:
        raise Bad('Choose a payment that is not checked yet.' if on else 'This payment was not checked.')
    note(db, me, 'Payment checked' if on else 'Payment check taken back', ', '.join(d['number'] for d in done)); return {'count': len(done)}


@route(GET, 'account-totals', 'bills.view')
def account_totals(db, me, q):
    """Money that came to each bank account, and what nobody has compared with the bank yet."""
    return rows(db, f"""SELECT b.id, b.name, b.holder, b.number, b.enabled, coalesce(sum(i.total) FILTER (WHERE i.paid_at >= current_date), 0) AS today, coalesce(sum(i.total) FILTER (WHERE i.paid_at >= date_trunc('month', now())), 0) AS month, coalesce(sum(i.total), 0) AS total,
        coalesce(sum(i.total) FILTER (WHERE i.checked_at IS NULL), 0) AS open, count(i.id) FILTER (WHERE i.checked_at IS NULL) AS open_n
        FROM accounts b LEFT JOIN (SELECT i.* FROM invoices i JOIN customers c ON c.id = i.customer_id WHERE i.paid_at IS NOT NULL AND i.cancelled_at IS NULL AND {OWN}) i ON i.account_id = b.id GROUP BY b.id ORDER BY b.name""", {'team': team(db, me)})


@route(POST, 'bank-account', 'settings.edit')
def save_bank(db, me, b):
    n = b.get('id') and number(b, 'id', 'Bank account', 1, 2**31 - 1)
    if b.get('delete') is True:
        if rows(db, 'SELECT 1 FROM invoices WHERE account_id = %s LIMIT 1', (n,)):
            raise Bad('Money already came to this account, so it stays for your records. Turn it off instead.')
        db.execute('DELETE FROM accounts WHERE id = %s', (n,)); note(db, me, 'Bank account deleted', str(b.get('name') or n)[:100]); return {}
    v = (text(b, 'name', 100, 'Name'), text(b, 'holder', 100), text(b, 'number', 60), b.get('enabled') is True)
    db.execute(*(('UPDATE accounts SET name = %s, holder = %s, number = %s, enabled = %s WHERE id = %s', (*v, n)) if n else ('INSERT INTO accounts (name, holder, number, enabled) VALUES (%s, %s, %s, %s)', v)))
    note(db, me, 'Bank account saved', v[0]); return {}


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
        if rows(db, 'SELECT 1 FROM panel_users WHERE role_id = %s AND deleted_at IS NULL', (n,)):
            raise Bad('Some people still have this role. Give them another role first.')
        db.execute('UPDATE panel_users SET role_id = NULL WHERE role_id = %s AND deleted_at IS NOT NULL', (n,))   # the database gives them a ready-made one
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
        if b.get('kind') not in ('manager', 'staff', 'cashier'):
            raise Bad('Choose if this role has its own users and balance.')
        db.execute('INSERT INTO roles (name, kind, perms) VALUES (%s, %s, %s) RETURNING id', (name, b['kind'], perms)); n = db.fetchone()['id']
    note(db, me, 'Role saved', name); return {'id': n}


def account_of(db, me, n):
    """A staff login that this person may change: below them, and with no ticks that they do not have."""
    mine, old = team(db, me), rows(db, ACCOUNT + ' WHERE u.id = %s AND u.deleted_at IS NULL FOR UPDATE OF u', (n,))
    if not old or mine is not None and n not in mine:
        raise Bad('This account does not exist.', 404)
    if me['role'] != 'admin' and (n == me['id'] or n == boss(me) or old[0]['role'] == 'admin' or not perms_of(old[0]) <= me['can']):
        raise Bad('This person can do more than you, so you cannot change their account. Ask the main admin.', 403)
    return old[0]


def login_name(b, key='username'):
    name = text(b, key, 60, 'Username').lower()
    if '@' in name:
        raise Bad('Write the email in its own box. The username cannot have @ in it.')
    return name


@route(POST, 'account', 'managers.edit')
def save_account(db, me, b):
    admin, mine, n = me['role'] == 'admin', team(db, me), b.get('id') and number(b, 'id', 'Account', 1, 2**31 - 1)
    old = []
    if n:
        old = [account_of(db, me, n)]
    old = old and old[0]
    v = {'address': text(b, 'address', 300), 'company': text(b, 'company'), 'full_name': text(b, 'full_name'), 'phone': text(b, 'phone', 40), 'notes': text(b, 'notes', 1000), 'enabled': b.get('enabled') is True, 'must_change': b.get('must_change') is True}
    if 'whatsapp' in b:
        v['whatsapp'] = text(b, 'whatsapp', 40) and rows(db, 'SELECT wa_number(%s) AS n', (b['whatsapp'],))[0]['n']
        if text(b, 'whatsapp', 40) and not v['whatsapp']:
            raise Bad('The WhatsApp number is not right. Write it like 0300 1234567.')
    if admin and 'wa_paid' in b:
        v['wa_paid'] = b['wa_paid'] is True
    if admin and 'site_id' in b:
        v['site_id'] = office(db, b)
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
    if v['parent_id'] and (not rows(db, "SELECT 1 FROM panel_users WHERE id = %s AND role = 'manager' AND deleted_at IS NULL", (v['parent_id'],)) or mine is not None and v['parent_id'] not in mine):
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
        v.update(username=login_name(b), created_by=me['username'])
        db.execute(f"INSERT INTO panel_users ({', '.join(v)}) VALUES ({', '.join(['%s'] * len(v))}) RETURNING id", list(v.values())); n = db.fetchone()['id']
        note(db, me, 'Account added', v['username']); return {'id': n}
    if n == me['id'] and (v['role'] != 'admin' or not v['enabled']):
        raise Bad('You cannot take away your own admin access.')
    if (old['balance'] or old['debt']) and v['role'] not in ('manager', 'cashier'):
        raise Bad('This person still has a balance or owes money. Take the money back or mark it as paid first.')
    if old['role'] == 'manager' and v['role'] != 'manager' and (rows(db, 'SELECT 1 FROM customers WHERE manager_id = %s AND deleted_at IS NULL UNION SELECT 1 FROM panel_users WHERE parent_id = %s AND deleted_at IS NULL', (n, n))):
        raise Bad('This manager still has users or staff. Move those first.')
    if v['parent_id'] and rows(db, 'WITH RECURSIVE t AS (SELECT id FROM panel_users WHERE id = %s UNION SELECT p.id FROM panel_users p JOIN t ON p.parent_id = t.id) SELECT 1 FROM t WHERE id = %s', (n, v['parent_id'])):
        raise Bad('A manager cannot be placed under themselves.')
    db.execute('UPDATE panel_users SET ' + ', '.join(f'{k} = %s' for k in v) + ' WHERE id = %s', [*v.values(), n])
    if password or not v['enabled']:
        db.execute('DELETE FROM panel_sessions WHERE user_id = %s AND token_hash <> %s', (n, me['token']))
    note(db, me, 'Account edited', old['username'] + (', new password' if password else '')); return {'id': n}


@route(POST, 'money', 'managers.money')
def manager_money(db, me, b):
    n, kind, amount = number(b, 'id', 'Manager', 1, 2**31 - 1), b.get('kind'), billing.money(str(number(b, 'amount', 'Amount', 0.01, 99_999_999, whole=False)))
    m = rows(db, "SELECT username FROM panel_users WHERE id = %s AND role IN ('manager', 'cashier') AND deleted_at IS NULL", (n,))
    if not m:
        raise Bad('Choose a manager or a cashier.')
    moves = {'deposit': ('Deposit', amount, 0), 'loan': ('Deposit on credit', amount, amount), 'withdraw': ('Withdrawal', -amount, 0), 'debt': ('Debt paid', Decimal(0), -amount)}
    if kind not in moves:
        raise Bad('Choose what to do.')
    name, change, debt = moves[kind]
    billing.move(db, n, name, change, me['username'], text(b, 'comment') or '', debt)
    note(db, me, name, f"{billing.pkr(amount)}, {m[0]['username']}"); return {}


@route(POST, 'transfer', 'managers.transfer')
def transfer(db, me, b):
    """A manager sends part of their own balance to someone below them, or takes it back."""
    n, amount, mine, words = number(b, 'id', 'Person', 1, 2**31 - 1), billing.money(str(number(b, 'amount', 'Amount', 0.01, 99_999_999, whole=False))), boss(me), text(b, 'comment')
    if not mine:
        raise Bad('The main office has no balance of its own. Use “Add money” instead.')
    m = rows(db, "SELECT username FROM panel_users WHERE id = %s AND role IN ('manager', 'cashier') AND deleted_at IS NULL AND id = ANY(%s) AND id <> ALL(%s)", (n, team(db, me), [mine, me['id']]))
    if not m:
        raise Bad('Choose a cashier or manager who works under you.')
    if b.get('kind') not in ('send', 'back'):
        raise Bad('Choose what to do.')
    db.execute('SELECT 1 FROM panel_users WHERE id IN (%s, %s) ORDER BY id FOR UPDATE', (mine, n))
    own = rows(db, 'SELECT username FROM panel_users WHERE id = %s', (mine,))[0]['username']; back = b['kind'] == 'back'; add = f': {words}' if words else ''
    for who_, change, other in sorted([(mine, amount if back else -amount, m[0]['username']), (n, -amount if back else amount, own)], key=lambda x: x[1]):   # the one who pays first
        billing.move(db, who_, 'Balance sent' if change < 0 else 'Balance received', change, me['username'], ('To ' if change < 0 else 'From ') + other + add)
    note(db, me, 'Balance taken back' if back else 'Balance sent', f"{billing.pkr(amount)}, {m[0]['username']}"); return {}


@route(POST, 'account-profiles', 'managers.edit')
def account_profiles(db, me, b):
    """Which profiles this person may give to users. Only profiles that the one who decides may sell can be added or taken away."""
    u, chosen = account_of(db, me, number(b, 'id', 'Account', 1, 2**31 - 1)), b.get('profiles')
    if u['role'] == 'admin':
        raise Bad('An admin may use every profile.')
    if not isinstance(chosen, list) or not all(type(i) is int for i in chosen):
        raise Bad('Choose the profiles again.')
    known = {r['id']: r for r in rows(db, 'SELECT id, is_private, allowed_managers, may_sell(%s, id) AS mine, may_sell(%s, id) AS had FROM profiles', (None if me['role'] == 'admin' else me['id'], u['id']))}
    if not all(i in known and known[i]['mine'] for i in chosen):
        raise Bad('You can only allow profiles that you have yourself. Reload the page.', 403)
    now = {i for i, r in known.items() if (i in chosen if r['mine'] else r['had'])}
    db.execute('UPDATE panel_users SET profile_ids = %s WHERE id = %s', (sorted(now), u['id']))
    if u['role'] == 'manager':
        for i, r in known.items():
            if r['is_private'] and r['mine'] and (i in now) != (u['id'] in r['allowed_managers']):
                db.execute('UPDATE profiles SET allowed_managers = array_remove(allowed_managers, %s) || %s WHERE id = %s', (u['id'], [u['id']] if i in now else [], i))
    note(db, me, 'Allowed profiles changed', f"{u['username']}, {len(now)} profiles"); return {'count': len(now)}


@route(GET, 'account-profiles', 'managers.edit')
def see_account_profiles(db, me, q):
    n, t = int(q.get('id', 0)), team(db, me)
    if t is not None and n not in t or not rows(db, 'SELECT 1 FROM panel_users WHERE id = %s AND deleted_at IS NULL', (n,)):
        raise Bad('This account does not exist.', 404)
    return rows(db, "SELECT p.id, p.name, p.enabled, p.is_private, p.down_kbps, p.up_kbps, may_sell(%(n)s, p.id) AS on, coalesce(may_sell((SELECT parent_id FROM panel_users WHERE id = %(n)s), p.id), true) AS above FROM profiles p WHERE p.kind <> 'Expired' AND may_sell(%(me)s, p.id) ORDER BY p.name", {'n': n, 'me': None if me['role'] == 'admin' else me['id']})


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
        if rows(db, 'SELECT 1 FROM customers WHERE profile_id = %(id)s UNION ALL SELECT 1 FROM activations WHERE profile_id = %(id)s UNION ALL SELECT 1 FROM profiles WHERE %(id)s IN (next_profile_id, quota_next_profile_id, daily_next_profile_id) AND id <> %(id)s LIMIT 1', {'id': n}):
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
    v = dict(name=text(b, 'name', 100, 'Name'), enabled=on('enabled'), kind=b.get('kind'), bill_mode=b.get('bill_mode', 'full'), full_to_day=number({'full_to_day': 10, **b}, 'full_to_day', 'Full price until day', 1, 28), description=text(b, 'description', 500), down_kbps=down, up_kbps=up, burst=boost(b, down, up), priority=number(b, 'priority', 'Priority', 0, 8),
             price=str(number(b, 'price', 'Price', 0, 99_999_999, whole=False)), vat=str(number(b, 'vat', 'VAT', 0, 100, whole=False)), max_price=str(number(b, 'max_price', 'Highest price', 0, 99_999_999, whole=False)), pay_days=number(b, 'pay_days', 'Days to pay', 0, 90),
             limit_time=on('limit_time'), period_amount=number(b, 'period_amount', 'Lasts for', 1, 8784), period_unit=b['period_unit'], end_time=clock(b, 'end_time', 'The hour it ends') if b.get('end_time') else None, month_day=number(b, 'month_day', 'Day of the month', 0, 28), grace_days=number(b, 'grace_days', 'Extra days', 0, 60),
             limit_down=size('limit_down', 'Download allowed', GB), limit_up=size('limit_up', 'Upload allowed', GB), limit_total=size('limit_total', 'Total data allowed', GB), limit_secs=size('limit_secs', 'Online hours allowed', 3600), carry=on('carry'),
             daily_down=size('daily_down', 'Download in a day', MB), daily_up=size('daily_up', 'Upload in a day', MB), daily_total=size('daily_total', 'Total data in a day', MB), daily_secs=size('daily_secs', 'Online minutes in a day', 60),
             daily_then=b.get('daily_then'), slow_down_kbps=number(b, 'slow_down_kbps', 'Slow download', 0, KBPS), slow_up_kbps=number(b, 'slow_up_kbps', 'Slow upload', 0, KBPS),
             pool=text(b, 'pool', 100), address_list=text(b, 'address_list', 100), qos_in=text(b, 'qos_in', 100), qos_out=text(b, 'qos_out', 100), expired_pool=text(b, 'expired_pool', 100), next_profile_id=number(b, 'next_profile_id', 'Profile after the end', 0, 2**31 - 1) or None,
             quota_next_profile_id=number(b, 'quota_next_profile_id', 'Profile after the data is used', 0, 2**31 - 1) or None, daily_next_profile_id=number(b, 'daily_next_profile_id', 'Profile after a daily limit', 0, 2**31 - 1) or None,
             quota_then=b.get('quota_then'), pool_mode=b.get('pool_mode'), ignore_static_ip=on('ignore_static_ip'), in_portal=on('in_portal'), site_id=office(db, b), is_private=on('is_private'),
             allowed_managers=b.get('allowed_managers') or [], allow_loan=on('allow_loan'), allow_refund=on('allow_refund'), points=number(b, 'points', 'Points for a renewal', 0, 1_000_000), points_price=number(b, 'points_price', 'Points needed', 0, 100_000_000),
             free_hours=number(b, 'free_hours', 'Free hours', 0, 8784), free_bytes=size('free_bytes', 'Free data', GB), free_secs=size('free_secs', 'Free online hours', 3600))
    if v['kind'] not in ('Prepaid', 'Postpaid', 'Expired') or v['daily_then'] not in ('stop', 'slow', 'profile') or v['quota_then'] not in ('same', 'stop', 'profile') or v['pool_mode'] not in ('router', 'server'):
        raise Bad('Choose the type, who gives the address, and what happens at each limit.')
    if v['period_amount'] > 366 and v['period_unit'] != 'hours':
        raise Bad('Lasts for must be from 1 to 366.')
    if v['daily_then'] == 'slow' and (v['daily_down'] or v['daily_up'] or v['daily_total'] or v['daily_secs']) and not (v['slow_down_kbps'] and v['slow_up_kbps']):
        raise Bad('Write the slow speed for people who reach the daily limit.')
    if v['end_time'] and v['period_unit'] == 'hours':
        raise Bad('A profile that lasts for hours cannot always end at the same time of day. Choose days or months.')
    if v['month_day'] and (v['period_unit'] != 'months' or not v['limit_time']):
        raise Bad('A fixed day of the month needs a profile that lasts for months.')
    if v['bill_mode'] not in ('full', 'full_until', 'by_days'):
        raise Bad('Choose how this profile is billed.')
    if v['bill_mode'] != 'full' and (not v['month_day'] or v['period_amount'] != 1):
        raise Bad('Billing by days needs a profile that lasts 1 month and ends on a fixed day of the month.')
    if v['bill_mode'] == 'full_until' and v['full_to_day'] < v['month_day']:
        raise Bad(f"The last day for the full price must be day {v['month_day']} or later.")
    if float(v['max_price']) and float(v['max_price']) < float(v['price']):
        raise Bad('The highest price is lower than the normal price.')
    a = v['allowed_managers']
    if not isinstance(a, list) or not all(type(i) is int for i in a) or len(rows(db, "SELECT id FROM panel_users WHERE id = ANY(%s) AND role = 'manager'", (a,))) != len(set(a)):
        raise Bad('Choose the managers again.')
    if not v['is_private']:
        v['allowed_managers'] = []
    for k, when in (('quota_next_profile_id', 'quota_then'), ('daily_next_profile_id', 'daily_then')):
        if v[when] != 'profile':
            v[k] = None
        elif not v[k]:
            raise Bad('Choose the profile that people move to when a limit is reached.')
    for k in ('next_profile_id', 'quota_next_profile_id', 'daily_next_profile_id'):
        if v[k] and (v[k] == n or not rows(db, 'SELECT 1 FROM profiles WHERE id = %s', (v[k],))):
            raise Bad('A profile cannot move people to itself, or to one that was deleted. Choose another profile.')
    if v['pool_mode'] == 'server' and not rows(db, 'SELECT 1 FROM ip_pools WHERE name = %s', (v['pool'],)):
        raise Bad('Choose one of our own address groups. You can add one under Settings, Address groups.')
    was = rows(db, 'SELECT is_private FROM profiles WHERE id = %s', (n,)) if n else []
    if n:
        db.execute('UPDATE profiles SET ' + ', '.join(f'{k} = %s' for k in v) + ' WHERE id = %s', [*v.values(), n])
        if not db.rowcount:
            raise Bad('This profile was deleted. Reload the page.', 404)
    else:
        db.execute(f"INSERT INTO profiles ({', '.join(v)}) VALUES ({', '.join(['%s'] * len(v))}) RETURNING id", list(v.values())); n = db.fetchone()['id']
        if b.get('copy_of'):   # a copy also gets the speed rules and router settings
            c = number(b, 'copy_of', 'Profile', 1, 2**31 - 1)
            db.execute('INSERT INTO profile_rules (profile_id, name, from_time, to_time, days, used_bytes, target, times, down_kbps, up_kbps, burst, pool) SELECT %s, name, from_time, to_time, days, used_bytes, target, times, down_kbps, up_kbps, burst, pool FROM profile_rules WHERE profile_id = %s ORDER BY id', (n, c))
            db.execute('INSERT INTO profile_attributes (profile_id, attribute, value, enabled) SELECT %s, attribute, value, enabled FROM profile_attributes WHERE profile_id = %s ORDER BY id', (n, c))
    # People with their own list of profiles get one that is new for everyone, or that was just allowed to them.
    if v['is_private'] or not was or was[0]['is_private']:
        db.execute('UPDATE panel_users SET profile_ids = profile_ids || %s WHERE profile_ids IS NOT NULL AND NOT %s = ANY(profile_ids)' + (' AND id = ANY(%s)' if v['is_private'] else ''), (n, n, *([v['allowed_managers']] if v['is_private'] else [])))
    note(db, me, 'Profile saved', v['name']); return {'id': n}


@route(POST, 'speed', 'profiles.edit')
def speed_control(db, me, b):
    """Makes chosen profiles, or all of them, slower or faster for everyone at once. The saved speed stays as it is, so 100 brings it back."""
    percent, chosen = number(b, 'percent', 'Speed', 5, 500), None if b.get('ids') == 'all' else ids(b)
    done = rows(db, 'UPDATE profiles SET speed_percent = %s WHERE (%s::int[] IS NULL OR id = ANY(%s)) AND speed_percent <> %s RETURNING name', (percent, chosen, chosen, percent))
    note(db, me, 'Speed control', f"{percent} %: " + ', '.join(d['name'] for d in done)) if done else None
    return {'count': len(done)}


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
    v = dict(times=0, name=text(b, 'name', 100, 'Name'), from_time=clock(b, 'from_time', 'The start'), to_time=clock(b, 'to_time', 'The end'), days=sorted(set(days)), used_bytes=round(number(b, 'used_mb', 'Used today', 0, 100_000_000, whole=False) * MB), target=target, down_kbps=0, up_kbps=0, burst=[], pool=None)
    if target == 'speed' and b.get('times'):
        v['times'] = number(b, 'times', 'Times the normal speed', 0.1, 20, whole=False)
    elif target == 'speed':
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


# ---- deleting, new usernames, and changing many users at once ----

@route(POST, 'rename-user', 'users.rename')
def rename_user(db, me, b):
    u, new = names_of(db, me, [number(b, 'id', 'User', 1, 2**31 - 1)])[0], text(b, 'name', 100, 'Username').lower()
    if rows(db, 'SELECT 1 FROM customers WHERE username = %s AND id <> %s', (new, u['id'])):
        raise Bad('That username is already in use. Choose another one.', 409)
    if new != u['username']:
        db.execute('SELECT rename_customer(%s, %s)', (u['id'], new)); note(db, me, 'Username changed', f"{u['username']} is now {new}")
    return {}


@route(POST, 'delete-user', 'users.delete')
def delete_user(db, me, b):
    """Hides users and stops their internet. They can be brought back, and bills and renewals always stay."""
    found = names_of(db, me, ids(b)); busy = next((f['username'] for f in found if running(f)), None)
    if busy:
        raise Bad(f"The profile of {busy} is still running, so they cannot be deleted. Wait until it ends, give the money back, or turn them off first. Nobody was deleted.")
    for f in found:
        db.execute('UPDATE customers SET deleted_at = now(), deleted_by = %s, deleted_name = username, deleted_on = enabled, enabled = false, moved_at = NULL WHERE id = %s', (me['username'], f['id']))
        db.execute('SELECT rename_customer(%s, %s)', (f['id'], f"{f['username']} (deleted {f['id']})"))   # frees the username
    note(db, me, 'User deleted', summary(found))
    return {'count': len(found), 'drop': [f"{f['username']} (deleted {f['id']})" for f in found]}


def gone(db, me, b):
    r = rows(db, f'SELECT c.id, c.username, c.deleted_name, c.deleted_on, c.manager_id FROM customers c WHERE c.id = ANY(%(ids)s) AND c.deleted_at IS NOT NULL AND {OWN} FOR UPDATE', {'ids': ids(b), 'team': team(db, me)})
    if not r:
        raise Bad('These users are not in the deleted list any more. Reload the page.', 404)
    return r


@route(GET, 'deleted', 'users.delete')
def deleted(db, me, q):
    return rows(db, f'''SELECT c.id, c.deleted_name AS username, c.full_name, c.phone, p.name AS profile, m.username AS manager, c.deleted_at, c.deleted_by, EXISTS (SELECT 1 FROM invoices WHERE customer_id = c.id) OR EXISTS (SELECT 1 FROM activations WHERE customer_id = c.id) AS records
        FROM customers c JOIN profiles p ON p.id = c.profile_id LEFT JOIN panel_users m ON m.id = c.manager_id WHERE c.deleted_at IS NOT NULL AND {OWN} ORDER BY c.deleted_at DESC''', {'team': team(db, me)})


@route(POST, 'restore-user', 'users.delete')
def restore_user(db, me, b):
    found = gone(db, me, b)
    for f in found:
        if rows(db, 'SELECT 1 FROM customers WHERE username = %s', (f['deleted_name'],)):
            raise Bad(f"The username {f['deleted_name']} is used by someone else now. Change that one first. Nobody was brought back.", 409)
        room(db, f['manager_id'])
        db.execute('SELECT rename_customer(%s, %s)', (f['id'], f['deleted_name']))
        db.execute('UPDATE customers SET deleted_at = NULL, deleted_by = NULL, deleted_name = NULL, enabled = deleted_on WHERE id = %s', (f['id'],))
    note(db, me, 'User brought back', ', '.join(f['deleted_name'] for f in found)); return {'count': len(found)}


@route(POST, 'erase-user', 'users.delete')
def erase_user(db, me, b):
    found = gone(db, me, b)
    keep = {r['customer_id'] for r in rows(db, 'SELECT customer_id FROM invoices WHERE customer_id = ANY(%(i)s) UNION SELECT customer_id FROM activations WHERE customer_id = ANY(%(i)s)', {'i': [f['id'] for f in found]})}
    if keep:
        raise Bad(f"{next(f['deleted_name'] for f in found if f['id'] in keep)} has bills or renewals, so they stay in this list for your records. Nobody was removed.")
    for f in found:
        db.execute('SELECT erase_customer(%s)', (f['id'],))
    note(db, me, 'User removed for ever', ', '.join(f['deleted_name'] for f in found)); return {'count': len(found)}


@route(POST, 'users-change', ANYONE)
def users_change(db, me, b):
    """One change for many users: the profile, the manager, the office, or renewing by itself."""
    kinds = {'profile': 'users.plan', 'manager': 'users.move', 'office': 'users.edit', 'auto': 'users.renew'}
    kind = b.get('kind')
    if kind not in kinds:
        raise Bad('Choose what to change.')
    need(me, kinds[kind]); found = names_of(db, me, ids(b)); them, out = [f['id'] for f in found], {}
    if kind == 'profile':
        n = number(b, 'value', 'Profile', 1, 2**31 - 1); found = [f for f in found if f['profile_id'] != n]; only_admin(me, found)
        for m, s in {(f['manager_id'], f['site_id']) for f in found}:
            p = allowed_profile(db, n, m, s, me)
        what = ''
        if found:
            db.execute('UPDATE customers SET profile_id = %s, used_down = 0, used_up = 0, used_secs = 0, extra_bytes = 0, trial = false WHERE id = ANY(%s)', (n, [f['id'] for f in found])); what = 'Profile changed to ' + p['name']
    elif kind == 'manager':
        n = number(b, 'value', 'Manager', 0, 2**31 - 1) or None; t = team(db, me)
        m = n and rows(db, "SELECT username FROM panel_users WHERE id = %s AND role = 'manager' AND deleted_at IS NULL", (n,))
        if n and (not m or t is not None and n not in t) or not n and boss(me):
            raise Bad('Choose a manager.')
        found = [f for f in found if f['manager_id'] != n]; room(db, n, len(found))
        db.execute('UPDATE customers SET manager_id = %s WHERE id = ANY(%s)', (n, them)); what = 'Moved to ' + (m[0]['username'] if m else 'the main office')
    elif kind == 'office':
        db.execute('UPDATE customers SET site_id = %s WHERE id = ANY(%s)', (office(db, {'site_id': b.get('value')}), them)); what = 'Office changed'
    else:
        db.execute('UPDATE customers SET auto_renew = %s WHERE id = ANY(%s)', (b.get('value') is True, them)); what = 'Renew by itself ' + ('on' if b.get('value') is True else 'off')
    if found:
        note(db, me, what, summary(found))
    return {**out, 'count': len(found)}


@route(GET, 'history', 'log.view')
def history(db, me, q):
    """What people did with one user, under their name now and before."""
    r = rows(db, f'SELECT c.username FROM customers c WHERE c.id = %(id)s AND {OWN}', {'id': int(q.get('id', 0)), 'team': team(db, me)})
    if not r:
        raise Bad('This user does not exist.', 404)
    names = [r[0]['username']]
    for _ in range(10):
        old = rows(db, "SELECT split_part(detail, ' is now ', 1) AS n FROM panel_log WHERE event = 'Username changed' AND split_part(detail, ' is now ', 2) = %s ORDER BY id DESC LIMIT 1", (names[-1],))
        if not old or old[0]['n'] in names:
            break
        names.append(old[0]['n'])
    pattern = '(^|[ ,])(' + '|'.join(re.escape(n) for n in names) + ')($|[ ,:])'
    return rows(db, 'SELECT id, at, who, event, detail FROM panel_log WHERE detail ~ %s ORDER BY id DESC LIMIT 1000', (pattern,))


@route(GET, 'user-renewals', 'renewals.view')
def user_renewals(db, me, q):
    return own_costs(me, rows(db, f"""SELECT {RENEWAL}
        FROM activations a JOIN customers c ON c.id = a.customer_id JOIN profiles p ON p.id = a.profile_id LEFT JOIN panel_users m ON m.id = a.manager_id LEFT JOIN panel_users y ON y.id = a.payer_id LEFT JOIN invoices i ON i.id = a.invoice_id WHERE a.customer_id = %(id)s AND {OWN} ORDER BY a.id DESC""", {'id': int(q.get('id', 0)), 'team': team(db, me)}))


@route(GET, 'extra-time', 'renewals.view')
def extra_time(db, me, q):
    return rows(db, f'SELECT x.id, x.at, x.customer_id, c.username, x.amount, x.unit, x.reason, x.who FROM extra_time x JOIN customers c ON c.id = x.customer_id WHERE {OWN} ORDER BY x.id DESC LIMIT 5000', {'team': team(db, me)})


# ---- managers ----

@route(POST, 'rename-account', 'managers.edit')
def rename_staff(db, me, b):
    u, new = account_of(db, me, number(b, 'id', 'Account', 1, 2**31 - 1)), login_name(b, 'name')
    if rows(db, 'SELECT 1 FROM panel_users WHERE username = %s AND id <> %s', (new, u['id'])):
        raise Bad('That username is already in use. Choose another one.', 409)
    if new != u['username']:
        db.execute('SELECT rename_account(%s, %s)', (u['id'], new)); note(db, {**me, 'username': new if u['id'] == me['id'] else me['username']}, 'Staff username changed', f"{u['username']} is now {new}")
    return {}


@route(POST, 'delete-account', 'managers.edit')
def delete_account(db, me, b):
    """The login goes. Their users and staff go to move_to, and their money history stays."""
    u, to = account_of(db, me, number(b, 'id', 'Account', 1, 2**31 - 1)), number(b, 'move_to', 'New manager', 0, 2**31 - 1) or None
    if u['id'] == me['id']:
        raise Bad('You cannot delete your own login.')
    if u['balance'] or u['debt']:
        raise Bad(f"{u['username']} has {billing.pkr(u['balance'])} and owes {billing.pkr(u['debt'])}. Take the money back or mark it as paid first, then delete.")
    below = {r['id'] for r in rows(db, 'WITH RECURSIVE t AS (SELECT id FROM panel_users WHERE id = %s UNION SELECT p.id FROM panel_users p JOIN t ON p.parent_id = t.id) SELECT id FROM t', (u['id'],))}
    people = [r['id'] for r in rows(db, 'SELECT id FROM customers WHERE manager_id = %s AND deleted_at IS NULL', (u['id'],))]
    staff = rows(db, 'SELECT 1 FROM panel_users WHERE parent_id = %s AND deleted_at IS NULL', (u['id'],))
    if people or staff:
        mine = team(db, me)
        if to and (to in below or mine is not None and to not in mine or not rows(db, "SELECT 1 FROM panel_users WHERE id = %s AND role = 'manager' AND deleted_at IS NULL", (to,))) or not to and boss(me):
            raise Bad('Choose another manager who gets their users and staff.')
        room(db, to, len(people))
    db.execute('UPDATE customers SET manager_id = %s WHERE manager_id = %s', (to, u['id']))
    db.execute('UPDATE panel_users SET parent_id = %s WHERE parent_id = %s', (to, u['id']))
    db.execute('UPDATE profiles SET allowed_managers = array_remove(allowed_managers, %s) WHERE %s = ANY(allowed_managers)', (u['id'], u['id']))
    db.execute('DELETE FROM manager_prices WHERE manager_id = %s', (u['id'],)); db.execute('DELETE FROM panel_sessions WHERE user_id = %s', (u['id'],))
    if rows(db, 'SELECT 1 FROM journal WHERE manager_id = %(i)s UNION ALL SELECT 1 FROM invoices WHERE manager_id = %(i)s UNION ALL SELECT 1 FROM activations WHERE manager_id = %(i)s OR payer_id = %(i)s UNION ALL SELECT 1 FROM shares WHERE manager_id = %(i)s LIMIT 1', {'i': u['id']}):
        db.execute('DELETE FROM wa_numbers WHERE account_id = %s', (u['id'],))
        db.execute("UPDATE panel_users SET deleted_at = now(), enabled = false, email = NULL, whatsapp = NULL, username = username || ' (deleted ' || id || ')' WHERE id = %s", (u['id'],))
    else:
        db.execute('DELETE FROM panel_users WHERE id = %s', (u['id'],))
    note(db, me, 'Account deleted', u['username']); return {'moved': len(people)}


@route(POST, 'manager-points', 'managers.money')
def manager_points(db, me, b):
    n, change = number(b, 'id', 'Manager', 1, 2**31 - 1), number(b, 'amount', 'Points', -1_000_000, 1_000_000)
    r = rows(db, "UPDATE panel_users SET points = points + %s WHERE id = %s AND role = 'manager' AND deleted_at IS NULL AND points + %s >= 0 RETURNING username, points", (change, n, change))
    if not r:
        raise Bad('This manager does not have that many points. Use a smaller number.')
    note(db, me, 'Manager points', f"{change:+d}, {r[0]['username']}"); return {}


@route(GET, 'manager-papers', 'managers.view')
def manager_papers(db, me, q):
    """Bills and receipts of managers, worked out from the money history, so they always agree with the balance.
    A bill is money that was added, or that they were allowed to owe. A receipt is money that they gave, or got back. What they pay goes to their oldest bill first."""
    lines = rows(db, 'SELECT j.id, j.at, j.manager_id, m.username AS manager, m.full_name, j.operation, j.amount, j.debt, j.detail, j.who FROM journal j JOIN panel_users m ON m.id = j.manager_id WHERE (%(team)s::int[] IS NULL OR j.manager_id = ANY(%(team)s::int[])) AND (%(id)s::int IS NULL OR j.manager_id = %(id)s) ORDER BY j.id', {'team': team(db, me), 'id': int(q['id']) if 'id' in q else None})
    bills, receipts, owed, before = [], [], {}, {}
    for j in lines:
        change = j['debt'] - before.get(j['manager_id'], 0); before[j['manager_id']] = j['debt']; what = {k: j[k] for k in ('id', 'at', 'manager_id', 'manager', 'full_name', 'detail', 'who')}
        if j['operation'] == 'Deposit' or change > 0:
            bill = {**what, 'number': f"M-{j['id']:06d}", 'type': {'Deposit': 'Money added', 'Deposit on credit': 'Money added, pay later'}.get(j['operation'], 'Taken back, pay later' if j['operation'] == 'Your part taken back' else 'Renewal, pay later'), 'total': change if change > 0 else j['amount'], 'left': max(change, Decimal(0))}
            bills.append(bill)
            if change > 0:
                owed.setdefault(j['manager_id'], []).append(bill)
        pay = -change
        for bill in owed.get(j['manager_id'], []):
            if pay <= 0:
                break
            part_ = min(pay, bill['left']); bill['left'] -= part_; pay -= part_
        if j['operation'] in ('Deposit', 'Debt paid', 'Withdrawal'):
            receipts.append({**what, 'number': f"R-{j['id']:06d}", 'type': {'Deposit': 'Paid for balance', 'Debt paid': 'Paid what they owed', 'Withdrawal': 'Money given back'}[j['operation']], 'total': j['amount'] if j['operation'] != 'Debt paid' else -change})
    return {'bills': bills[::-1][:10000], 'receipts': receipts[::-1][:10000]}


@route(GET, 'prices', 'managers.view')
def prices(db, me, q):
    """The price list of one manager, or of the main office. Cost is what the one above them pays."""
    n = int(q.get('id', 0)) or None; t = team(db, me)
    if t is not None and n not in t or n and not rows(db, "SELECT 1 FROM panel_users WHERE id = %s AND role = 'manager' AND deleted_at IS NULL", (n,)):
        raise Bad('Choose a manager.', 404)
    return rows(db, '''SELECT p.id, p.name, p.enabled, p.vat, p.max_price, own.price AS own_price, own.user_price AS own_user_price, l.price, l.user_price, CASE WHEN %(n)s::int IS NULL THEN p.price ELSE (list_price((SELECT parent_id FROM panel_users WHERE id = %(n)s), p.id)).price END AS cost
        FROM profiles p CROSS JOIN LATERAL list_price(%(n)s, p.id) l LEFT JOIN manager_prices own ON own.profile_id = p.id AND own.manager_id IS NOT DISTINCT FROM %(n)s
        WHERE p.kind <> 'Expired' AND may_sell(%(n)s, p.id) ORDER BY p.name''', {'n': n})


@route(POST, 'prices', 'profiles.prices')
def save_prices(db, me, b):
    n, t, mine = number(b, 'id', 'Manager', 0, 2**31 - 1) or None, team(db, me), boss(me)
    if mine and n not in t or n and not rows(db, "SELECT 1 FROM panel_users WHERE id = %s AND role = 'manager' AND deleted_at IS NULL", (n,)):
        raise Bad('Choose a manager.', 404)
    if not isinstance(b.get('lines'), list) or not 1 <= len(b['lines']) <= 2000:
        raise Bad('Change at least one price first.')
    for x in b['lines']:
        if not isinstance(x, dict):
            raise Bad('One of the prices is not valid.')
        p = rows(db, 'SELECT id, name, max_price FROM profiles WHERE id = %s', (number(x, 'profile_id', 'Profile', 1, 2**31 - 1),))
        if not p:
            raise Bad('This profile was deleted. Reload the page.', 404)
        p, amount = p[0], lambda k, name: None if x.get(k) is None else billing.money(str(number(x, k, name, 0, 99_999_999, whole=False)))
        price, user = amount('price', 'Price'), amount('user_price', 'The price for customers')
        old = rows(db, 'SELECT price FROM manager_prices WHERE manager_id IS NOT DISTINCT FROM %s AND profile_id = %s', (n, p['id']))
        if mine and price != (old[0]['price'] if old else None):
            if n == mine:
                raise Bad('You cannot change the price that you pay. You can change what your customers pay.', 403)
            floor = rows(db, 'SELECT price FROM list_price(%s, %s)', (mine, p['id']))[0]['price']
            if price is not None and price < floor:
                raise Bad(f"You pay {billing.pkr(floor)} for {p['name']}, so their price cannot be lower.")
        if user is not None and p['max_price'] and user > p['max_price']:
            raise Bad(f"{p['name']} can be sold for at most {billing.pkr(p['max_price'])}. An admin can change that in the profile.")
        db.execute('DELETE FROM manager_prices WHERE manager_id IS NOT DISTINCT FROM %s AND profile_id = %s', (n, p['id']))
        if price is not None or user is not None:
            db.execute('INSERT INTO manager_prices VALUES (%s, %s, %s, %s)', (n, p['id'], price, user))
    note(db, me, 'Prices changed', (rows(db, 'SELECT username FROM panel_users WHERE id = %s', (n,))[0]['username'] if n else 'Main office') + f", {len(b['lines'])} profiles"); return {'count': len(b['lines'])}


# ---- help requests ----

@route(GET, 'tickets', 'tickets.view')
def tickets(db, me, q):
    return rows(db, f'SELECT t.id, t.customer_id, c.username, c.full_name, c.phone, t.subject, t.status, t.priority, t.created_at, t.created_by, t.updated_at FROM tickets t JOIN customers c ON c.id = t.customer_id WHERE {OWN} AND (%(user)s::int IS NULL OR t.customer_id = %(user)s) ORDER BY t.id DESC LIMIT 5000', {'team': team(db, me), 'user': int(q['user']) if 'user' in q else None})


@route(GET, 'ticket', 'tickets.view')
def ticket(db, me, q):
    t = [x for x in tickets(db, me, {}) if x['id'] == int(q.get('id', 0))]
    if not t:
        raise Bad('This help request does not exist.', 404)
    return {**t[0], 'notes': rows(db, 'SELECT id, at, who, text FROM ticket_notes WHERE ticket_id = %s ORDER BY id', (t[0]['id'],))}


@route(POST, 'ticket', 'tickets.edit')
def save_ticket(db, me, b):
    """A new request, an answer, or a new state."""
    if not b.get('id'):
        c = names_of(db, me, [number(b, 'customer_id', 'User', 1, 2**31 - 1)])[0]
        if b.get('priority') not in ('High', 'Normal', 'Low'):
            raise Bad('Choose how urgent it is.')
        subject, words = text(b, 'subject', 200, 'About'), text(b, 'text', 4000, 'What happened')
        n = rows(db, 'INSERT INTO tickets (customer_id, subject, priority, created_by) VALUES (%s, %s, %s, %s) RETURNING id', (c['id'], subject, b['priority'], me['username']))[0]['id']
        note(db, me, 'Help request added', f"{c['username']}: {subject}")
    else:
        t = ticket(db, me, {'id': number(b, 'id', 'Request', 1, 2**31 - 1)}); n, words = t['id'], text(b, 'text', 4000)
        status = b.get('status') or 'Answered'
        if status not in ('Open', 'Answered', 'Finished') or status == 'Answered' and not words:
            raise Bad('Write an answer first.')
        db.execute('UPDATE tickets SET status = %s, updated_at = now() WHERE id = %s', (status, n))
        note(db, me, 'Help request ' + {'Open': 'opened again', 'Answered': 'answered', 'Finished': 'finished'}[status], f"{t['username']}: {t['subject']}")
    if words:
        db.execute('INSERT INTO ticket_notes (ticket_id, who, text) VALUES (%s, %s, %s)', (n, me['username'], words))
    return {'id': n}


# ---- more reports ----

@route(GET, 'earnings', 'sales.view')
def earnings(db, me, q):
    """For each manager: what their customers paid, what went to those above, and what is left for them. The main office line is what it sold itself, and "office" is what it gets from everyone."""
    a = {'team': team(db, me), 'boss': boss(me), 'days': max(1, min(int(q.get('days', 30)), 366))}
    return rows(db, f"""SELECT coalesce(a.manager_id, 0) AS id, coalesce(m.username, 'Main office') AS manager, count(*) AS n, sum(a.user_price) AS sold, sum(a.user_price) - sum(CASE WHEN a.manager_id IS NULL THEN 0 ELSE s.keep END) AS office, sum(CASE WHEN a.manager_id IS NULL THEN 0 ELSE s.keep END) AS kept, sum(coalesce(o.keep, 0)) AS mine
        FROM activations a JOIN customers c ON c.id = a.customer_id JOIN shares s ON s.activation_id = a.id AND s.manager_id IS NOT DISTINCT FROM a.manager_id LEFT JOIN shares o ON o.activation_id = a.id AND o.manager_id IS NOT DISTINCT FROM %(boss)s LEFT JOIN panel_users m ON m.id = a.manager_id
        WHERE a.refunded_at IS NULL AND a.at >= current_date - %(days)s + 1 AND {OWN} GROUP BY 1, 2 ORDER BY 4 DESC""", a)


@route(GET, 'home', ANYONE)
def home(db, me, q):
    """The money on Home, and how busy the server is. Profit is what is left for this person's office after everyone else's part."""
    out, can = {'version': VERSION}, me['can']
    if 'sales.view' in can and me['role'] != 'cashier':
        out['profit'] = {f"d{r['n']}": r['total'] for r in rows(db, """SELECT n, coalesce((SELECT sum(s.keep) FROM shares s JOIN activations a ON a.id = s.activation_id WHERE a.refunded_at IS NULL AND a.at >= current_date - n + 1 AND s.manager_id IS NOT DISTINCT FROM %s), 0) AS total FROM unnest(ARRAY[1, 7, 15, 30]) n""", (boss(me),))}
    if me['role'] == 'cashier':
        out['sold'] = rows(db, "SELECT coalesce(sum(user_price) FILTER (WHERE at >= current_date), 0) AS d1, coalesce(sum(user_price) FILTER (WHERE at >= current_date - 6), 0) AS d7, coalesce(sum(user_price), 0) AS d30, count(*) FILTER (WHERE at >= current_date) AS n FROM activations WHERE payer_id = %s AND refunded_at IS NULL AND at >= current_date - 29", (me['id'],))[0]
    if me['role'] == 'admin':
        read = lambda f: open('/proc/' + f).read()
        try:
            mem = {k: int(v) * 1024 for k, v in re.findall(r'(MemTotal|MemAvailable):\s+(\d+)', read('meminfo'))}; disk = shutil.disk_usage('/')
            out['server'] = {'up': int(float(read('uptime').split()[0])), 'load': round(min(100, float(read('loadavg').split()[0]) / (os.cpu_count() or 1) * 100)), 'mem': mem['MemTotal'] - mem['MemAvailable'], 'mem_total': mem['MemTotal'], 'disk': disk.used, 'disk_total': disk.total}
        except (OSError, KeyError, ValueError):
            pass   # the numbers are only for looking
    return out


@route(GET, 'speed-graph', 'users.view')
def speed_graph(db, me, q):
    """The average speed in each few minutes, from what the router reported. Ends where the last reports end, because newer ones are still on their way."""
    a = {'team': team(db, me), 'hours': max(1, min(int(q.get('hours', 6)), 48)), 'name': None}
    if 'id' in q:
        r = rows(db, f'SELECT c.username FROM customers c WHERE c.id = %(id)s AND {OWN}', {'id': int(q['id']), 'team': a['team']})
        if not r:
            raise Bad('This user does not exist.', 404)
        a['name'] = r[0]['username']
    every = int(rows(db, "SELECT value FROM settings WHERE key = 'interim_seconds'")[0]['value'])
    a['step'] = max(60 if a['hours'] <= 2 else 300 if a['hours'] <= 12 else 900, 60)
    points = rows(db, f"""WITH s AS (SELECT extract(epoch FROM at)::float8 AS z, secs, down_bytes, up_bytes FROM speed_samples WHERE at > now() - make_interval(hours => %(hours)s) AND (%(name)s::text IS NULL OR username = %(name)s) AND {OWN_NAME}),
        x AS (SELECT b, sum(down_bytes / secs * part) AS dl, sum(up_bytes / secs * part) AS ul FROM s CROSS JOIN LATERAL generate_series(floor((z - secs) / %(step)s)::bigint, floor(z / %(step)s)::bigint) b CROSS JOIN LATERAL (SELECT greatest(least(z, (b + 1) * %(step)s) - greatest(z - secs, b * %(step)s), 0) AS part) p GROUP BY b)
        SELECT to_timestamp(t * %(step)s) AS at, coalesce(dl * 8 / %(step)s, 0)::bigint AS down, coalesce(ul * 8 / %(step)s, 0)::bigint AS up FROM generate_series(ceil((extract(epoch FROM now()) - %(hours)s * 3600) / %(step)s)::bigint, floor((extract(epoch FROM now()) - {every + 30}) / %(step)s)::bigint - 1) t LEFT JOIN x ON x.b = t ORDER BY t""", a)
    return {'step': a['step'], 'every': every, 'points': points}


@route(GET, 'online-history', 'reports.view')
def online_history(db, me, q):
    """Different users online: in each hour of the last day, or on each day."""
    n = max(1, min(int(q.get('days', 7)), 90)); hours = n == 1
    return rows(db, f'''SELECT t AS at, count(DISTINCT s.username) AS n FROM generate_series({"date_trunc('hour', now()) - interval '23 hours', now(), interval '1 hour'" if hours else "current_date::timestamptz - make_interval(days => %(days)s - 1), current_date::timestamptz, interval '1 day'"}) t
        LEFT JOIN (SELECT username, started_at, coalesce(stopped_at, now()) AS until FROM sessions WHERE coalesce(stopped_at, now()) > now() - make_interval(days => %(days)s + 1) AND {OWN_NAME}) s ON s.started_at < t + interval '1 {'hour' if hours else 'day'}' AND s.until >= t GROUP BY t ORDER BY t''', {'team': team(db, me), 'days': n})


@route(GET, 'check-users', 'reports.view')
def check_users(db, me, q):
    """Users who may need a look, with the reason in words."""
    return rows(db, f'''SELECT row_number() OVER (ORDER BY why, username) AS id, x.*, (SELECT u.id FROM customers u WHERE u.username = x.username) AS customer_id FROM (
        SELECT username, 'Wrong login again and again' AS why, count(*) || ' refused tries in 24 hours: ' || max(reason) AS detail FROM auth_log WHERE NOT accepted AND at > now() - interval '1 day' AND {OWN_NAME} GROUP BY username HAVING count(*) >= 20
        UNION ALL SELECT s.username, 'Same device as another user', s.mac || ' also used by ' || string_agg(DISTINCT o.username, ', ') FROM (SELECT DISTINCT username, mac FROM sessions WHERE updated_at > now() - interval '7 days' AND mac IS NOT NULL) s JOIN (SELECT DISTINCT username, mac FROM sessions WHERE updated_at > now() - interval '7 days') o ON o.mac = s.mac AND o.username <> s.username WHERE {OWN_NAME.replace('username IN', 's.username IN')} GROUP BY s.username, s.mac
        UNION ALL SELECT username, 'Connects too often', count(*) || ' connections in 24 hours' FROM sessions WHERE started_at > now() - interval '1 day' AND {OWN_NAME} GROUP BY username HAVING count(*) >= 20
        UNION ALL SELECT o.username, 'Online, but should not be', n.mode FROM (SELECT DISTINCT username FROM online WHERE {OWN_NAME}) o CROSS JOIN LATERAL plan_now(o.username) n WHERE NOT n.allowed) x LIMIT 2000''', {'team': team(db, me)})


# ---- offices, address groups and backups ----

@route(POST, 'site', 'settings.edit')
def save_site(db, me, b):
    n = b.get('id') and number(b, 'id', 'Office', 1, 2**31 - 1)
    if b.get('delete') is True:
        if rows(db, 'SELECT 1 FROM customers WHERE site_id = %(i)s UNION ALL SELECT 1 FROM panel_users WHERE site_id = %(i)s UNION ALL SELECT 1 FROM profiles WHERE site_id = %(i)s LIMIT 1', {'i': n}):
            raise Bad('Some users, staff or profiles still belong to this office. Move them first.')
        db.execute('DELETE FROM sites WHERE id = %s', (n,)); note(db, me, 'Office deleted', str(b.get('name') or n)); return {}
    name = text(b, 'name', 100, 'Name')
    db.execute(*(('UPDATE sites SET name = %s WHERE id = %s', (name, n)) if n else ('INSERT INTO sites (name) VALUES (%s)', (name,))))
    note(db, me, 'Office saved', name); return {}


@route(POST, 'pool', 'settings.edit')
def save_pool(db, me, b):
    n = b.get('id') and number(b, 'id', 'Address group', 1, 2**31 - 1); old = rows(db, 'SELECT name FROM ip_pools WHERE id = %s', (n,)) if n else []
    if n and not old:
        raise Bad('This address group was deleted. Reload the page.', 404)
    if b.get('delete') is True:
        if rows(db, "SELECT 1 FROM profiles WHERE pool_mode = 'server' AND pool = %s", (old[0]['name'],)):
            raise Bad('A profile still uses this address group. Change the profile first.')
        db.execute('DELETE FROM ip_pools WHERE id = %s', (n,)); note(db, me, 'Address group deleted', old[0]['name']); return {}
    name = text(b, 'name', 100, 'Name')
    try:
        a, z = ipaddress.IPv4Address(text(b, 'first_ip', 40) or ''), ipaddress.IPv4Address(text(b, 'last_ip', 40) or '')
    except ValueError:
        raise Bad('The addresses are not right. Write them like 100.64.0.10.')
    if not 0 <= int(z) - int(a) <= 65535:
        raise Bad('The last address must come after the first one, with at most 65,536 addresses.')
    if rows(db, 'SELECT 1 FROM ip_pools WHERE id IS DISTINCT FROM %s AND first_ip <= %s AND last_ip >= %s', (n, str(z), str(a))):
        raise Bad('Some of these addresses are already in another address group.')
    if n:
        db.execute('UPDATE ip_pools SET name = %s, first_ip = %s, last_ip = %s WHERE id = %s', (name, str(a), str(z), n)); db.execute("UPDATE profiles SET pool = %s WHERE pool_mode = 'server' AND pool = %s", (name, old[0]['name']))
    else:
        db.execute('INSERT INTO ip_pools (name, first_ip, last_ip) VALUES (%s, %s, %s)', (name, str(a), str(z)))
    note(db, me, 'Address group saved', name); return {}


@route(GET, 'backups', 'settings.edit')
def backups(db, me, q):
    try:
        ready = os.stat(DOWNLOADS + '/backup.dump')
    except OSError:
        ready = None
    return {'ready': {'at': round(ready.st_mtime * 1000), 'bytes': ready.st_size} if ready else None, 'wanted': rows(db, "SELECT value FROM settings WHERE key = 'backup_wanted'")[0]['value'] != '', 'list': rows(db, 'SELECT row_number() OVER (ORDER BY at) AS id, name, bytes, at FROM backups ORDER BY at DESC')}


@route(POST, 'backup', 'settings.edit')
def want_backup(db, me, b):
    if b.get('download') is True and me['role'] != 'admin':
        raise Bad('Only an admin can download a backup, because it holds everything.', 403)
    db.execute("UPDATE settings SET value = %s WHERE key = 'backup_wanted'", ('download' if b.get('download') is True else '1',)); note(db, me, 'Backup asked for', 'to download' if b.get('download') is True else ''); return {}


class File(bytes):
    """Something to save on the person's computer instead of an answer for the page."""


@route(GET, 'backup-file', 'settings.edit')
def backup_file(db, me, q):
    if me['role'] != 'admin' or me['seen_by']:
        raise Bad('Only an admin can download a backup, because it holds everything.', 403)
    try:
        with open(DOWNLOADS + '/backup.dump', 'rb') as f:
            out = File(f.read())
    except OSError:
        raise Bad('This backup is not ready any more. Press “Backup to download” again.', 404)
    out.name = f'super-radius-backup-{dt.date.today()}.dump'; note(db, me, 'Backup downloaded', ''); return out


# ---- many users in and out ----

def admin_only(me):
    if me['role'] != 'admin' or me['seen_by']:
        raise Bad('Only an admin can do this.', 403)


@route(GET, 'export-users', 'users.view')
def export_users(db, me, q):
    admin_only(me); secret = q.get('passwords') == '1'
    note(db, me, 'Users saved as a file', 'with passwords' if secret else 'without passwords')
    return rows(db, f"""SELECT c.username, {'c.password,' if secret else ''} p.name AS profile, to_char(c.expires_at, 'YYYY-MM-DD HH24:MI:SS') AS expiration, m.username AS manager, c.enabled, c.full_name, c.phone, c.address, c.city, c.email, c.national_id, c.company, c.contract_id, host(c.static_ip) AS static_ip, c.max_sessions, c.notes
        FROM customers c JOIN profiles p ON p.id = c.profile_id LEFT JOIN panel_users m ON m.id = c.manager_id WHERE c.deleted_at IS NULL ORDER BY c.username""")


@route(POST, 'import-users', 'users.add')
def import_users(db, me, b):
    """Reads an Excel or CSV file. Without "save" it only says what would happen."""
    admin_only(me); said, save = [], b.get('save') is True
    try:
        raw = base64.b64decode(b.get('file') or '', validate=True); assert raw
    except (ValueError, AssertionError, TypeError):
        raise Bad('Choose an Excel or CSV file first.')
    end = None
    if b.get('expires'):
        try:
            end = dt.datetime.fromisoformat(str(b['expires']))
        except ValueError:
            raise Bad('The new end date is not valid.')
    a = argparse.Namespace(map=None, create=b.get('create') is True, no_passwords=b.get('no_passwords') is True, date_format=None, ask=False, apply=save, skip_bad=True, expires=end, say=lambda *x: said.append(' '.join(map(str, x))))
    with tempfile.NamedTemporaryFile() as f, db.connection.cursor(cursor_factory=psycopg2.extras.DictCursor) as c:
        f.write(raw); f.flush(); a.file = f.name; c.execute('SAVEPOINT before')
        try:
            n = import_csv(c, a)
        except (Stop, ValueError, KeyError, IndexError, UnicodeDecodeError) as e:
            raise Bad(str(e) if isinstance(e, Stop) else 'This file could not be read. Save it as .xlsx or .csv and try again.')
        if not save:
            c.execute('ROLLBACK TO before')
    if save:
        note(db, me, 'Users added from a file', f'{n} users')
    return {'count': n, 'said': said}


@route(POST, 'unpay', 'bills.cancel')
def unpay(db, me, b):
    done = rows(db, f"UPDATE invoices i SET paid_at = NULL, paid_by = NULL, method = NULL, account_id = NULL, reference = NULL, checked_at = NULL, checked_by = NULL FROM customers c WHERE c.id = i.customer_id AND i.id = ANY(%(ids)s) AND i.paid_at IS NOT NULL AND i.cancelled_at IS NULL AND i.method <> 'Points' AND {OWN} RETURNING i.number", {'ids': ids(b), 'team': team(db, me)})
    if not done:
        raise Bad('These bills are not marked as paid. Choose a paid bill.')
    note(db, me, 'Payment taken back', ', '.join(d['number'] for d in done)); return {'count': len(done)}


@route(POST, 'settings', 'settings.edit')
def save_settings(db, me, b):
    rate = text(b, 'expired_rate', 100, 'Speed for expired users')
    if not re.fullmatch(r'\d+[kM]?/\d+[kM]?', rate):
        raise Bad('Write the speed as upload/download, for example 256k/256k.')
    after = number({'expired_profile': 0, **b}, 'expired_profile', 'Profile after the end', 0, 2**31 - 1)
    if after and not rows(db, 'SELECT 1 FROM profiles WHERE id = %s', (after,)):
        raise Bad('This profile was deleted. Choose another one.')
    new = {'expired_profile': str(after or ''), 'interim_seconds': str(number(b, 'interim_minutes', 'Usage report', 1, 60) * 60), 'expired_pool': text(b, 'expired_pool', 100) or '', 'expired_rate': rate}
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


# ---- WhatsApp. This part only reads and writes the database. lib/whatsapp.py does the talking. ----

@route(GET, 'whatsapp', 'settings.edit')
def whatsapp(db, me, q):
    """The settings and the texts."""
    admin_only(me)
    w = rows(db, "SELECT enabled, contact, days, on_renew, commands, from_hour, to_hour, min_secs, max_secs, per_day, logo, paid_shown, manager_phone, testing, array_to_string(test_phones, ', ') AS test_phones FROM whatsapp")[0]
    n = rows(db, "SELECT count(*) AS users, count(*) FILTER (WHERE wa_number(phone) IS NULL) AS no_number, count(*) FILTER (WHERE wa_off) AS off, count(*) FILTER (WHERE NOT wa_ours(c)) AS other FROM customers c WHERE deleted_at IS NULL")[0]
    return {**w, **n, 'texts': rows(db, "SELECT kind, body FROM wa_texts ORDER BY array_position(ARRAY['soon', 'ended', 'renewed'], kind)"),
            'staff': rows(db, 'SELECT id, username, whatsapp FROM panel_users WHERE whatsapp IS NOT NULL AND deleted_at IS NULL AND enabled ORDER BY username')}


@route(POST, 'whatsapp', 'settings.edit')
def save_whatsapp(db, me, b):
    admin_only(me); rows(db, 'SELECT 1 FROM whatsapp FOR UPDATE')
    v = dict(contact=text(b, 'contact', 60), days=b.get('days'), on_renew=b.get('on_renew') is True, commands=b.get('commands') is True, enabled=b.get('enabled') is True, from_hour=number(b, 'from_hour', 'From', 0, 23), to_hour=number(b, 'to_hour', 'Until', 1, 24), min_secs=number(b, 'min_secs', 'Shortest wait', 10, 3600), max_secs=number(b, 'max_secs', 'Longest wait', 10, 7200), per_day=number(b, 'per_day', 'Most reminders a day', 1, 1000), logo=b.get('logo') is True, paid_shown=b.get('paid_shown') is True, manager_phone=b.get('manager_phone') is True, testing=b.get('testing') is True, test_phones=[])
    for x in re.split(r'[,;\n]+', text(b, 'test_phones', 1000) or ''):
        n = x.strip() and rows(db, 'SELECT wa_number(%s) AS n', (x,))[0]['n']
        if x.strip() and not n:
            raise Bad(f'{x.strip()} is not a right mobile number. Write it like 0300 1234567.')
        v['test_phones'] += [n] if n else []
    if not isinstance(v['days'], list) or not all(type(d) is int and d in (0, 1, 3, 5) for d in v['days']):
        raise Bad('Choose when to send reminders.')
    if v['from_hour'] >= v['to_hour']:
        raise Bad('The last hour must be later than the first hour.')
    if v['min_secs'] >= v['max_secs']:
        raise Bad('The longest wait must be longer than the shortest wait.')
    most = (v['to_hour'] - v['from_hour']) * 3600 // (v['min_secs'] + 10)
    if v['per_day'] > most:
        raise Bad(f'In these hours one number can send at most {most} reminders. Choose fewer reminders, more hours or a shorter wait.')
    db.execute('UPDATE whatsapp SET ' + ', '.join(f'{k} = %s' for k in v), list(v.values()))
    db.execute('UPDATE wa_numbers SET slow_at = least(slow_at, now() + make_interval(secs => %s))', (v['max_secs'],))   # a shorter wait counts at once
    note(db, me, 'WhatsApp settings saved', 'on' if v['enabled'] else 'off'); return {}


WA_WORDS = {'name': 'the name', 'username': 'the username', 'profile': 'the profile', 'date': 'the end date', 'number': 'the number they can call'}


@route(POST, 'whatsapp-text', 'settings.edit')
def save_wa_text(db, me, b):
    admin_only(me); body = text(b, 'body', 900, 'Text')
    if b.get('kind') not in ('soon', 'ended', 'renewed'):
        raise Bad('Choose which text to change.')
    if set(re.findall(r'\{(.*?)\}', body)) - set(WA_WORDS) or body.count('{') != body.count('}') or '{{' in body:
        raise Bad('In { } you can use only these words: ' + ', '.join(WA_WORDS) + '.')
    db.execute('UPDATE wa_texts SET body = %s WHERE kind = %s', (body, b['kind'])); note(db, me, 'WhatsApp text changed', b['kind']); return {}


@route(POST, 'wa-test', 'settings.edit')
def wa_test(db, me, b):
    """Sends one of the texts, with a made-up user in it, to any number. It goes out at once."""
    from whatsapp import fill   # here, because whatsapp.py itself uses this file
    admin_only(me); phone = rows(db, 'SELECT wa_number(%s) AS n', (text(b, 'phone', 40, 'Phone number'),))[0]['n']
    if not phone:
        raise Bad('This is not a right mobile number. Write it like 0300 1234567.')
    n = rows(db, "SELECT id, phone FROM wa_numbers WHERE id = %s AND status = 'on'", (number(b, 'number', 'Linked number', 1, 2**31 - 1),)); t = rows(db, 'SELECT body FROM wa_texts WHERE kind = %s', (str(b.get('kind')),))
    if not n:
        raise Bad('This number is not connected now. Look under Numbers.')
    if not t:
        raise Bad('Choose which text to send.')
    w = rows(db, "SELECT coalesce(contact, '') AS number, to_char(now() + interval '3 days', 'FMDD FMMonth YYYY') AS date FROM whatsapp")[0]
    db.execute("INSERT INTO wa_out (key, phone, kind, words, who, number_id) VALUES ('t-' || gen_random_uuid(), %s, 'answer', %s, %s, %s) RETURNING id", (phone, json.dumps({'text': fill(t[0]['body'], {**w, 'name': 'Amir', 'username': 'amir', 'profile': '10 Mbps'}), 'logo': True}), me['username'], n[0]['id'])); return {'id': db.fetchone()['id']}


@route(GET, 'wa-test', 'settings.edit')
def wa_test_state(db, me, q):
    """What became of a test message."""
    admin_only(me); return (rows(db, "SELECT CASE status WHEN 'sending' THEN 'waiting' ELSE status END AS status, error FROM wa_out WHERE id = %s", (int(q['id']),)) or [{'status': 'failed', 'error': 'This message is gone.'}])[0]


def may_link(me):
    """Linking a number gives our server the keys to it, so only managers do that, each for their own number, and an admin for everyone."""
    return not me['seen_by'] and me['role'] in ('admin', 'manager')


@route(GET, 'wa-numbers', 'users.renew')
def wa_numbers(db, me, q):
    """The linked numbers. A code is shown only to the people who may link that number."""
    t = team(db, me); link = may_link(me)
    found = rows(db, """SELECT n.id, n.account_id, u.username AS owner, u.role = 'admin' AS main, n.status, n.phone, n.name, n.error, n.qr, n.letters, n.by_phone, n.linked_at, CASE WHEN n.limit_until > now() THEN n.limit_until END AS limit_until,
          (SELECT count(*) FROM wa_out o WHERE o.number_id = n.id AND o.status IN ('sent', 'delivered', 'read') AND o.kind <> 'answer' AND o.at::date = current_date) AS today
        FROM wa_numbers n JOIN panel_users u ON u.id = n.account_id WHERE %(t)s::int[] IS NULL OR n.account_id = ANY(%(t)s::int[]) ORDER BY n.id""", {'t': t})
    for n in found:
        n['mine'] = link and (me['role'] == 'admin' or n['account_id'] == me['id'])
        if not n['mine']:
            n['qr'] = n['letters'] = n['by_phone'] = None
    w = rows(db, "SELECT enabled, error, seen_at IS NOT NULL AND seen_at > now() - interval '3 minutes' AS running, testing, (SELECT count(*) FROM wa_out o LEFT JOIN customers c ON c.id = o.customer_id WHERE o.status = 'waiting' AND o.kind <> 'answer' AND (%(t)s::int[] IS NULL OR c.manager_id = ANY(%(t)s::int[]))) AS waiting FROM whatsapp", {'t': t})[0]
    return {**w, 'numbers': found, 'can_link': link, 'owners': rows(db, "SELECT id, username FROM panel_users WHERE deleted_at IS NULL AND enabled AND role = 'manager' ORDER BY username") if link and me['role'] == 'admin' else []}


@route(POST, 'wa-number', 'users.renew')
def wa_number(db, me, b):
    """Adds a number, asks for a new code, or removes it. The number itself is not known before its phone has scanned the code."""
    if not may_link(me):
        raise Bad('Only a manager or an admin can do this.', 403)
    phone = None
    if b.get('do') != 'remove' and text(b, 'phone', 40):
        phone = rows(db, 'SELECT wa_number(%s) AS n', (b['phone'],))[0]['n']
        if not phone:
            raise Bad('This is not a right mobile number. Write it like 0300 1234567.')
    if b.get('do') == 'add':
        who = number(b, 'account_id', 'Manager', 1, 2**31 - 1) if me['role'] == 'admin' and b.get('account_id') else me['id']
        if not rows(db, "SELECT 1 FROM panel_users WHERE id = %s AND deleted_at IS NULL AND role IN ('admin', 'manager')", (who,)):
            raise Bad('This manager does not exist.', 404)
        if rows(db, 'SELECT count(*) AS n FROM wa_numbers')[0]['n'] >= 20:
            raise Bad('There are already 20 numbers. Remove one first.')
        if rows(db, "SELECT 1 FROM wa_numbers WHERE account_id = %s AND phone IS NULL", (who,)):
            raise Bad('There is already a number that waits for its code. Finish that one first, or remove it.')
        return {'id': rows(db, 'INSERT INTO wa_numbers (account_id, by_phone) VALUES (%s, %s) RETURNING id', (who, phone))[0]['id']}
    n = rows(db, 'SELECT * FROM wa_numbers WHERE id = %s AND (%s OR account_id = %s) FOR UPDATE', (number(b, 'id', 'Number', 1, 2**31 - 1), me['role'] == 'admin', me['id']))
    if not n:
        raise Bad('This number does not exist any more.', 404)
    if b.get('do') == 'remove':
        db.execute('DELETE FROM wa_numbers WHERE id = %s', (n[0]['id'],)); note(db, me, 'WhatsApp number removed', '+' + n[0]['phone'] if n[0]['phone'] else 'not linked yet'); return {}
    if b.get('do') != 'code':
        raise Bad('Choose what to do.')
    if n[0]['status'] in ('on', 'off'):
        raise Bad('This number is linked already.')
    db.execute("UPDATE wa_numbers SET status = 'new', qr = NULL, letters = NULL, error = NULL, by_phone = %s WHERE id = %s", (phone, n[0]['id'])); return {'id': n[0]['id']}


@route(GET, 'messages', 'users.view')
def messages(db, me, q):
    """What was sent and what came in. Numbers that belong to nobody, and commands, are for the main office."""
    t = {'team': team(db, me), 'user': int(q['user']) if 'user' in q else None}
    return {'out': rows(db, f"SELECT o.id, o.at, o.kind, o.phone, o.words, CASE o.status WHEN 'sending' THEN 'waiting' ELSE o.status END AS status, o.error, o.who, o.customer_id, c.username, n.phone AS by FROM wa_out o LEFT JOIN customers c ON c.id = o.customer_id LEFT JOIN wa_numbers n ON n.id = o.number_id WHERE (o.kind <> 'answer' OR %(user)s::int IS NULL AND %(team)s::int[] IS NULL) AND (o.customer_id IS NULL AND %(team)s::int[] IS NULL OR {OWN}) AND (%(user)s::int IS NULL OR o.customer_id = %(user)s) ORDER BY o.id DESC LIMIT 3000", t),
            'in': rows(db, f"SELECT row_number() OVER (ORDER BY i.at, i.id) AS id, i.at, i.phone, i.body, i.who, i.answer, i.customer_id, c.username FROM wa_in i LEFT JOIN customers c ON c.id = i.customer_id WHERE (i.customer_id IS NULL AND %(team)s::int[] IS NULL OR {OWN}) AND (%(user)s::int IS NULL OR i.customer_id = %(user)s) ORDER BY i.at DESC LIMIT 3000", t)}


@route(POST, 'remind', 'users.renew')
def remind(db, me, b):
    """Sends a reminder now. Each person gets at most one such message a day."""
    found = names_of(db, me, ids(b))
    if not rows(db, "SELECT 1 FROM whatsapp WHERE enabled AND EXISTS (SELECT 1 FROM wa_numbers WHERE status IN ('on', 'off'))"):
        raise Bad('Our server does not send messages yet. The main admin can switch that on under WhatsApp, Settings, after a number is linked.')
    sent, why = 0, {}
    for f in found:
        c = rows(db, "SELECT wa_off, wa_number(phone) IS NULL AS no_number, ((SELECT testing FROM whatsapp) OR wa_ours(c)) AS ours, (SELECT testing AND NOT coalesce(wa_number(c.phone) = ANY(test_phones), false) FROM whatsapp) AS tests, expires_at IS NULL AS never, expires_at <= now() AS over, current_date AS today FROM customers c WHERE id = %s", (f['id'],))[0]
        skip = 'their profile never ends' if c['never'] else 'they are turned off' if not f['enabled'] else 'the phone number is missing or wrong' if c['no_number'] else 'they asked for no messages' if c['wa_off'] else 'they are not on our server yet' if not c['ours'] else 'WhatsApp is in test mode and their number is not on the test list' if c['tests'] else None
        if not skip and not rows(db, 'SELECT wa_queue(%s, %s, %s, %s) AS id', (f['id'], 'ended' if c['over'] else 'soon', f"now-{f['id']}-{c['today']}", me['username']))[0]['id']:
            skip = 'they got one today'
        if skip:
            why[skip] = why.get(skip, 0) + 1
        else:
            sent += 1
    if sent:
        note(db, me, 'WhatsApp reminder', summary(found) if sent == len(found) else f'{sent} users')
    return {'count': sent, 'warning': '. '.join(f'{n} not sent, because {w}' for w, n in why.items()) or None}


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
    found = rows(db, 'SELECT id, username, password_hash, enabled FROM panel_users WHERE (username = %s OR email = %s) AND deleted_at IS NULL', (name, name))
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
        AND s.seen_at > now() - interval '{IDLE}' AND s.created_at > now() - interval '{LONGEST}' RETURNING u.id, u.username, u.role, s.see_as''', (sha(token),))
    if not r:
        return None
    other = r[0]['role'] == 'admin' and r[0]['see_as'] and rows(db, ACCOUNT + ' WHERE u.id = %s AND u.deleted_at IS NULL', (r[0]['see_as'],))
    me = other[0] if other else rows(db, ACCOUNT + ' WHERE u.id = %s', (r[0]['id'],))[0]
    return {**me, 'must_change': me['must_change'] and not other, 'can': perms_of(me), 'token': sha(token), 'ip': ip, 'seen_by': r[0]['username'] if other else None}


def see_as(db, me, b):
    """An admin looks at the app the way someone else sees it. Nothing can be changed meanwhile. An empty id goes back."""
    n = b.get('id') and number(b, 'id', 'Account', 1, 2**31 - 1) or None
    if n:
        if me['role'] != 'admin' or me['seen_by']:
            raise Bad('Only an admin can do this.', 403)
        m = rows(db, "SELECT username FROM panel_users WHERE id = %s AND role <> 'admin' AND deleted_at IS NULL", (n,))
        if not m:
            raise Bad('Choose a manager or another staff login that is not an admin.')
        note(db, me, 'Looked at the app as', m[0]['username'])
    db.execute('UPDATE panel_sessions SET see_as = %s WHERE token_hash = %s', (n, me['token'])); return {}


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
        if not size.isdigit() or int(size) > LARGE.get(self.path[5:], 200_000):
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
                if table is POST and name == 'see-as':
                    return self.after(db, 200, see_as(c, me, args))
                if table is POST and me['seen_by']:
                    raise Bad(f"You are only looking as {me['username']}. Go back to your own account to change something.", 403)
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
                if isinstance(out, File):
                    db.commit()
                    return self.reply(200, out, 'application/octet-stream', [('Content-Disposition', f'attachment; filename="{out.name}"'), ('Cache-Control', 'no-store')])
                self.after(db, 200, out)
        except (billing.Refused, Stop) as e:
            self.reply(400, {'error': str(e)})
        except Bad as e:
            self.reply(e.status, {'error': str(e)})
        except psycopg2.errors.UniqueViolation:
            self.reply(409, {'error': 'That name, email or WhatsApp number is already in use. Choose another one.'})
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
