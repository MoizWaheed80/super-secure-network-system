"""Checks every money rule and who may see or do what, through the panel's own address. Test install only."""
import json, ssl, subprocess, sys, urllib.request, uuid, threading, datetime as dt
from decimal import Decimal as D
CTX = ssl._create_unverified_context(); fails = 0
def check(n, ok, d=''):
    global fails; fails += not ok; print(('PASS ' if ok else 'FAIL ') + n + ('' if ok else f'   {d}'), flush=True)
def psql(q): return subprocess.run(['runuser', '-u', 'postgres', '--', 'psql', '-qtAX', 'superradius', '-c', q], capture_output=True, text=True, cwd='/').stdout.strip()
class P:
    def __init__(s, u, pw): s.c = ''; s.st, _ = s.post('login', username=u, password=pw)
    def _go(s, path, body=None):
        r = urllib.request.Request('https://127.0.0.1/api/' + path, data=None if body is None else json.dumps(body).encode(), headers={'Cookie': s.c, 'X-Super-Radius': '1'})
        try:
            with urllib.request.urlopen(r, context=CTX) as x:
                if x.headers.get('Set-Cookie'): s.c = x.headers['Set-Cookie'].split(';')[0]
                return x.status, json.load(x)
        except urllib.error.HTTPError as e: return e.code, json.load(e)
    def get(s, p): return s._go(p)[1]
    def post(s, p, **b): return s._go(p, b)
psql("TRUNCATE journal, activations, invoices, customers, panel_tries, panel_log, sessions CASCADE; DELETE FROM panel_users WHERE role = 'manager'; DELETE FROM profiles")
a = P('moiz', 'correct horse 1'); check('admin signs in', a.st == 200)
prof = dict(down_kbps=10000, up_kbps=10000, pool='p', period_unit='months', period_amount=1)
a.post('profile', name='Home', price=1800, vat=0, **prof); a.post('profile', name='Taxed', price=999.99, vat=16, **prof); a.post('profile', name='Week', price=450, vat=0, **{**prof, 'period_unit': 'days', 'period_amount': 7})
pid = {p['name']: p['id'] for p in a.get('data')['profiles']}
acc = dict(password='manager pass 1', role='manager', enabled=True, full_name='', phone='')
north = a.post('account', username='north', discount_rate=10, parent_id=0, **acc)[1]['id']; south = a.post('account', username='south', discount_rate=0, parent_id=0, **acc)[1]['id']; sub = a.post('account', username='sub', discount_rate=5, parent_id=north, **acc)[1]['id']
def user(who, name, **k): return who.post('user', **{**dict(username=name, password='x1', profile_id=pid['Home'], max_sessions=1, enabled=True, manager_id=0), **k})[1].get('id')
def bal(i): m = [x for x in a.get('data')['team'] if x['id'] == i][0]; return m['balance'], m['debt']
def exp(i): return [u for u in a.get('data')['users'] if u['id'] == i][0]['expiration']
def renew(who, i, key=None, **k): return who.post('renew', **{**dict(ids=i if isinstance(i, list) else [i], key=key or str(uuid.uuid4()), paid=True, method='Cash'), **k})
n, s_, sb = P('north', 'manager pass 1'), P('south', 'manager pass 1'), P('sub', 'manager pass 1')

