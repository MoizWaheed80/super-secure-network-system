"""Checks every part of a profile, and what each kind of staff login may do. It erases customers, so test install only (router 127.0.0.2)."""
import datetime as dt, hashlib, socket, struct, subprocess, threading, uuid
from client import *
G, M = 2**30, 2**20
psql("TRUNCATE journal, activations, invoices, customers, panel_tries, panel_log, sessions, usage_daily CASCADE; DELETE FROM panel_users WHERE username NOT IN ('moiz', 'looker'); DELETE FROM profile_rules; UPDATE profiles SET next_profile_id = NULL; DELETE FROM profiles; DELETE FROM roles WHERE key IS NULL; UPDATE settings SET value = '' WHERE key = 'expired_pool'")
sh = lambda *x: subprocess.run(['superradius', *x], capture_output=True, text=True).stdout
a = P('moiz', 'correct horse 1'); role = {r['name']: r['id'] for r in a.get('data')['roles']}
def prof(name, **k):
    st, r = a.post('profile', **{**PROFILE, 'name': name, **k}); return r['id'] if st == 200 else r['error']
def change(i, **k): p = [p for p in a.get('data')['profiles'] if p['id'] == i][0]; return a.post('profile', **{**PROFILE, 'id': i, 'name': p['name'], **k})
def user(who, name, p, **k): return who.post('user', **{**dict(username=name, password='x1', profile_id=p, max_sessions=1, enabled=True, manager_id=0), **k})
def renew(who, i, **k): return who.post('renew', **{**dict(ids=[i], key=str(uuid.uuid4()), paid=True, method='Cash'), **k})
def row(name): return [u for u in a.get('data')['users'] if u['username'] == name][0]
def uid(name): return row(name)['id']
def told(name):
    """What the router would hear at a login now."""
    return sh('test', name)
def used(name, down=0, up=0, secs=0, day=0): psql(f"UPDATE customers SET used_down={down}, used_up={up}, used_secs={secs} WHERE username='{name}'; INSERT INTO usage_daily VALUES ('{name}', current_date, 0, {day}, {secs}) ON CONFLICT (username, day) DO UPDATE SET down_bytes={day}, seconds={secs}")
local = lambda ms: dt.datetime.fromtimestamp(ms / 1000, dt.timezone(dt.timedelta(hours=5)))

# --- speed, boost, priority, router options ---
base = prof('Base', price=1000); user(a, 'ben', base, expires='2099-01-01T00:00:00Z'); t = told('ben')
check('plain profile: only speed and address group', 'Rate-Limit = "10000k/10000k"' in t and 'Framed-Pool = "p"' in t and 'Address-List' not in t, t)
b1 = dict(burst_on=True, burst_down=20000, burst_up=15000, burst_at_down=8000, burst_at_up=6000, burst_secs_down=10, burst_secs_up=9)
change(base, price=1000, down_kbps=10000, up_kbps=5000, **b1, priority=3, address_list='vip', qos_in='gold-in', qos_out='gold-out'); t = told('ben')
check('boost and priority in MikroTik order, upload first', 'Rate-Limit = "5000k/10000k 15000k/20000k 6000k/8000k 9/10 3"' in t, t)
check('address list and Cisco rules are sent', 'Address-List = "vip"' in t and 'ip:sub-qos-policy-in=gold-in' in t and 'ip:sub-qos-policy-out=gold-out' in t, t)
check('a boost slower than the normal speed is refused', change(base, **{**b1, 'burst_down': 5000})[0] == 400); change(base, price=1000)
a.post('attribute', profile_id=base, attribute='Filter-Id', value='hotel "x"', enabled=True); a.post('attribute', profile_id=base, attribute='Idle-Timeout', value='600', enabled=True); a.post('attribute', profile_id=base, attribute='Framed-Route', value='10.1.0.0/24', enabled=False); t = told('ben')
check('added login settings are sent, and one that is off is not', 'Filter-Id = "hotel' in t and 'Idle-Timeout = 600' in t and 'Framed-Route' not in t and 'ACCEPTED' in t, t)
check('login settings that do not fit or could break logins are refused', {a.post('attribute', profile_id=base, attribute=k, value=v, enabled=True)[0] for k, v in (('Idle-Timeout', 'soon'), ('User-Password', 'x'), ('Mikrotik-Rate-Limit', '1M'), ('Filter-Id', '%{sql:x}'), ('Framed-IP-Netmask', '300.1.1.1'))} == {400})

