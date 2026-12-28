"""Checks version 7: the three ways to bill, several months, cashiers and everyone's part of the money, allowed profiles, bank accounts and promises, money back by days, speed control, import, export and the numbers on Home. Test install only."""
import base64, calendar, datetime as dt, subprocess, time, uuid
from client import *
psql("TRUNCATE journal, activations, invoices, customers, panel_tries, panel_log, sessions, speed_samples, usage_daily, manager_prices, accounts CASCADE; DELETE FROM panel_users WHERE username NOT IN ('moiz', 'looker'); UPDATE profiles SET next_profile_id = NULL, quota_next_profile_id = NULL, daily_next_profile_id = NULL; DELETE FROM profiles; UPDATE settings SET value = '' WHERE key IN ('expired_pool', 'expired_profile'); UPDATE settings SET value = '0' WHERE key = 'moving'")
sh = lambda *x: subprocess.run(['superradius', *x], capture_output=True, text=True).stdout
a = P('moiz', 'correct horse 1'); role = {r['name']: r['id'] for r in a.get('data')['roles']}
def prof(name, price=3000, **k): st, r = a.post('profile', **{**PROFILE, 'name': name, 'price': price, **k}); return r.get('id', r.get('error'))
def login(name, r, under=0, **k): i = a.post('account', username=name, password='manager pass 1', role_id=role[r], parent_id=under, enabled=True, discount_rate=0, debt_limit=0, max_users=0, **k)[1]['id']; return i, P(name, 'manager pass 1')
def user(who, name, p, m=0, **k): st, r = who.post('user', **{**dict(username=name, password='x1', profile_id=p, enabled=True, manager_id=m), **k}); return r.get('id', r.get('error'))
def renew(who, i, **k): return who.post('renew', **{**dict(ids=[i], key=str(uuid.uuid4()), paid=True, method='Cash'), **k})
def bal(i): m = [x for x in a.get('data')['team'] if x['id'] == i][0]; return m['balance'], m['debt']
def row(name): return next((u for u in a.get('data')['users'] if u['username'] == name), None)
def money(i, n): a.post('money', id=i, kind='deposit', amount=n)
def bills(): return a.get('invoices')
def ended(*n): psql(f"UPDATE customers SET expires_at = now() - interval '1 minute' WHERE username IN ({','.join(repr(x) for x in n)})")
book = lambda: psql("SELECT count(*) FROM panel_users u WHERE balance <> coalesce((SELECT sum(amount) FROM journal j WHERE j.manager_id = u.id), 0)") == '0'

# --- the three types, on days that we choose ---
full = prof('Full month', bill_mode='full_until', month_day=4, full_to_day=10); days = prof('By days', bill_mode='by_days', month_day=4); same = prof('Same date')
src = psql("SELECT pg_get_functiondef('period_bill'::regproc)"); assert 'current_date' in src
psql(src.replace('public.period_bill(', 'public.period_bill_at(').replace('now()', "current_setting('t.now')::timestamptz").replace('current_date', "current_setting('t.now')::timestamptz::date"))
def on(day, p, old='NULL', times=1, grace=0): return psql(f"SET t.now = '{day} 15:00'; SELECT to_char(until, 'MM-DD HH24:MI') || ' ' || coalesce(days, 0) || '/' || coalesce(of_days, 0) FROM profiles p, period_bill_at(p, {old}, {grace}, {times}) WHERE p.id = {p}")
for day, want in {'2027-01-05': '02-04 23:59 31/31', '2027-01-04': '02-04 23:59 31/31', '2027-01-07': '02-04 23:59 31/31', '2027-01-10': '02-04 23:59 31/31', '2027-01-11': '02-04 23:59 25/31', '2027-01-20': '02-04 23:59 16/31', '2027-02-03': '02-04 23:59 2/31', '2026-12-31': '01-04 23:59 5/31'}.items():
    got = on(day, full); check(f'full month, renewed on {day}: {want}', got == want, got)
for day, want in {'2027-01-05': '02-04 23:59 31/31', '2027-01-07': '02-04 23:59 29/31', '2027-01-20': '02-04 23:59 16/31', '2027-02-20': '03-04 23:59 13/28'}.items():
    got = on(day, days); check(f'normal, renewed on {day}: {want}', got == want, got)