# --- charging ---
u1 = user(n, 'n1', expires='2099-01-01T00:00:00', manager_id=south, static_ip='1.2.3.4', max_sessions=9)
row = [u for u in a.get('data')['users'] if u['id'] == u1][0]
check("manager's new user starts expired, is theirs, and gets no extras", row['manager_id'] == north and row['static_ip'] is None and row['max_sessions'] == 1 and row['expiration'] < 4e12, row)
st, r = renew(n, u1); check('no balance: renewal refused, nothing changes', st == 400 and 'Nothing was changed' in r['error'] and exp(u1) == row['expiration'] and not a.get('invoices') and not a.get('renewals'), r)
a.post('money', id=north, kind='deposit', amount=5000); q = n.post('quote', ids=[u1])[1]
check('quote: user pays 1800, manager with 10% discount pays 1620', q['total'] == 1800 and q['charged'][0]['cost'] == 1620, q)
key = str(uuid.uuid4()); renew(n, u1, key); e1 = exp(u1); renew(n, u1, key)
check('charged exactly once when the same request arrives twice', bal(north) == (3380.0, 0) and exp(u1) == e1 and len(a.get('invoices')) == 1, bal(north))
want = psql("SELECT extract(epoch FROM now() + interval '1 month')*1000"); check('expired user: new month starts now', abs(e1 - float(want)) < 20000)
renew(n, u1); check('time left is kept on renewal', abs(exp(u1) - float(psql(f"SELECT extract(epoch FROM to_timestamp({e1}/1000.0) + interval '1 month')*1000"))) < 2000 and bal(north)[0] == 1760)
check('manager cannot jump to a dearer profile with time left', renew(n, u1, profile_id=pid['Taxed'])[0] == 400)
u2 = user(a, 'jan', expires='2027-01-31T23:59:59'); renew(a, u2); check('31 January plus one month is 28 February', dt.datetime.fromtimestamp(exp(u2) / 1000, dt.timezone(dt.timedelta(hours=5))).strftime('%m-%d') == '02-28' or dt.datetime.fromtimestamp(exp(u2) / 1000).strftime('%m-%d') in ('02-28', '03-01'), exp(u2))
u3 = user(a, 'tax', profile_id=pid['Taxed'], manager_id=north, expires='2020-01-01T00:00:00'); q = a.post('quote', ids=[u3])[1]
check('VAT: 999.99 + 16% = 1159.99, manager pays 1059.99', q['total'] == 1159.99 and q['charged'][0]['cost'] == 1059.99, q)
renew(a, u3, paid=False); i = a.get('invoices')[0]; check('invoice has price, VAT and total, and is unpaid', (i['subtotal'], i['vat'], i['total'], i['paid_at']) == (999.99, 160.0, 1159.99, None), i)
u4 = user(n, 'n2'); before = bal(north); st, _ = renew(n, [u1, u4]); check('renewing two when the balance covers one: neither is renewed', st == 400 and bal(north) == before, before)
check('main office users charge no manager', all(x['manager'] is None for x in a.get('renewals') if x['username'] == 'jan'))

# --- refunds ---
rl = [x for x in a.get('renewals') if x['username'] == 'n1']; check('older renewal cannot be refunded before the newer one', a.post('refund', id=rl[1]['id'])[0] == 400)
b0 = bal(north)[0]; a.post('refund', id=rl[0]['id']); check('refund returns the charge, the time and cancels the invoice', bal(north)[0] == b0 + 1620 and exp(u1) == e1 and sum(1 for x in a.get('invoices') if x['cancelled_at']) == 1)
check('cannot refund twice', a.post('refund', id=rl[0]['id'])[0] == 400 and bal(north)[0] == b0 + 1620)
a.post('extend', ids=[u1], amount=3, unit='days'); check('free days charge no one', bal(north)[0] == b0 + 1620); check('refund stops if the date was changed since', a.post('refund', id=rl[1]['id'])[0] == 400)

# --- managers' money ---
a.post('money', id=south, kind='loan', amount=1000.555); check('credit adds to balance and debt, rounded once', bal(south) == (1000.56, 1000.56), bal(south))
a.post('money', id=south, kind='debt', amount=400); check('paying a debt lowers only the debt', bal(south) == (1000.56, 600.56))
check('cannot withdraw more than the balance, or pay more than the debt', a.post('money', id=south, kind='withdraw', amount=2000)[0] == 400 and a.post('money', id=south, kind='debt', amount=601)[0] == 400 and bal(south) == (1000.56, 600.56))
check('no negative or zero amounts', a.post('money', id=south, kind='deposit', amount=-5)[0] == 400 and a.post('money', id=south, kind='deposit', amount=0)[0] == 400)
psql(f"UPDATE panel_users SET balance=1620 WHERE id={north}"); psql(f"INSERT INTO journal (manager_id,operation,amount,balance,debt,who) SELECT {north},'test',1620-(SELECT sum(amount) FROM journal WHERE manager_id={north}),1620,0,'t'")
out = []; ts = [threading.Thread(target=lambda: out.append(renew(n, u4)[0])) for _ in range(6)]; [t.start() for t in ts]; [t.join() for t in ts]
check('six renewals at the same moment with money for one: one goes through', sorted(out) == [200] + [400] * 5 and bal(north)[0] == 0, (out, bal(north)))
check('journal adds up to every balance', psql("SELECT count(*) FROM panel_users u WHERE balance <> coalesce((SELECT sum(amount) FROM journal j WHERE j.manager_id=u.id),0)") == '0')
check('the panel cannot rewrite the journal', 'denied' in subprocess.run(['bash', '-c', "PGPASSWORD=$(sed -n 's/^panel_password=//p' /etc/superradius/config.ini) psql -h 127.0.0.1 -U srpanel superradius -c 'DELETE FROM journal'"], capture_output=True, text=True).stderr)