# --- data and online hours for the period ---
quota = prof('Quota', price=500, limit_total=2, limit_secs=10); user(a, 'q', quota, expires='2099-01-01T00:00:00Z')
used('q', G, G - 1); ok1 = 'ACCEPTED' in told('q'); used('q', G, G); t = told('q')
check('total data: works until the last byte, then the login says why', ok1 and 'REFUSED. Reason: data used up' in t and row('q')['mode'] == 'data used up', t)
old = row('q')['expiration']; renew(a, uid('q')); check('renewing gives the data back and keeps the days', row('q')['used_down'] == 0 and row('q')['expiration'] > old and 'ACCEPTED' in told('q'))
used('q', secs=35000); t = told('q'); check('online hours: the connection ends when they are used', 'Session-Timeout = 1000' in t, t)
used('q', secs=36000); check('online hours used up', 'online time used up' in told('q'))
for k, col in (('limit_down', 'down'), ('limit_up', 'up')):
    change(quota, **{k: 1}); used('q', **{col: G}); no = 'data used up' in told('q'); used('q', **{'up' if col == 'down' else 'down': 5 * G}); check(f'{k} counts only its own direction', no and 'ACCEPTED' in told('q'))
change(quota, price=500, limit_total=2, carry=True); used('q', G // 2); renew(a, uid('q')); check('unused data moves on when the profile says so', row('q')['extra_bytes'] == 1.5 * G, row('q')['extra_bytes'])
used('q', 3 * G); ok1 = 'ACCEPTED' in told('q'); used('q', 3.5 * G); check('the moved data can be used too', ok1 and 'data used up' in told('q'))
r = a.get('renewals')[0]; used('q', G); a.post('refund', id=r['id']); q = row('q'); check('giving money back also puts the used data back', q['used_down'] == 1.5 * G and q['extra_bytes'] == 0, q)
psql("INSERT INTO sessions (session_key,session_id,username,nas,started_at,updated_at) VALUES ('k1','k1','q','127.0.0.2',now(),now())"); used('q')
for _ in 1, 2: psql(f"SELECT accounting('Interim-Update','k1','k1','q','127.0.0.2','','','','','300','0','{M}','2','{5 * M}','','0x7375706572726164697573')")
q = row('q'); check('use is counted from the router reports, a repeated report only once, above 4 GB too', (q['used_down'], q['used_up'], q['used_secs'], q['today_secs']) == (2 * 2**32 + 5 * M, M, 300, 300), q); psql('DELETE FROM sessions')

# --- daily limits ---
daily = prof('Daily', daily_total=100, daily_then='slow', slow_down_kbps=1000, slow_up_kbps=500); user(a, 'd', daily, expires='2099-01-01T00:00:00Z')
used('d', day=100 * M - 1); f = 'Rate-Limit = "10000k/10000k"' in told('d'); used('d', day=100 * M); t = told('d'); check('daily limit: full speed below it, slow speed at it', f and 'Rate-Limit = "500k/1000k"' in t, t)
psql("UPDATE usage_daily SET day = current_date - 1 WHERE username = 'd'"); check('the next day is fast again', 'Rate-Limit = "10000k/10000k"' in told('d'))
change(daily, daily_secs=60); used('d', secs=3000); t = told('d'); ok1 = 'Session-Timeout = 600' in t; used('d', secs=3600); check('daily minutes: ends in time, then stops until midnight', ok1 and 'daily limit reached' in told('d'), t)
check('slow without a slow speed is refused', change(daily, daily_total=5, daily_then='slow')[0] == 400)

# --- speed rules ---
rules = prof('Rules'); user(a, 'r', rules, expires='2099-01-01T00:00:00Z'); now = dt.datetime.fromisoformat(psql('SELECT localtimestamp(0)')); dow = (now.weekday() + 1) % 7; hm = lambda m: (now + dt.timedelta(minutes=m)).strftime('%H:%M')
def rule(**k): return a.post('rule', **{**dict(profile_id=rules, name='x', from_time='00:00', to_time='00:00', days=[0, 1, 2, 3, 4, 5, 6], used_mb=0, target='speed', down_kbps=3000, up_kbps=2000), **k})
clear = lambda: psql('DELETE FROM profile_rules')
def fits(**k): clear(); rule(**k); return 'Rate-Limit = "2000k/3000k"' in told('r')
check('speed rule: all day', fits()); near = 5 < now.hour * 60 + now.minute < 1430
yesterday, other = (dow + 6) % 7, [d for d in range(7) if d != dow]
if near: check('speed rule: only inside its hours', fits(from_time=hm(-3), to_time=hm(3)) and not fits(from_time=hm(2), to_time=hm(4)) and not fits(from_time=hm(-4), to_time=hm(0)))
check('speed rule: only on its days', not fits(days=other) and fits(days=[dow]))
if near: check('speed rule past midnight: belongs to the day it started', fits(from_time=hm(4), to_time=hm(3), days=[yesterday]) and not fits(from_time=hm(4), to_time=hm(3), days=[dow]) and fits(from_time=hm(-3), to_time=hm(-4), days=[dow]))
used('r', day=50 * M); check('speed rule: only after its use today', not fits(used_mb=51) and fits(used_mb=50))
clear(); rule(used_mb=10); rule(used_mb=40, down_kbps=1000, up_kbps=1000); rule(used_mb=20, down_kbps=2000); check('of two rules that fit, the one with more use wins', 'Rate-Limit = "1000k/1000k"' in told('r'))
clear(); rule(target='pool', pool='night'); ok1 = 'Framed-Pool = "night"' in told('r'); clear(); rule(target='stop'); check('a rule can change the address group or stop the internet', ok1 and 'stopped by a speed rule' in told('r')); clear()
check('a rule needs a day, a speed and a group', {rule(days=[])[0], rule(down_kbps=0)[0], rule(target='pool')[0], rule(from_time='25:00')[0]} == {400})

# --- what happens at the end ---
ends = prof('Ends'); slow = prof('Slow', down_kbps=600, up_kbps=300, pool='slow-pool', kind='Expired'); user(a, 'e', ends, expires='2020-01-01T00:00:00Z')
no = 'REFUSED. Reason: expired' in told('e'); change(ends, next_profile_id=slow); t = told('e'); check('after the end: refused, or moved to another profile', no and 'Rate-Limit = "300k/600k"' in t and 'Framed-Pool = "slow-pool"' in t and 'Session-Timeout' not in t, t)
change(ends, expired_pool='FUP Pool'); t = told('e'); check('after the end: own address group at the speed for ended users', 'Framed-Pool = "FUP Pool"' in t and '256k/256k' in t, t); change(ends)
check('a profile for ended users cannot be sold', renew(a, uid('e'), profile_id=slow)[0] == 400 and user(a, 'nope', slow)[0] == 400)
psql("UPDATE customers SET expires_at = now() - interval '1 day' WHERE username='e'"); change(ends, grace_days=3); t = told('e'); check('extra days: still full speed, until they are over', '10000k/10000k' in t and 1 <= int(t.split('Session-Timeout = ')[1].split()[0]) <= 2 * 86400, t)
was = row('e')['expiration']; renew(a, uid('e')); got = local(row('e')['expiration']); w = local(was); check('a renewal in the extra days counts from the old end date', got.day == w.day or got.day in (28, 29, 30, 1), (w, got)); check('  and is less than a full month from now', row('e')['expiration'] < dt.datetime.now().timestamp() * 1000 + 30.9 * 864e5)

# --- how the end date is worked out ---
def until(start, **k): return psql(f"SELECT to_char(period_end(p, '{start}', 0), 'YYYY-MM-DD HH24:MI:SS') FROM profiles p WHERE id = {k['i']}")
def when(start, **k): i = prof(str(uuid.uuid4())[:8], **k); return until(start, i=i) if isinstance(i, int) else i
for want, start, k in [('2099-02-28 10:00:00', '2099-01-31 10:00', {}), ('2099-01-31 15:00:00', '2099-01-31 10:00', dict(period_unit='hours', period_amount=5)), ('2099-02-07 18:30:00', '2099-01-31 10:00', dict(period_unit='days', period_amount=7, end_time='18:30')),
                       ('2099-02-08 09:00:00', '2099-01-31 10:00', dict(period_unit='days', period_amount=7, end_time='09:00')), ('2099-02-05 23:59:59', '2099-01-31 10:00', dict(month_day=5)), ('2099-03-05 23:59:59', '2099-02-05 23:59:59', dict(month_day=5)), ('2099-04-05 12:00:00', '2099-01-31 10:00', dict(month_day=5, period_amount=3, end_time='12:00')), ('', '2099-01-31 10:00', dict(limit_time=False))]:
    got = when(start, **k); check(f"end date: from {start}, {k or 'one month'} gives {want or 'never'}", got == want, got)
check('end settings that contradict each other are refused', all(isinstance(prof('bad', **k), str) for k in (dict(month_day=5, period_unit='days'), dict(end_time='10:00', period_unit='hours'), dict(month_day=30), dict(period_amount=0), dict(max_price=5, price=10))))
nolimit = prof('Data only', limit_time=False, limit_total=1, price=300); user(a, 'nl', nolimit, expires='2020-01-01T00:00:00Z'); renew(a, uid('nl')); never = row('nl')['expiration'] is None and 'ACCEPTED' in told('nl'); used('nl', G); no = 'data used up' in told('nl'); renew(a, uid('nl')); check('a profile without an end date runs until its data is used, and can be renewed', never and no and 'ACCEPTED' in told('nl') and row('nl')['expiration'] is None)

# --- free start ---
free = prof('Free', free_hours=48, free_bytes=1, limit_total=50); user(a, 'f', free, expires=''); f = row('f'); left = (f['expiration'] / 1000 - dt.datetime.now().timestamp()) / 3600
used('f', G); no = 'data used up' in told('f'); renew(a, uid('f')); used('f', 40 * G); check('free start: 48 hours and 1 GB, then the normal limits after the first renewal', f['trial'] and 47.9 < left <= 48 and no and 'ACCEPTED' in told('f') and not row('f')['trial'], f)

# --- selling ---
acc = dict(password='manager pass 1', role_id=role['Manager'], enabled=True, discount_rate=0, debt_limit=0, max_users=0, parent_id=0)
m1 = a.post('account', username='m1', email='M1@Example.com', **{**acc, 'debt_limit': 1500, 'max_users': 4})[1]['id']; m2 = a.post('account', username='m2', **acc)[1]['id']; n = P('m1@example.com', 'manager pass 1'); n2 = P('m2', 'manager pass 1'); check('sign in with the email', n.st == 200)
bal = lambda i: [(m['balance'], m['debt']) for m in a.get('data')['team'] if m['id'] == i][0]
sell = prof('Sell', price=1000, max_price=1300, vat=10, allow_loan=True, allowed_managers=[m1], is_private=True, points=5, points_price=10); st, r = user(n, 's1', sell); s1 = r['id']
check('only the chosen managers can sell it', st == 200 and user(n2, 's2', sell)[0] == 400)
st, r = renew(n, s1, sell=1301); check('above the highest price refused, also below the normal one', st == 400 and renew(n, s1, sell=999)[0] == 400, r)
q = n.post('quote', ids=[s1], sell=1300)[1]; renew(n, s1, sell=1300); i = a.get('invoices')[0]; check('higher price: customer pays 1300 + 10%, manager pays 1100, on credit', q['total'] == 1430 and i['total'] == 1430 and bal(m1) == (0, 1100) and q['charged'][0]['loan'] == 1100, (q, i, bal(m1)))
check('credit stops at the most they can owe', renew(n, s1)[0] == 400 and bal(m1) == (0, 1100)); a.post('money', id=m1, kind='deposit', amount=800); renew(n, s1); check('balance first, only the rest on credit', bal(m1) == (0, 1400), bal(m1))
check('points: 5 for each renewal', row('s1')['points'] == 10); a.post('money', id=m1, kind='deposit', amount=2000); st, r = renew(n, s1, method='Points'); i = a.get('invoices')[0]; check('10 points pay for one renewal, the manager still pays their part', st == 200 and row('s1')['points'] == 0 and i['total'] == 0 and i['paid_at'] and bal(m1) == (900, 1400), (r, bal(m1)))
check('not enough points refused', renew(n, s1, method='Points')[0] == 400); rl = a.get('renewals'); a.post('refund', id=rl[0]['id']); ok1 = row('s1')['points'] == 10 and bal(m1) == (2000, 1400); a.post('refund', id=rl[1]['id']); check('refund gives points back, and takes credit off the debt first', ok1 and bal(m1) == (2800, 1100) and row('s1')['points'] == 5, (bal(m1), row('s1')['points']))
change(sell, price=1000, allow_refund=False); check('a profile can forbid refunds', a.post('refund', id=rl[2]['id'])[0] == 400)
a.post('profile', id=sell, enabled=False); check('a profile that is off cannot be sold, and its users stay connected', renew(n, s1)[0] == 400 and user(n, 'x9', sell)[0] == 400 and 'ACCEPTED' in told('s1'))
post = prof('Later', price=700, kind='Postpaid', pay_days=10); user(a, 'p', post, expires='2020-01-01T00:00:00Z'); renew(a, uid('p'), paid=False); i = a.get('invoices')[0]; check('pay later: an unpaid bill with a date to pay', i['paid_at'] is None and i['due'] == psql('SELECT current_date + 10'), i)
for x in 'abc': user(n, 'lim' + x, base)
st, r = user(n, 'limd', base); check('a manager cannot have more users than allowed', st == 400 and '4' in r['error'], r)
a.post('profile', copy_of=base, **{**PROFILE, 'name': 'Base copy'}); c = [p for p in a.get('data')['profiles'] if p['name'] == 'Base copy'][0]; check('a copy brings the login settings too', len(a.get(f"profile?id={c['id']}")['attributes']) == 3)
check('an unused profile can be deleted, one in use cannot', a.post('profile', id=c['id'], delete=True)[0] == 200 and a.post('profile', id=base, delete=True)[0] == 400)
u = a.post('user', id=uid('q'), username='q', profile_id=base, max_sessions=1, enabled=True, manager_id=0); check('changing the profile by hand starts the count again', row('q')['used_down'] == 0 and row('q')['profile_id'] == base, u)

# --- people who are online get changes by themselves ---
SECRET, heard, answer = sh('router', 'secret', '127.0.0.2').strip().encode(), [], {43: 44, 40: 41}
s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); s.bind(('127.0.0.2', 1700))
def router():
    while True:
        d, who = s.recvfrom(4096); heard.append((d[0], d)); h = struct.pack('>BBH', answer[d[0]], d[1], 20); s.sendto(h + hashlib.md5(h + d[4:20] + SECRET).digest(), who)
