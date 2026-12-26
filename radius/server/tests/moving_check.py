"""Checks how customers move here one by one while the router still has the other server. Test install only (router 127.0.0.2).
It leaves the setting on, for panel_check.mjs."""
import hashlib, os, socket, struct, subprocess, threading
from client import *
sh = lambda *x: subprocess.run(['superradius', *x], capture_output=True, text=True).stdout.strip()
NAS, MARK = '127.0.0.2', b'superradius'
SECRET = sh('router', 'secret', NAS).encode()
psql("DELETE FROM customers WHERE username LIKE 'mv%'; DELETE FROM auth_log WHERE username LIKE 'mv%' OR username = 'nobody-here'; DELETE FROM sessions WHERE username LIKE 'mv%'; UPDATE settings SET value = '1' WHERE key = 'moving'; INSERT INTO profiles (name, down_kbps, up_kbps, pool) VALUES ('MV', 3000, 3000, 'p') ON CONFLICT (name) DO NOTHING")
psql("INSERT INTO customers (username, password, profile_id, expires_at) SELECT u, '00000', p.id, now() + interval '9 days' FROM profiles p, unnest(array['mv1','mv2','mv3','mvoff','mvend']) u WHERE p.name = 'MV'; UPDATE customers SET enabled = false WHERE username = 'mvoff'; UPDATE customers SET expires_at = now() - interval '1 day' WHERE username = 'mvend'")
AVP = lambda t, v: bytes([t, len(v) + 2]) + v


def ask(port, code, attrs, wait=1.5):
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); s.bind((NAS, 0)); s.settimeout(wait); auth = os.urandom(16)
    if code == 1:
        user, pw = attrs; b = pw.encode().ljust(16, b'\0'); attrs = AVP(1, user.encode()) + AVP(2, bytes(x ^ y for x, y in zip(b, hashlib.md5(SECRET + auth).digest()))) + AVP(4, socket.inet_aton(NAS)) + AVP(31, b'AA:BB:CC:00:00:01')
    head = struct.pack('>BBH', code, 7, 20 + len(attrs)); auth = auth if code == 1 else hashlib.md5(head + bytes(16) + attrs + SECRET).digest(); s.sendto(head + auth + attrs, ('127.0.0.1', port))
    try: d = s.recv(4096)
    except socket.timeout: return 'silent', b''
    finally: s.close()
    return {2: 'yes', 3: 'no', 5: 'saved'}[d[0]], d


login = lambda user, pw='00000': ask(1812, 1, (user, pw))
report = lambda user, sid, kind, mark=b'', secs=0: ask(1813, 4, AVP(40, struct.pack('>I', kind)) + (AVP(1, user.encode()) if user else b'') + AVP(44, sid.encode()) + AVP(46, struct.pack('>I', secs)) + AVP(4, socket.inet_aton(NAS)) + AVP(5, struct.pack('>I', 9)) + AVP(31, b'AA:BB:CC:00:00:01') + (AVP(25, mark) if mark else b''))[0]
online = lambda u: psql(f"SELECT count(*) FROM online WHERE username = '{u}'")
a = P('moiz', 'correct horse 1'); uid = {u['username']: u['id'] for u in a.get('data')['users']}
move = lambda on, *n: a.post('moved', ids=[uid[x] for x in n], on=on)
kicked = []