check('renewed early: the next whole month, full price', on('2027-01-28', full, "'2027-02-04 23:59:59'") == '03-04 23:59 28/28' and on('2027-01-28', days, "'2027-02-04 23:59:59'") == '03-04 23:59 28/28', on('2027-01-28', full, "'2027-02-04 23:59:59'"))
check('three months: the days that are left and two whole months', on('2027-01-20', days, times=3) == '04-04 23:59 16/31', on('2027-01-20', days, times=3))
psql('DROP FUNCTION period_bill_at')
check('same date: the same date next month', user(a, 'same', same, expires=None) and renew(a, row('same')['id'], times=1)[0] == 400)   # no end date yet
s_ = user(a, 'same2', same, expires='2020-01-01T00:00:00'); renew(a, s_); want = psql("SELECT to_char(now() + interval '1 month', 'YYYY-MM-DD')"); check('  and pays the full price', psql("SELECT to_char(expires_at, 'YYYY-MM-DD') FROM customers WHERE username = 'same2'") == want and bills()[0]['total'] == 3000)
check('billing by days needs one month and a fixed day', prof('X', bill_mode='by_days') == 'Billing by days needs a profile that lasts 1 month and ends on a fixed day of the month.' and 'day 4 or later' in prof('X', bill_mode='full_until', month_day=4, full_to_day=2))

# --- what is charged for part of a month ---
today = dt.date.fromisoformat(psql('SELECT current_date')); md = (today + dt.timedelta(days=9)).day; md = md if md <= 28 else 1
part = prof('Part', price=3100, bill_mode='by_days', month_day=md, vat=10); nxt = dt.date(today.year, today.month, md)
if nxt <= today: nxt = (nxt.replace(day=1) + dt.timedelta(days=32)).replace(day=md)
prev = (nxt.replace(day=1) - dt.timedelta(days=1)).replace(day=md); left, length = (nxt - today).days + 1, (nxt - prev).days; share = round(3100 * left / length, 2); vat = lambda x: round(x * 0.1 + 1e-9, 2)
f, fr = login('fran', 'Manager'); d, de = login('deal', 'Manager', f); c, ca = login('till', 'Cashier'); u1 = user(fr, 'f1', part); check('a new user of a manager starts ended', row('f1')['mode'] == 'expired' and user(fr, 'fx', part, expires='2099-01-01T00:00:00') and row('fx')['mode'] == 'expired')
a.post('prices', id=f, lines=[{'profile_id': part, 'price': 2000, 'user_price': None}, {'profile_id': same, 'price': 2000, 'user_price': None}]); a.post('prices', id=d, lines=[{'profile_id': part, 'price': 2500, 'user_price': 3100}, {'profile_id': same, 'price': 2500, 'user_price': 3000}])
q = a.post('quote', ids=[u1])[1]; check(f'{left} of {length} days: the customer pays that part, and so does the manager', q['total'] == round(share + vat(share), 2) and q['charged'][0]['cost'] == round(round(2000 * left / length, 2) + vat(share), 2) and q['days'] == left, q)
q = a.post('quote', ids=[u1], times=3)[1]; check('three months: that part and two whole months', q['total'] == round(share + 6200 + vat(share + 6200), 2), q)
money(f, 20000); st, r = renew(fr, u1, times=2); i = bills()[0]; check('the bill has a line for the days and one for the month', st == 200 and [x['item'] for x in i['items']] == [f'Part, {left} of {length} days', 'Part'] and i['total'] == round(share + 3100 + vat(share + 3100), 2) and i['ends'], (r, i))
check('at most 12, and never more than one with a data limit', renew(a, s_, times=13)[0] == 400 and renew(a, user(a, 'lim', prof('Lim', limit_total=5), expires='2020-01-01T00:00:00'), times=2)[0] == 400)