threading.Thread(target=router, daemon=True).start()
def apply(): heard.clear(); sh('apply'); return [(c, b'3000k' in d) for c, d in heard]
psql("DELETE FROM sessions; DELETE FROM usage_daily"); clear(); psql("INSERT INTO sessions (session_key,session_id,username,nas,started_at,updated_at) VALUES ('o1','o1','r','127.0.0.2',now(),now())")
check('nothing changed: nothing is sent', apply() == [] and apply() == []); rule(); check('a new speed is sent once, without a cut', apply() == [(43, True)] and apply() == [])
clear(); apply(); change(rules, pool='other'); check('a new address group in the profile cuts nobody', apply() == []); rule(target='pool', pool='night'); check('a rule with another address group makes them dial in again', [c for c, _ in apply()] == [40]); clear()
psql("DELETE FROM sessions; INSERT INTO sessions (session_key,session_id,username,nas,started_at,updated_at) VALUES ('o2','o2','r','127.0.0.2',now(),now())"); rule(target='stop'); check('a rule that stops the internet disconnects', [c for c, _ in apply()] == [40]); clear()
answer[43] = 45; rule(); check('a router that cannot change the speed live: they dial in again', [c for c, _ in apply()] == [43, 40]); clear(); answer[43] = 44
psql("DELETE FROM sessions; INSERT INTO sessions (session_key,session_id,username,nas,started_at,updated_at) VALUES ('o3','o3','e','127.0.0.2',now(),now()); DELETE FROM session_given"); psql("UPDATE customers SET expires_at = now() + interval '1 day' WHERE username='e'"); check('someone online from before the update is left alone', apply() == []); psql("UPDATE customers SET expires_at = now() - interval '9 days' WHERE username='e'"); check('an ended user who is still online is disconnected', [c for c, _ in apply()] == [40])

