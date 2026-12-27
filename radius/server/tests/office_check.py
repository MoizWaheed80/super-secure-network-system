"""Checks version 6: the last profile options, the price list, the manager page, deleting and new usernames, and the pages that came back. Test install only (router 127.0.0.2)."""
import datetime as dt, subprocess, uuid
from client import *
G, M = 2**30, 2**20
psql("TRUNCATE journal, activations, invoices, customers, panel_tries, panel_log, sessions, usage_daily, ip_pools, ip_leases, manager_prices, tickets, extra_time CASCADE; DELETE FROM panel_users WHERE username NOT IN ('moiz', 'looker'); UPDATE profiles SET next_profile_id = NULL, quota_next_profile_id = NULL, daily_next_profile_id = NULL, site_id = NULL; DELETE FROM profiles; DELETE FROM sites; DELETE FROM roles WHERE key IS NULL; UPDATE settings SET value = '' WHERE key = 'expired_pool'")
sh = lambda *x: subprocess.run(['superradius', *x], capture_output=True, text=True).stdout
a = P('moiz', 'correct horse 1'); role = {r['name']: r['id'] for r in a.get('data')['roles']}; FAR = '2099-01-01T00:00:00Z'
def prof(name, **k): st, r = a.post('profile', **{**PROFILE, 'name': name, **k}); return r.get('id', r.get('error'))
def change(i, **k): p = [p for p in a.get('data')['profiles'] if p['id'] == i][0]; return a.post('profile', **{**PROFILE, 'id': i, 'name': p['name'], **k})
def user(who, name, p, **k): st, r = who.post('user', **{**dict(username=name, password='x1', profile_id=p, max_sessions=1, enabled=True, manager_id=0, expires=FAR), **k}); return r.get('id', r.get('error'))
def renew(who, i, **k): return who.post('renew', **{**dict(ids=[i], key=str(uuid.uuid4()), paid=True, method='Cash'), **k})
def row(name): return next((u for u in a.get('data')['users'] if u['username'] == name), None)
def team(i): return next((m for m in a.get('data')['team'] if m['id'] == i), None)
def told(name): return sh('test', name)
def used(name, down=0, secs=0, day=0): psql(f"UPDATE customers SET used_down={down}, used_secs={secs} WHERE username='{name}'; INSERT INTO usage_daily VALUES ('{name}', current_date, 0, {day}, {secs}) ON CONFLICT (username, day) DO UPDATE SET down_bytes={day}, seconds={secs}")
acc = dict(password='manager pass 1', role_id=role['Manager'], discount_rate=0, debt_limit=0, max_users=0, enabled=True, parent_id=0)
def account(name, **k): return a.post('account', **{**acc, 'username': name, **k})[1]['id']

# --- profile options ---
slow, night = prof('Slow', down_kbps=1000, up_kbps=500, pool='slow-pool', address_list='slow'), prof('Night', down_kbps=2000, up_kbps=1500, pool='night-pool')
p = prof('Full', limit_total=2, next_profile_id=night, quota_then='profile', quota_next_profile_id=slow, daily_total=100, daily_then='profile', daily_next_profile_id=night, in_portal=True); u = user(a, 'ana', p)
used('ana', G); check('below every limit: the normal speed', 'Rate-Limit = "10000k/10000k"' in told('ana'))
used('ana', G, day=100 * M); t = told('ana'); check('daily limit: moves to the chosen profile with its address group', '"1500k/2000k"' in t and '"night-pool"' in t and row('ana')['mode'] == 'slow', t)
used('ana', 2 * G); t = told('ana'); check('data used up: moves to the profile chosen for that', '"500k/1000k"' in t and '"slow-pool"' in t and 'Address-List = "slow"' in t, t)
psql("UPDATE customers SET used_down = 0, expires_at = now() - interval '1 hour' WHERE username = 'ana'"); check('end date: moves to the other profile chosen for that', '"1500k/2000k"' in told('ana'))
psql(f"UPDATE customers SET expires_at = '{FAR}' WHERE username = 'ana'"); keep = dict(limit_total=2, next_profile_id=night); used('ana', 2 * G)
change(p, **keep); check('data used up, same as at the end date', '"1500k/2000k"' in told('ana')); change(p, **keep, quota_then='stop'); check('data used up, stop', 'data used up' in told('ana'))
check('a limit that moves people needs a profile, and never the same one', change(p, quota_then='profile')[0] == 400 and change(p, daily_then='profile', daily_next_profile_id=p)[0] == 400 and prof('X', pool_mode='server', pool='none').startswith('Choose one'))
check('a profile that another one moves to cannot be deleted', change(p, daily_total=1, daily_then='profile', daily_next_profile_id=slow)[0] == 200 and a.post('profile', id=slow, delete=True)[0] == 400)
q = prof('Fixed'); user(a, 'fix', q, static_ip='100.64.9.9'); one = '100.64.9.9' in told('fix'); change(q, ignore_static_ip=True); t = told('fix'); check('fixed address is used, or left out when the profile says so', one and '100.64.9.9' not in t and 'Framed-Pool = "p"' in t, t)
check('speeds in kbps are kept exactly', change(q, down_kbps=8100, up_kbps=8101)[0] == 200 and '"8101k/8100k"' in told('fix'))