# --- invoices ---
inv = dict(discount=100, vat=10, paid=False, method='Cash'); st, r = a.post('invoice', customer_id=u2, items=[{'item': 'Router', 'qty': 2, 'price': 1250.5}, {'item': 'Cable', 'qty': 1, 'price': 99}], **inv)
i = [x for x in a.get('invoices') if x['id'] == r['id']][0]; check('invoice: 2600 less 100, plus 10% VAT = 2750', (i['subtotal'], i['vat'], i['total']) == (2600, 250, 2750), i)
check('discount larger than the invoice refused', a.post('invoice', customer_id=u2, items=[{'item': 'x', 'qty': 1, 'price': 5}], **inv)[0] == 400)
a.post('pay', ids=[i['id']], method='Bank'); check('cannot be paid twice', a.post('pay', ids=[i['id']], method='Cash')[0] == 400 and [x for x in a.get('invoices') if x['id'] == i['id']][0]['method'] == 'Bank')
check('a renewal invoice can only be undone by a refund', a.post('cancel-invoice', id=[x for x in a.get('invoices') if x['username'] == 'jan' and x['id'] != i['id']][0]['id'])[0] == 400)
sales = a.get('sales?days=7')[-1]; live = [x for x in a.get('invoices') if not x['cancelled_at']]
check('sales report equals the invoices', D(str(sales['billed'])) == sum(D(str(x['total'])) for x in live) and D(str(sales['received'])) == sum(D(str(x['total'])) for x in live if x['paid_at']), sales)

# --- who sees and does what ---
u5 = user(sb, 'subuser'); seen = lambda w: {u['username'] for u in w.get('data')['users']}
check('manager sees their own and lower managers\' users only', seen(n) == {'n1', 'n2', 'tax', 'subuser'} and seen(sb) == {'subuser'} and seen(s_) == set(), (seen(n), seen(sb), seen(s_)))
psql("INSERT INTO sessions (session_key,session_id,username,nas,started_at,updated_at) VALUES ('t1','t1','n1','127.0.0.2',now(),now())"); check('other managers cannot see sessions, logins, usage, invoices or journal', s_.get('sessions') == [] and s_.get('logins') == [] and s_.get('usage')['users'] == [] and s_.get('invoices') == [] and s_.get('renewals') == [] and all(x['manager'] == 'south' for x in s_.get('journal')) and s_.get('data')['online'] == [] and len(s_.get('data')['team']) == 1 and len(n.get('sessions')) == 1)
check('manager cannot open or touch another manager\'s user', s_._go(f'user?id={u1}')[0] == 404 and s_.post('enable', ids=[u1], on=False)[0] == 400 and renew(s_, u1)[0] == 400 and s_.post('pay', ids=[a.get('invoices')[-1]['id']], method='Cash')[0] == 400)
e = exp(u1); n.post('user', id=u1, username='n1', profile_id=pid['Taxed'], max_sessions=9, enabled=True, manager_id=south, static_ip='9.9.9.9', expires='2099-01-01T00:00:00', full_name='New name'); r = [u for u in a.get('data')['users'] if u['id'] == u1][0]
check('manager edit changes the name, never expiry, profile, owner or address', r['full_name'] == 'New name' and r['expiration'] == e and r['profile_id'] == pid['Home'] and r['manager_id'] == north and r['static_ip'] is None and r['max_sessions'] == 1, r)
check('manager cannot use admin actions', {n.post(x, id=north, ids=[u1], kind='deposit', amount=5, unit='days')[0] for x in ('money', 'extend', 'refund', 'account', 'profile', 'settings', 'cancel-invoice')} == {403})
v = P('looker', 'looker pass 22'); check('viewer cannot change anything', {v.post(x, ids=[u1])[0] for x in ('renew', 'quote', 'user', 'enable', 'disconnect', 'invoice', 'pay', 'money')} == {403})
check('a manager cannot be placed under themselves', a.post('account', id=north, discount_rate=10, parent_id=sub, **{**acc, 'password': ''})[0] == 400)
check('admin cannot lock themselves out', a.post('account', id=a.get('data')['me']['id'], role='viewer', enabled=True, discount_rate=0, parent_id=0)[0] == 400)
a.post('account', id=south, discount_rate=0, parent_id=0, **{**acc, 'password': '', 'enabled': False}); check('disabling an account signs it out at once', s_._go('data')[0] == 401)
print('\nALL PASSED' if not fails else f'\n{fails} FAILED'); sys.exit(bool(fails))