# --- staff logins ---
def login(name, role_name, **k): st, r = a.post('account', username=name, **{**acc, 'role_id': role.get(role_name), **k}); return r.get('id'), P(name, acc['password'])
cid, cash = login('cash', 'Cashier'); check('cashier: needs a balance first', renew(cash, uid('ben'))[0] == 400); a.post('money', id=cid, kind='deposit', amount=5000); st, _ = renew(cash, uid('ben')); check('cashier: sees users, renews and takes payment', cash.st == 200 and len(cash.get('data')['users']) > 5 and st == 200)
cant = {x: cash.post(x, id=uid('ben'), ids=[uid('ben')], profile_id=base, kind='deposit', amount=5, unit='days', on=False)[0] for x in ('extend', 'enable', 'disconnect', 'user', 'refund', 'cancel-invoice', 'money', 'account', 'role', 'profile', 'rule', 'attribute', 'settings')}
check('cashier: every other change is refused', set(cant.values()) == {403}, cant); reads = {x: cash._go(x)[0] for x in ('sessions', 'logins', 'usage', 'log', 'journal', 'sales', 'taken')}; check('cashier: other pages are refused too', set(reads.values()) == {403}, reads)
d = cash.get('data'); check('cashier: no balances, emails, settings or roles are sent', all(set(m) == {'id', 'username', 'role', 'parent_id'} for m in d['team']) and not d['settings'] and not d['roles'], d['team'][:1])
t = [x for x in a.get('taken?days=7') if x['who'] == 'cash']; check('the money a person took is shown by name', len(t) == 1 and t[0]['total'] == 1000 and t[0]['method'] == 'Cash', t)
uc, under = login('undercash', 'Cashier', parent_id=m1); a.post('money', id=uc, kind='deposit', amount=5000); check("a manager's cashier sees only that manager's users", {u['username'] for u in under.get('data')['users']} == {'s1', 'lima', 'limb', 'limc'} and renew(under, uid('ben'))[0] == 400); b0 = bal(m1); renew(under, uid('lima')); check("  and renewals use the cashier's own balance", bal(uc)[0] == 4000 and bal(m1)[0] >= b0[0], (b0, bal(m1), bal(uc)))
hid, helper = login('helper', 'Cashier', perms=['users.edit', 'users.onoff']); e = dict(id=uid('ben'), username='ben', profile_id=quota, max_sessions=9, enabled=True, manager_id=m2, expires='2020-01-01T00:00:00Z', full_name='Ben Y')
st, _ = helper.post('user', **e); r = row('ben'); check('own ticks: only the ticked parts of a user change', st == 200 and r['full_name'] == 'Ben Y' and r['profile_id'] == base and r['max_sessions'] == 1 and r['manager_id'] is None and r['expiration'] > 4e12 and helper.post('user', **{**e, 'password': 'new'})[0] == 403 and renew(helper, r['id'])[0] == 403, r)
check('prices are hidden from someone without that tick', all('price' not in p for p in helper.get('data')['profiles']))
a.post('role', id=role['Cashier'], name='Cashier', perms=['users.view']); check('changing a role works at once for people who are signed in', renew(cash, uid('ben'))[0] == 403 and helper.post('enable', ids=[uid('ben')], on=True)[0] == 200); a.post('role', id=role['Cashier'], name='Cashier', perms=['users.renew', 'bills.pay', 'bills.add', 'renewals.view'])
r = [x for x in a.get('data')['roles'] if x['name'] == 'Cashier'][0]; check('a tick brings what it needs', {'users.view', 'profiles.view', 'bills.view'} <= set(r['perms']), r)
st, r = a.post('role', name='Team lead', kind='manager', perms=['managers.edit', 'users.renew', 'managers.money', 'settings.edit', 'profiles.edit']); lead = r['id']; lid, L = login('lead', None, role_id=lead); role['Lead'] = lead
check('managers never get office ticks, even when ticked', {L.post(x, **{**PROFILE, 'id': lid, 'kind': 'deposit', 'amount': 5})[0] for x in ('money', 'settings', 'profile')} == {403})
mk = lambda **k: L.post('account', **{**acc, 'username': 'z' + uuid.uuid4().hex[:5], 'discount_rate': 90, 'debt_limit': 99999, 'role_id': role['Cashier'], **k})
check('a manager can make logins under themselves, but not an admin, not stronger ones, not elsewhere', mk(perms=['users.renew'])[0] == 200 and mk(role='admin')[0] == 403 and mk(perms=['users.extend'])[0] == 403 and mk(perms=['users.renew'], parent_id=m2)[0] == 400, mk(perms=['users.renew']))
z = [m for m in a.get('data')['team'] if m['parent_id'] == lid][0]; check('  and cannot set discount or credit', z['discount_rate'] == 0 and z['debt_limit'] == 0, z); check('  nor change others or themselves', {L.post('account', **{**acc, 'id': i, 'role_id': role['Cashier'], 'perms': []})[0] for i in (m1, lid)} <= {403, 404} and L.post('role', name='x', kind='staff', perms=[])[0] == 403)
check('a role in use cannot be deleted', a.post('role', id=lead, delete=True)[0] == 400 and a.post('role', id=role['Cashier'], delete=True)[0] == 400)
_, f = login('first', 'Cashier', must_change=True); blocked = f.post('quote', ids=[uid('ben')])[0] == 403 and f.get('data')['users'] == []; f.post('password', old='manager pass 1', new='my own pass 9'); check('must choose a password first, then can work', blocked and len(f.get('data')['users']) > 5)
check('two people cannot have the same email', a.post('account', username='dup', email='m1@example.com', **acc)[0] == 409 and a.post('account', username='dup', email='nonsense', **acc)[0] == 400)
a.post('account', **{**acc, 'id': cid, 'role_id': role['Cashier'], 'enabled': False, 'password': ''}); check('turning a login off signs them out at once', cash._go('data')[0] == 401)
check('passwords and hashes are never sent', not any(w in json.dumps(a.get('data')) for w in ('scrypt', '"password":', 'manager pass')))
end()