# --- our own address groups ---
check('an address group must make sense and not overlap', a.post('pool', name='home', first_ip='100.64.50.1', last_ip='100.64.50.3')[0] == 200 and a.post('pool', name='b', first_ip='100.64.50.3', last_ip='100.64.50.9')[0] == 400 and a.post('pool', name='c', first_ip='9', last_ip='x')[0] == 400 and a.post('pool', name='d', first_ip='100.64.50.9', last_ip='100.64.50.8')[0] == 400)
srv = prof('Ours', pool_mode='server', pool='home')
for n in 'ip1', 'ip2', 'ip3', 'ip4': user(a, n, srv)
ip = lambda n: next((l.split('=')[1].strip() for l in told(n).splitlines() if 'Framed-IP-Address' in l), None)
got = [ip('ip1'), ip('ip2'), ip('ip3')]; t = told('ip4'); check('our server gives each user another address, and none when all are taken', sorted(map(str, got)) == ['100.64.50.1', '100.64.50.2', '100.64.50.3'] and 'Framed-IP-Address' not in t and 'Framed-Pool' not in t and 'ACCEPTED' in t, (got, t))
psql("UPDATE ip_leases SET at = now() - interval '1 hour'"); check('a user keeps the address they had', [ip('ip3'), ip('ip1')] == [got[2], got[0]])
psql(f"UPDATE ip_leases SET at = now() - interval '1 hour'; INSERT INTO sessions (session_key,session_id,username,nas,ip,mac,started_at,updated_at) VALUES ('i1','i1','ip1','127.0.0.2','{got[0]}','AA:BB:CC:00:00:01',now(),now())"); check('an address that is in use is never given twice', ip('ip4') not in (got[0], None) and next(x for x in a.get('data')['pools'])['used'] == 1); psql('DELETE FROM sessions')
psql('SELECT count(*) FROM radreply'); check('an address group in use cannot be deleted', a.post('pool', id=a.get('data')['pools'][0]['id'], delete=True)[0] == 400)
pl = a.get('data')['pools'][0]; a.post('pool', id=pl['id'], name='home2', first_ip='100.64.50.1', last_ip='100.64.50.30'); check('a new name for the group also reaches the profile', [x['pool'] for x in a.get('data')['profiles'] if x['id'] == srv] == ['home2'] and ip('ip4'))