# --- cashiers, and everyone's part ---
b0 = bal(f)[0]; x1 = user(de, 'd1', same); check('no balance: the cashier cannot renew', renew(ca, x1)[0] == 400); money(c, 10000)
q = ca.post('quote', ids=[x1])[1]; check('the cashier sees the price for customers, and no manager', q['total'] == 3000 and [m['manager'] for m in q['charged']] == ['till'], q)
st, r = renew(ca, x1); check('cashier pays 3000, the dealer gets 500, the manager above gets 500', st == 200 and bal(c)[0] == 7000 and bal(d)[0] == 500 and bal(f)[0] == b0 + 500, (r, bal(c), bal(d), bal(f)))
check('the main office keeps 2000', psql("SELECT keep FROM shares s JOIN activations a ON a.id = s.activation_id WHERE a.customer_id = %d AND s.manager_id IS NULL" % x1) == '2000.00'); l = ca.get('renewals'); check('a cashier never sees what managers pay', all(r['cost'] is None or r['payer'] == 'till' for r in l) and not ca.get('data')['roles'] and all(set(m) == {'id', 'username', 'role', 'parent_id'} for m in ca.get('data')['team']) and all(p.get('cost') is None and 'allowed_managers' not in p for p in ca.get('data')['profiles']), l)
a.post('refund', id=[r for r in a.get('renewals') if r['username'] == 'd1'][0]['id']); check('giving everything back puts every balance back', bal(c)[0] == 10000 and bal(d)[0] == 0 and bal(f)[0] == b0 and row('d1')['mode'] == 'expired' and book(), (bal(c), bal(d), bal(f)))
renew(ca, x1); fr.post('transfer', id=d, kind='back', amount=500); a.post('refund', id=[r for r in a.get('renewals') if r['username'] == 'd1'][0]['id']); check('a part that was already spent is added to what they owe', bal(d) == (0, 500) and bal(c)[0] == 10000 and book(), bal(d))
a.post('money', id=d, kind='deposit', amount=2500); st, _ = renew(de, x1); check('the dealer renews: pays 2500, and the manager above gets 500 of it', st == 200 and bal(d)[0] == 0 and bal(f)[0] == b0 + 1000 and book(), (bal(d), bal(f)))
rows_ = {r['manager']: r for r in a.get('earnings?days=1')}; check('earnings: sold is what everyone together got', all(abs(r['sold'] - r['office'] - r['kept']) < 0.01 for r in rows_.values()) and rows_['deal']['kept'] == 500 and rows_['deal']['mine'] == 2000, rows_)
h = a.get('home'); check('Home: profit and the server', h['profit']['d1'] == h['profit']['d30'] > 0 and h['server']['disk_total'] > 0 and h['version'] == '7' and 'server' not in fr.get('home') and fr.get('home')['profit']['d1'] > 0 and ca.get('home')['sold']['d1'] == 0, h)

# --- balance between people ---
fc, fca = login('frantill', 'Cashier', f); b1 = bal(f)[0]; check('a manager sends balance to their cashier, and takes some back', fr.post('transfer', id=fc, kind='send', amount=4000)[0] == 200 and fr.post('transfer', id=fc, kind='back', amount=1000)[0] == 200 and bal(fc)[0] == 3000 and bal(f)[0] == b1 - 3000 and book())
check('  but not to others, more than they have, or without the tick', [fr.post('transfer', id=c, kind='send', amount=1)[0], fr.post('transfer', id=f, kind='send', amount=1)[0], fr.post('transfer', id=fc, kind='send', amount=9e6)[0], fr.post('transfer', id=fc, kind='back', amount=3001)[0], fca.post('transfer', id=fc, kind='send', amount=1)[0], a.post('transfer', id=fc, kind='send', amount=1)[0]] == [400, 400, 400, 400, 403, 400])
check('a manager makes a cashier under them, never an admin or one for others', fr.post('account', username='own', password='manager pass 1', role_id=role['Cashier'], parent_id=0, enabled=True)[0] == 200 and [m for m in a.get('data')['team'] if m['username'] == 'own'][0]['parent_id'] == f and fr.post('account', username='bad', password='manager pass 1', role='admin', enabled=True)[0] == 403)
check('a cashier of a manager sees only their users', {u['username'] for u in fca.get('data')['users']} == {'f1', 'fx', 'd1'} and {'same', 'f1', 'd1'} <= {u['username'] for u in ca.get('data')['users']}, ({u['username'] for u in fca.get('data')['users']}, len(ca.get('data')['users'])))