def router():
    """Answers like the MikroTik: it knows mv1, and nobody else."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); s.bind((NAS, 1700))
    while True:
        d, back = s.recvfrom(4096); p, names = 20, []
        while p < len(d):
            if d[p] == 1: names.append(d[p + 2:p + d[p + 1]].decode())
            p += d[p + 1]
        kicked.extend(names); h = struct.pack('>BBH', 41 if names == ['mv1'] else 42, d[1], 20); s.sendto(h + hashlib.md5(h + d[4:20] + SECRET).digest(), back)


threading.Thread(target=router, daemon=True).start()
check('not moved: our server stays silent', login('mv1')[0] == 'silent'); check('unknown name: silent, never refused', login('nobody-here')[0] == 'silent')
check('  and no login try is written down', psql("SELECT count(*) FROM auth_log WHERE username IN ('nobody-here', 'mv1')") == '0')
check('NAME@sr works without being moved', login('mv1@sr')[0] == 'yes'); check('NAME@sr with a wrong password is refused', login('mv1@sr', 'bad')[0] == 'no')
check('a report for a customer of the other server is left to it', report('mv1', 's1', 1) == 'silent' and online('mv1') == '0')
check('  also while its customer is unknown here', report('nobody-here', 's2', 3, secs=60) == 'silent')
check('the router says it started: answered, so it is never passed on', report('', 's3', 7) == 'saved')
st, r = move(True, 'mv1', 'mv2'); check('two users moved, the one online is disconnected by name', st == 200 and r['count'] == 2 and r['dropped'] == 1 and not r['warning'] and sorted(kicked) == ['mv1', 'mv2'], (st, r, kicked))
w, d = login('mv1'); check('moved: let in with the same name, and marked as ours', w == 'yes' and AVP(25, MARK) in d); check('moved, wrong password in our list: silent', login('mv1', 'bad')[0] == 'silent')
check('  and written down so the office can see it', psql("SELECT reason FROM auth_log WHERE username = 'mv1' ORDER BY id DESC LIMIT 1") == 'wrong password')
check('reports from before the move stay with the other server', report('mv1', 's1', 3, secs=300) == 'silent' and online('mv1') == '0'); check('reports of our session are saved', report('mv1', 's4', 1, MARK) == 'saved' and online('mv1') == '1')
check('NAME@sr sessions from before this version are still counted', report('mv3@sr', 's5', 3, secs=900) == 'saved' and online('mv3') == '1')
del kicked[:]; report('', 's3', 7); check('a line added at the router closes nothing: the next report opens the session again', online('mv1') == '0' and report('mv1', 's4', 3, MARK, 20) == 'saved' and online('mv1') == '1' and report('mv3@sr', 's5', 3, secs=910) == 'saved'); st, r = move(True, 'mv1', 'mv3'); check('moving someone twice changes nothing, and nobody online here is cut', st == 200 and r['count'] == 1 and not kicked, (r, kicked))
for n in 'mvoff', 'mvend': st, r = move(True, 'mv2', n); check(f'{n}: cannot be moved, because they would have no internet', st == 400 and n in r['error'], r)
del kicked[:]; st, r = move(True, 'mv2'); check('moved earlier but online at the other server: brought back', r['count'] == 1 and kicked == ['mv2'], (r, kicked)); psql("UPDATE customers SET enabled = false WHERE username = 'mv2'"); check('moved and turned off by us: really refused', login('mv2')[0] == 'no')
del kicked[:]; st, r = move(False, 'mv1'); check('sent back: disconnected here', st == 200 and r['count'] == 1 and kicked == ['mv1'], (r, kicked)); check('  then silent again', login('mv1')[0] == 'silent'); check('  and the end of our session is still counted', report('mv1', 's4', 2, MARK, 30) == 'saved' and online('mv1') == '0')
many = psql("WITH x AS (INSERT INTO customers (username, password, profile_id) SELECT 'mvm' || i, 'x', p.id FROM generate_series(1, 51) i, profiles p WHERE p.name = 'MV' RETURNING id) SELECT string_agg(id::text, ',') FROM x"); st, r = a.post('moved', ids=[int(x) for x in many.split(',')], on=True); check('51 at once is refused', st == 400, r)
l = P('looker', 'looker pass 22'); check('others may not move users', l.post('moved', ids=[uid['mv3']], on=False)[0] == 403)
check('the check before the router line says yes', sh('moving') == 'moving is on'); psql("UPDATE settings SET value = '0' WHERE key = 'moving'"); check('  and no when it is off', sh('moving') == 'moving is off'); check('off: unknown names are refused, as before', login('nobody-here')[0] == 'no')
psql("DELETE FROM customers WHERE username LIKE 'mv%'; DELETE FROM auth_log WHERE username LIKE 'mv%' OR username = 'nobody-here'; UPDATE settings SET value = '1' WHERE key = 'moving'"); end()