# --- offices and private profiles ---
a.post('site', name='East'); a.post('site', name='West'); site = {s['name']: s['id'] for s in a.get('data')['sites']}
m1, m2 = account('m1', site_id=site['East'], address='Street 1', phone='0300', discount_rate=10), account('m2', site_id=site['West']); sub = account('sub1', parent_id=m1, discount_rate=5); o1, o2, os_ = P('m1', 'manager pass 1'), P('m2', 'manager pass 1'), P('sub1', 'manager pass 1')
east = prof('East only', site_id=site['East']); check('a profile of one office is only for users of that office', type(user(o1, 'e1', east)) is int and 'only for users of the office' in user(o2, 'e2', east) and type(user(a, 'e3', east, site_id=site['East'])) is int and 'office' in user(a, 'e4', east, site_id=site['West']))
priv = prof('Private', is_private=True); check('a private profile without managers is for the main office only', type(user(a, 'pr1', priv)) is int and 'may not sell' in user(o1, 'pr2', priv)); change(priv, is_private=True, allowed_managers=[m2]); check('a private profile is for the ticked managers', 'may not sell' in user(o1, 'pr2', priv) and type(user(o2, 'pr2', priv)) is int)
check('an office in use cannot be deleted', a.post('site', id=site['East'], delete=True)[0] == 400)

# --- price list ---
std = prof('Std', price=1000, vat=10); line = lambda i, who=a: next(x for x in who.get(f'prices?id={i}') if x['id'] == std)
f = lambda i, who=a: tuple(line(i, who)[k] for k in ('cost', 'price', 'user_price'))
check('without a list: the price less the discount, as before', f(0) == (1000, 1000, 1000) and f(m1) == (1000, 900, 1000) and f(sub) == (900, 950, 1000), (f(0), f(m1), f(sub)))
setp = lambda who, i, price, up: who.post('prices', id=i, lines=[dict(profile_id=std, price=price, user_price=up)])
setp(a, 0, 1100, 1300); setp(a, m1, 800, None); check('main office price for everyone, own price for one manager, and the ones below follow', f(0) == (1000, 1100, 1300) and f(m1) == (1100, 800, 1300) and f(sub) == (800, 760, 1300) and f(m2) == (1100, 1100, 1300), (f(0), f(m1), f(sub), f(m2)))
a.post('money', id=m1, kind='deposit', amount=5000); c1 = user(o1, 'c1', std); renew(o1, c1); i = a.get('invoices')[0]; check('a renewal takes the prices from the list, tax on what the customer pays', team(m1)['balance'] == 5000 - 800 - 130 and i['total'] == 1430 and i['subtotal'] == 1300, (team(m1)['balance'], i))
check('the user page can show that price', any(x['manager_id'] == m1 and x['profile_id'] == std and x['user_price'] == 1300 for x in a.get('data')['prices']))
check('without the tick a manager cannot set prices', setp(o1, sub, 900, None)[0] == 403)
perms = {r['name']: r['perms'] for r in a.get('data')['roles']}['Manager']; a.post('account', **{**acc, 'id': m1, 'password': '', 'discount_rate': 10, 'site_id': site['East'], 'perms': perms + ['profiles.prices', 'managers.edit', 'users.rename', 'users.delete']})
check('with it: only for those below, never below what they pay, and not what they pay themselves', setp(o1, sub, 900, 1400)[0] == 200 and f(sub) == (800, 900, 1400) and setp(o1, sub, 700, None)[0] == 400 and setp(o1, m1, 1, None)[0] == 403 and setp(o1, m1, 800, 1250)[0] == 200 and setp(o1, m2, 900, None)[0] == 404 and setp(o1, 0, 900, None)[0] == 404, f(sub))
check('a manager sees only their own part of the list', 'error' in o1.get(f'prices?id={m2}') and 'error' in o1.get('prices?id=0')); setp(a, sub, None, None); check('an emptied price follows the one above again', f(sub) == (800, 760, 1250), f(sub))
change(std, price=1000, vat=10, max_price=1200); check('not above the highest price of the profile', setp(a, m2, None, 1201)[0] == 400 and setp(a, m2, 1000, 1200)[0] == 200); change(std, price=1000, vat=10)