# --- who may sell what ---
secret = prof('Secret', is_private=True); names = lambda w: {p['name'] for p in w.get('data')['profiles'] if not p['hidden']}
check('a new private profile is seen by nobody but the office', 'Secret' not in names(fr) and user(fr, 'no', secret).startswith('You may not sell'))
a.post('account-profiles', id=f, profiles=[secret, part, same]); check('allowed: the manager sees it, and only the ticked ones', names(fr) == {'Secret', 'Part', 'Same date'} and names(de) == {'Part', 'Same date'}, (names(fr), names(de)))
check('a manager allows it to their dealer, and nothing they do not have', fr.post('account-profiles', id=d, profiles=[secret, same])[0] == 200 and names(de) == {'Secret', 'Same date'} and fr.post('account-profiles', id=d, profiles=[full])[0] == 403 and fr.post('account-profiles', id=c, profiles=[same])[0] == 404)
a.post('account-profiles', id=f, profiles=[part, same]); check('taken from the manager: gone for the dealer too', names(de) == {'Same date'}, names(de))
a.post('account-profiles', id=c, profiles=[same]); ended('f1', 'same2'); st1, r1 = renew(ca, u1); st2, _ = renew(ca, s_, profile_id=full); check('a cashier renews a profile that is not on their list, but cannot change to one', st1 == 200 and st2 == 400 and row('f1')['mode'] == 'normal', r1)
check('  and can change to one that is', renew(ca, s_, profile_id=same)[0] == 200); new = prof('For all'); check('a new open profile is added to every list', 'For all' in names(ca) and 'For all' in names(fr))
check('only an admin changes a profile that is running', fr.post('user', id=u1, profile_id=same, enabled=True)[0] == 200 and row('f1')['profile_id'] == part and a.post('users-change', ids=[u1], kind='profile', value=same)[0] == 200 and row('f1')['profile_id'] == same)
a.post('account', id=f, role_id=role['Manager'], parent_id=0, enabled=True, discount_rate=0, debt_limit=0, max_users=0, perms=[t for g in a.get('data')['groups'] for t, _ in g[1]]); check('  also not with the tick, while it runs', fr.post('user', id=u1, profile_id=part, enabled=True)[0] == 403 and fr.post('users-change', ids=[u1], kind='profile', value=part)[0] == 403)
check('  ticks for the whole system stay off for a manager', fr.post('speed', ids='all', percent=50)[0] == 403 and fr.post('bank-account', name='x')[0] == 403 and fr.post('check-payment', ids=[1])[0] == 403)

# --- bank accounts, promises, checking ---
a.post('bank-account', name='Meezan', holder='Office', number='0101', enabled=True); acc = a.get('data')['accounts'][0]['id']; ended('same2'); st, r = renew(a, s_, account_id=acc, reference='TX-9'); i = bills()[0]
check('paid to a bank account', st == 200 and r['invoices'] == [i['id']] and i['method'] == 'Bank' and i['account'] == 'Meezan' and i['reference'] == 'TX-9' and not i['checked_at'], i)
check('checked with the bank, and taken back', a.post('check-payment', ids=[i['id']])[0] == 200 and bills()[0]['checked_by'] == 'moiz' and a.post('check-payment', ids=[i['id']])[0] == 400 and a.post('check-payment', ids=[i['id']], on=False)[0] == 200); t = a.get('account-totals')[0]; check('totals for each account', (t['today'], t['open'], t['open_n']) == (3000, 3000, 1), t)
check('an account with money stays, and can be turned off', a.post('bank-account', id=acc, delete=True)[0] == 400 and a.post('bank-account', id=acc, name='Meezan', enabled=False)[0] == 200 and renew(a, s_, account_id=acc)[0] == 400)
ended('same2'); renew(a, s_, paid=False, method=None, promise='2027-01-09', promise_note='Call the brother'); i = bills()[0]; check('not paid: the promised day and a note', i['promise'] == '2027-01-09' and i['promise_note'] == 'Call the brother' and not i['paid_at'] and row('same2')['unpaid'] == 3000, i)
ended('same2'); q = a.post('quote', ids=[s_])[1]; check('the next renewal shows what is still to pay', len(q['unpaid']) == 1 and q['unpaid'][0]['total'] == 3000 and q['unpaid'][0]['promise'] == '2027-01-09', q)
check('the day can change, and paying clears it from the list', a.post('promise', ids=[i['id']], promise='2027-01-12')[0] == 200 and bills()[0]['promise'] == '2027-01-12' and a.post('pay', ids=[i['id']], method='Cash')[0] == 200 and row('same2')['unpaid'] == 0 and a.post('promise', ids=[i['id']], promise='2027-01-12')[0] == 400)