# --- the manager page ---
a.post('money', id=m2, kind='loan', amount=1000); a.post('money', id=m2, kind='loan', amount=500); a.post('money', id=m2, kind='debt', amount=1200); a.post('money', id=m2, kind='withdraw', amount=100); r = a.get(f'manager-papers?id={m2}')
check('bills: the oldest one is paid first', [(b['total'], b['left']) for b in r['bills']] == [(500, 300), (1000, 0)], r['bills']); check('receipts: what they paid and what went back', [(x['type'], x['total']) for x in r['receipts']] == [('Money given back', -100), ('Paid what they owed', 1200)], r['receipts'])
check('a manager sees only their own bills', {b['manager'] for b in o1.get('manager-papers')['bills']} == {'m1'} and o1.get(f'manager-papers?id={m2}')['bills'] == [])
check('points: added and taken, never below zero', a.post('manager-points', id=m2, amount=50)[0] == 200 and a.post('manager-points', id=m2, amount=-60)[0] == 400 and team(m2)['points'] == 50)
t = team(m1); check('address, office, and who made the login', (t['address'], t['site_id'], t['created_by']) == (None, site['East'], 'moiz'), t)
n = len(a.get('renewals')); a.post('rename-account', id=m1, name='Boss1'); d = a.get('data'); check('new username for a manager: the history follows, and they stay signed in', team(m1)['username'] == 'boss1' and a.get('renewals')[0]['created_by'] == 'boss1' and o1.st == 200 and o1.get('data')['me']['username'] == 'boss1' and P('boss1', 'manager pass 1').st == 200 and P('m1', 'manager pass 1').st == 401)
check('a taken username is refused, and a manager cannot rename someone above or beside them', a.post('rename-account', id=m1, name='m2')[0] == 409 and o1.post('rename-account', id=m2, name='zz')[0] == 404 and o1.post('rename-account', id=m1, name='zz')[0] == 403 and o1.post('rename-account', id=sub, name='sub2')[0] == 200)
check('deleting: not with money, not yourself', 'Take the money back' in a.post('delete-account', id=m2, move_to=0)[1]['error'] and a.post('delete-account', id=[x['id'] for x in d['team'] if x['username'] == 'moiz'][0], move_to=0)[0] == 400 and o1.post('delete-account', id=m2, move_to=0)[0] == 404)
b = team(m2); a.post('money', id=m2, kind='debt', amount=b['debt']); a.post('money', id=m2, kind='withdraw', amount=b['balance']); st, r = a.post('delete-account', id=m2, move_to=m1)
check('deleting a manager moves their users and keeps their history', st == 200 and r['moved'] == 1 and team(m2) is None and row('pr2')['manager_id'] == m1 and any(j['manager'].startswith('m2 (deleted') for j in a.get('journal')) and P('m2', 'manager pass 1').st == 401 and o2._go('data')[0] == 401, r)
check('the username is free again', type(account('m2')) is int)
low = account('low', parent_id=sub); check('users cannot go to someone below the deleted one', a.post('delete-account', id=sub, move_to=low)[0] == 400); a.post('delete-account', id=sub, move_to=m1); check('staff move up to the chosen manager', team(low)['parent_id'] == m1 and not psql(f'SELECT 1 FROM panel_users WHERE id = {sub}'))

# --- see the app as someone else ---
check('only an admin can look as someone else', o1.post('see-as', id=low)[0] == 403); a.post('see-as', id=m1); d = a.get('data'); check('the admin sees what the manager sees, and changes nothing', d['me']['username'] == 'boss1' and d['me']['seen_by'] == 'moiz' and all(u['manager_id'] == m1 for u in d['users']) and a.post('enable', ids=[c1], on=False)[0] == 403 and a.post('password', old='x', new='y')[0] == 403); a.post('see-as'); check('and goes back', a.get('data')['me']['username'] == 'moiz')

# --- new usernames and deleting users ---
psql("INSERT INTO sessions (session_key,session_id,username,login,nas,started_at,updated_at) VALUES ('k1','k1','c1','c1','127.0.0.2',now(),now()); INSERT INTO usage_daily VALUES ('c1', current_date, 5, 5)")
o1.post('rename-user', id=c1, name='New.C1'); u = row('new.c1'); check('new username: use and connection stay with the person', u and u['today_dl'] == 5 and row('c1') is None and any(x['username'] == 'new.c1' for x in a.get('data')['online']))
psql(f"SELECT accounting('Interim-Update','k1','k1','c1','127.0.0.2','','','','','60','0','100','0','{M}','','0x7375706572726164697573')"); check('reports that still use the old name count for the same person', row('new.c1')['today_dl'] == M + 5 and not psql("SELECT 1 FROM usage_daily WHERE username = 'c1'"), row('new.c1')['today_dl'])
check('new username: must be free, and only for own users', o1.post('rename-user', id=c1, name='ana')[0] == 409 and o1.post('rename-user', id=row('ana')['id'], name='q')[0] == 400)
check('history of one user, also under the old name', any(x['event'] == 'Renewed' for x in a.get(f'history?id={c1}')) and any(x['event'] == 'Username changed' for x in a.get(f'history?id={c1}')))
st, r = a.post('delete-user', ids=[c1]); check('a deleted user is gone from the list, has no login, and keeps the bills', st == 200 and row('new.c1') is None and 'ACCEPTED' not in told('new.c1') and len(a.get('invoices')) == 1 and a.post('renew', ids=[c1], key=str(uuid.uuid4()), paid=True, method='Cash')[0] == 400, r)
x = [d for d in a.get('deleted') if d['id'] == c1][0]; check('the deleted list says who deleted them', x['username'] == 'new.c1' and x['deleted_by'] == 'moiz' and x['records']); check('with bills they stay in the records', a.post('erase-user', ids=[c1])[0] == 400)
other = user(a, 'new.c1', std); check('the username can be used again, and starts empty', type(other) is int and row('new.c1')['today_dl'] == 0); check('no bringing back while the name is used', a.post('restore-user', ids=[c1])[0] == 409)
a.post('delete-user', ids=[other]); check('for ever: a user without bills', a.post('erase-user', ids=[other])[0] == 200 and not psql(f'SELECT 1 FROM customers WHERE id = {other}')); psql('DELETE FROM sessions'); a.post('restore-user', ids=[c1]); check('brought back with everything', row('new.c1')['today_dl'] == M + 5 and row('new.c1')['enabled'] and 'ACCEPTED' in told('new.c1')); psql('DELETE FROM sessions')
look = P('looker', 'looker pass 22'); check('without the tick nobody can delete or rename', {look.post(k, ids=[c1], id=c1, name='x', kind='lock')[0] for k in ('delete-user', 'restore-user', 'erase-user', 'rename-user', 'users-change')} == {403} and look._go('deleted')[0] == 403)

# --- many users at once ---
x, y = row('ip1')['id'], row('ip2')['id']; many = lambda kind, value=None, i=(x, y): a.post('users-change', ids=list(i), kind=kind, value=value)
many('profile', std); many('manager', m1); many('office', site['West']); many('auto', True); check('profile, manager, office and renewing for many at once', all((row(n)['profile_id'], row(n)['manager_id'], row(n)['site_id'], row(n)['auto_renew']) == (std, m1, site['West'], True) for n in ('ip1', 'ip2')))
check('a change that is not allowed for one changes nobody', many('profile', east)[0] == 400 and row('ip1')['profile_id'] == std); check('device lock needs them online', many('lock')[0] == 400)
psql("INSERT INTO sessions (session_key,session_id,username,nas,mac,started_at,updated_at) VALUES ('k9','k9','ip1','127.0.0.2','AA:BB:CC:00:00:09',now(),now())"); many('lock'); check('device lock takes the device they use now', row('ip1')['mac_lock'] == 'AA:BB:CC:00:00:09' and row('ip2')['mac_lock'] is None); many('unlock'); psql('DELETE FROM sessions')