# --- money back for unused days ---
d2 = user(de, 'd2', same); money(c, 5000); b = {k: bal(k)[0] for k in (c, d, f)}; owed = bal(d)[1]; renew(ca, d2); n = [r for r in a.get('renewals') if r['username'] == 'd2'][0]
psql(f"UPDATE activations SET at = at - interval '9 days 12 hours', old_expires_at = at - interval '10 days', new_expires_at = at + interval '20 days 12 hours' WHERE id = {n['id']}; UPDATE customers SET expires_at = (SELECT new_expires_at FROM activations WHERE id = {n['id']}), created_at = now() - interval '20 days' WHERE id = {d2}")
q = a.post('refund-quote', id=n['id'])[1]; check('both ways are shown first, and nothing is saved', q['all']['customer'] == 3000 and q['by_days']['days'] == 20 and q['by_days']['customer'] == 2000 and row('d2')['mode'] == 'normal', q)
st, r = a.post('refund', id=n['id'], by_days=True); check('20 of 30 days unused: 2000 back to the cashier, and a third of each part stays', st == 200 and r['customer'] == 2000 and bal(c)[0] == b[c] - 1000 and round(bal(d)[0] - b[d], 2) == 166.67 and round(bal(f)[0] - b[f], 2) == 166.67 and row('d2')['mode'] == 'expired' and book(), (r, bal(c), bal(d), bal(f), b))
i = [x for x in bills() if x['username'] == 'd2'][0]; check('the bill gets a line for it', i['total'] == 1000 and len(i['items']) == 2 and 'unused days' in i['items'][1]['item'] and float(i['items'][1]['price']) == -2000, i); check('only once', a.post('refund', id=n['id'])[0] == 400 and a.post('refund', id=n['id'], by_days=True)[0] == 400)
check('every part adds up to what customers paid', psql("SELECT count(*) FROM activations a WHERE user_price <> (SELECT sum(keep) FROM shares s WHERE s.activation_id = a.id)") == '0')
check('without the tick nobody gives money back', ca.post('refund', id=n['id'])[0] == 403 and ca.post('refund-quote', id=n['id'])[0] == 403)

# --- speed control, 2x and 3x, and the profile after the end ---
sp = prof('Speedy', down_kbps=10000, up_kbps=5000); user(a, 'sp', sp, expires='2099-01-01T00:00:00'); check('normal speed', '"5000k/10000k"' in sh('test', 'sp')); a.post('speed', ids=[sp], percent=50); check('half speed', '"2500k/5000k"' in sh('test', 'sp') and [p for p in a.get('data')['profiles'] if p['id'] == sp][0]['down_kbps'] == 10000)
a.post('speed', ids='all', percent=100); check('back to normal', '"5000k/10000k"' in sh('test', 'sp') and a.post('speed', ids='all', percent=100)[1]['count'] == 0); rule = dict(profile_id=sp, name='Night', from_time='00:00', to_time='00:00', days=list(range(7)), used_mb=0, target='speed', down_kbps=0, up_kbps=0)
check('2x rule', a.post('rule', **rule, times=2)[0] == 200 and '"10000k/20000k"' in sh('test', 'sp'), sh('test', 'sp')); a.post('speed', ids=[sp], percent=50); check('  together with the speed control', '"5000k/10000k"' in sh('test', 'sp')); a.post('speed', ids=[sp], percent=100)
st = dict(interim_minutes=5, expired_pool='', expired_rate='256k/256k'); ex = prof('After', down_kbps=300, up_kbps=300, kind='Expired', pool='slow'); ended('sp'); check('ended: refused', 'has expired' in sh('test', 'sp') or 'ACCEPTED' not in sh('test', 'sp')); a.post('settings', expired_profile=ex, **st); check('ended: the profile from the settings', '"300k/300k"' in sh('test', 'sp'), sh('test', 'sp')); a.post('settings', expired_profile=0, **st)

# --- graph ---
psql("INSERT INTO speed_samples SELECT 'sp', now() - (n || ' minutes')::interval, 300, 375000000, 37500000 FROM generate_series(0, 60, 5) n"); g_ = a.get('speed-graph?hours=1&id=%d' % row('sp')['id']); check('graph: 10 Mbps down and 1 Mbps up', g_['points'] and abs(g_['points'][-1]['down'] - 1e7) < 1e5 and abs(g_['points'][-1]['up'] - 1e6) < 1e4, g_['points'][-3:]); check('a manager sees only their users in it', not any(p['down'] for p in de.get('speed-graph?hours=1')['points']) and de._go('speed-graph?hours=1&id=%d' % row('sp')['id'])[0] == 404)

# --- in and out ---
csv_ = 'Username,Password,Profile,Expiration,Manager,Phone,City\nimp1,007,Same date,2027-03-01,fran,0300,Lahore\nimp2,b,Nowhere 12Mbps,2027-03-01,,,\nimp3,c,Same date,2027-03-01,newman,,\n'; f64 = base64.b64encode(csv_.encode()).decode()
st, r = a.post('import-users', file=f64); check('looking at a file saves nothing', st == 200 and r['count'] == 1 and row('imp1') is None, r); st, r = a.post('import-users', file=f64, save=True, create=True, expires='2027-05-04T23:59:59'); u = row('imp1')
check('saved, with a new end date for everyone, and what was missing was made', r.get('count') == 3 and u['city'] == 'Lahore' and u['manager_id'] == f and time.strftime('%Y-%m-%d', time.gmtime(u['expiration'] / 1000)) == '2027-05-04' and 'newman' in [m['username'] for m in a.get('data')['team']] and [p for p in a.get('data')['profiles'] if p['name'] == 'Nowhere 12Mbps'][0]['down_kbps'] == 12000 and 'ACCEPTED' in sh('test', 'imp1'), (r, u))
e = a.get('export-users?passwords=0'); check('export, with passwords only when asked', len(e) == len(a.get('data')['users']) and 'password' not in e[0] and [x for x in a.get('export-users?passwords=1') if x['username'] == 'imp1'][0]['password'] == '007')
check('only an admin, and never a broken file', fr._go('export-users?passwords=1')[0] == 403 and fr.post('import-users', file=f64)[0] == 403 and a.post('import-users', file='AAAA')[0] == 400 and a.post('import-users', file='')[0] == 400)

# --- backup to download, and putting one back ---
a.post('backup', download=True); subprocess.run(['superradius', 'apply']); r = a.get('backups'); check('a backup to download', r['ready'] and r['ready']['bytes'] > 1000, r)
raw = urllib.request.urlopen(urllib.request.Request('https://127.0.0.1/api/backup-file', headers={'Cookie': a.c}), context=CTX).read(); check('  is the whole file, and only for an admin', raw[:5] == b'PGDMP' and len(raw) == r['ready']['bytes'] and fr._go('backup-file')[0] == 403)
open('/tmp/back.dump', 'wb').write(raw); was = psql('SELECT count(*), sum(balance) FROM customers, panel_users'); psql("DELETE FROM customers WHERE username = 'imp1'"); x = subprocess.run(['superradius', 'restore', '/tmp/back.dump', '--yes'], capture_output=True, text=True); check('putting it back brings everything back', x.returncode == 0 and psql('SELECT count(*), sum(balance) FROM customers, panel_users') == was and P('moiz', 'correct horse 1').st == 200 and 'ACCEPTED' in sh('test', 'imp1'), x.stdout + x.stderr)
end()