# --- renewing by itself ---
bal = team(m1)['balance']; psql(f"UPDATE customers SET expires_at = now() - interval '1 minute', auto_renew = (username = 'ip1') WHERE id IN ({x}, {y})"); sh('apply'); sh('apply'); r = [z for z in a.get('renewals') if z['created_by'] == 'By itself']
check('renew by itself: once, charged like the button, with an unpaid bill', len(r) == 1 and r[0]['username'] == 'ip1' and row('ip1')['expiration'] > dt.datetime.now().timestamp() * 1000 and team(m1)['balance'] == bal - 800 - 125 and a.get('invoices')[0]['paid_at'] is None, (r, bal, team(m1)['balance']))
a.post('money', id=m1, kind='withdraw', amount=team(m1)['balance']); psql(f"UPDATE customers SET expires_at = now() - interval '1 minute', auto_renew = true, auto_tried_at = NULL WHERE id = {y}"); sh('apply'); sh('apply'); lines = [z for z in a.get('log') if z['event'] == 'Not renewed by itself']; check('no balance: not renewed, and noted once', len(lines) == 1 and 'ip2' in lines[0]['detail'] and row('ip2')['mode'] == 'expired', lines); psql('UPDATE customers SET auto_renew = false')

# --- help requests, extra time, reports, backups ---
n = a.post('ticket', customer_id=x, subject='Slow', text='Since today', priority='High')[1]['id']; a.post('ticket', id=n, text='Checked the cable'); t = a.get(f'ticket?id={n}'); check('help request with an answer', t['status'] == 'Answered' and [z['text'] for z in t['notes']] == ['Since today', 'Checked the cable']); a.post('ticket', id=n, status='Finished'); check('finished', a.get('tickets')[0]['status'] == 'Finished' and a.post('ticket', id=n, text='')[0] == 400)
check('help requests stay with the manager of the user', len(o1.get('tickets')) == 1 and P('m2', 'manager pass 1').get('tickets') == [] and look.post('ticket', customer_id=x, subject='a', text='b', priority='Low')[0] == 403)
a.post('extend', ids=[x], amount=2, unit='days', reason='Power cut'); check('extra time is listed with the reason', a.get('extra-time')[0]['reason'] == 'Power cut' and a.get('extra-time')[0]['username'] == 'ip1')
e = {z['manager']: z for z in a.get('earnings?days=7')}; check('earnings: sold, office part and what the manager keeps', (e['boss1']['n'], e['boss1']['sold'], e['boss1']['office'], e['boss1']['kept']) == (2, 1430 + 1375, 930 + 925, 950), e)
psql("INSERT INTO sessions (session_key,session_id,username,nas,mac,started_at,updated_at,stopped_at) SELECT 'z'||n, 'z', CASE WHEN n = 1 THEN 'ana' ELSE 'fix' END, '127.0.0.2', 'AA:BB:CC:00:00:07', now() - interval '3 hours', now() - interval '2 hours', now() - interval '2 hours' FROM generate_series(1, 21) n"); r = a.get('online-history?days=1'); check('online history counts each person once per hour', len(r) == 24 and max(z['n'] for z in r) == 2 and len(a.get('online-history?days=7')) == 7 and a.get('online-history?days=30')[-1]['n'] in (0, 2), r)
w = {(z['username'], z['why']) for z in a.get('check-users')}; check('users to check: shared device and too many connections', {('ana', 'Same device as another user'), ('fix', 'Same device as another user'), ('fix', 'Connects too often')} <= w, w)
i = a.get('invoices')[0]['id']; a.post('pay', ids=[i], method='Cash'); a.post('unpay', ids=[i]); check('a payment marked by mistake can be taken back', a.get('invoices')[0]['paid_at'] is None and look.post('unpay', ids=[i])[0] == 403)
a.post('backup'); w = a.get('backups')['wanted']; sh('apply'); r = a.get('backups'); check('a backup is made within a minute of asking', w and not r['wanted'] and r['list'] and r['list'][0]['bytes'] > 1000, r)
check('extra boxes of a user are kept', a.post('user', id=x, profile_id=std, manager_id=m1, max_sessions=1, enabled=True, email='x@y.z', city='Lahore', national_id='1', company='c', contract_id='7', site_id=site['East'])[0] == 200 and (row('ip1')['email'], row('ip1')['city'], row('ip1')['contract_id'], row('ip1')['site_id']) == ('x@y.z', 'Lahore', '7', site['East']))
end()
