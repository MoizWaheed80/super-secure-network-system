"""Pretends to be the MikroTik and checks the whole server. Needs a fresh test install with router 127.0.0.2, never the live server.
Run as root: python3 pretend_router.py"""
import hashlib, hmac, os, re, socket, struct, subprocess, sys, tempfile, threading, time
from Crypto.Cipher import DES
from Crypto.Hash import MD4

NAS = '127.0.0.2'
def run(*a, stdin=None): return subprocess.run(['superradius', *a], capture_output=True, text=True, input=stdin)
def psql(q): return subprocess.run(['runuser', '-u', 'postgres', '--', 'psql', '-qtAX', 'superradius', '-c', q], capture_output=True, text=True, cwd='/').stdout.strip()
psql("UPDATE settings SET value = '0' WHERE key = 'moving'")   # moving customers has its own check, moving_check.py
SECRET = run('router', 'secret', NAS).stdout.strip().encode()
AVP = lambda t, v: bytes([t, len(v) + 2]) + v
VSA = lambda vendor, t, v: AVP(26, struct.pack('>I', vendor) + bytes([t, len(v) + 2]) + v)
u32 = lambda n: struct.pack('>I', n)
ident = [0]

def send(port, code, attrs, auth=None, timeout=3, sock=None):
    ident[0] = (ident[0] + 1) % 256; i = ident[0]
    if code == 1:
        auth = auth or os.urandom(16)
        body = attrs + AVP(80, bytes(16)); n = 20 + len(body)
        head = struct.pack('>BBH', 1, i, n) + auth
        pkt = head + attrs + AVP(80, hmac.new(SECRET, head + body, hashlib.md5).digest())
    else:
        head = struct.pack('>BBH', code, i, 20 + len(attrs))
        pkt = head + hashlib.md5(head + bytes(16) + attrs + SECRET).digest() + attrs
    s = sock or socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        if not sock: s.bind((NAS, 0))
        s.settimeout(timeout); s.sendto(pkt, ('127.0.0.1', port))
        try: data = s.recv(4096)
        except socket.timeout: return None, {}
    finally:
        if not sock: s.close()
    if code == 1: assert hashlib.md5(data[:4] + auth + data[20:] + SECRET).digest() == data[4:20], 'reply not signed with the secret'
    out, p = {}, 20
    while p < len(data):
        t, l = data[p], data[p + 1]; v = data[p + 2:p + l]; p += l
        if t == 26: t, v = (struct.unpack('>I', v[:4])[0], v[4]), v[6:]
        out[t] = v
    return data[0], out

def pap(user, pw, auth):
    b = pw.encode(); b += bytes(-len(b) % 16); out, prev = b'', auth
    for k in range(0, len(b), 16):
        prev = bytes(x ^ y for x, y in zip(b[k:k + 16], hashlib.md5(SECRET + prev).digest())); out += prev
    return AVP(2, out)
def chap(user, pw, auth): return AVP(3, b'\x07' + hashlib.md5(b'\x07' + pw.encode() + auth).digest())
def mschap2(user, pw, auth):
    peer, chal = os.urandom(16), os.urandom(16)
    c8 = hashlib.sha1(peer + chal + user.encode()).digest()[:8]
    nt = MD4.new(pw.encode('utf-16le')).digest() + bytes(5)
    def key(k): n = int.from_bytes(k, 'big'); return bytes(((n >> (49 - 7 * i)) & 127) << 1 for i in range(8))
    resp = b''.join(DES.new(key(nt[i:i + 7]), DES.MODE_ECB).encrypt(c8) for i in (0, 7, 14))
    return VSA(311, 11, chal) + VSA(311, 25, b'\x01\x00' + peer + bytes(8) + resp)

def login(user, pw, mac='AA:BB:CC:00:00:01', how=pap, **k):
    auth = os.urandom(16)
    base = AVP(1, user.encode()) + AVP(4, socket.inet_aton(NAS)) + AVP(6, u32(2)) + AVP(7, u32(1)) + AVP(5, u32(15728640)) + AVP(61, u32(15)) + AVP(31, mac.encode()) + AVP(30, b'pppoe-main') + AVP(87, b'ether1')
    return send(1812, 1, base + how(user, pw, auth), auth, **k)
def acct(kind, user, sid, secs=0, up=0, down=0, mac='AA:BB:CC:00:00:01', ip='100.64.0.5', **k):
    a = AVP(40, u32({'Start': 1, 'Stop': 2, 'Update': 3, 'On': 7}[kind])) + AVP(4, socket.inet_aton(NAS)) + AVP(44, sid.encode())
    if kind != 'On': a += AVP(1, user.encode()) + AVP(5, u32(1)) + AVP(8, socket.inet_aton(ip)) + AVP(31, mac.encode()) + AVP(30, b'pppoe-main') + AVP(46, u32(secs)) + AVP(42, u32(up % 2**32)) + AVP(52, u32(up >> 32)) + AVP(43, u32(down % 2**32)) + AVP(53, u32(down >> 32))
    if kind == 'Stop': a += AVP(49, u32(1))
    return send(1813, 4, a, **k)[0]

fails = 0
def check(name, ok, detail=''):
    global fails; fails += not ok; print(('PASS ' if ok else 'FAIL ') + name + ('' if ok else f'   {detail}'), flush=True)

RATE, POOL, IP, TIMEOUT, INTERIM = (14988, 8), 88, 8, 27, 85
if psql('SELECT count(*) FROM customers') not in ('0',) and '--again' not in sys.argv: sys.exit('This database has customers. Use a fresh test install.')
psql('TRUNCATE customers, sessions, usage_daily, auth_log, invoices, activations, journal CASCADE')
psql("DELETE FROM panel_users WHERE role = 'manager'; DELETE FROM panel_tries; DELETE FROM profiles")
run('setting', 'interim_seconds', '300')
run('profile', 'set', 'Home 10', '--down', '10', '--up', '5', '--pool', 'pool-main', '--price', '1800'); run('profile', 'set', 'Home 20', '--down', '20', '--up', '20')

# --- importing ---
def csvfile(text): f = tempfile.NamedTemporaryFile('w', suffix='.csv', delete=False); f.write(text); f.close(); return f.name
good = csvfile('Username,Password,Profile,Expiration,First Name,Last Name,Static IP\nAli.Khan,"pa ss,1",Home 10,2099-01-31,Ali,Khan,\nsara,s3cret,home 20,2099-01-31 10:00:00,Sara,Dar,100.64.9.9\nlate,late1,Home 10,2020-01-01,,,\no\'brien+1,q\'"\\x,Home 10,2099-01-31,,,\ntest@sr,abc,Home 10,2099-01-31,,,\n')
r = run('import', good); check('import: a trial run saves nothing', 'Nothing was saved' in r.stdout and psql('SELECT count(*) FROM customers') == '0', r.stdout + r.stderr)
r = run('import', good, '--apply'); check('import: saves 5 customers', psql('SELECT count(*) FROM customers') == '5', r.stdout + r.stderr)
r = run('import', csvfile('username,profile,expiration\nali.khan,Home 10,2099-01-31\nnopass,Home 10,2099-01-31\n'), '--no-passwords', '--apply')
check('import: without passwords, customers show, saved passwords stay, and no one gets in with an empty one', psql("SELECT password IS NULL FROM customers WHERE username='nopass'") == 't' and psql("SELECT password FROM customers WHERE username='ali.khan'") == 'pa ss,1' and all(login('nopass', w)[0] != 2 for w in ('', 'x')) and login('ali.khan', 'pa ss,1')[0] == 2, r.stdout + r.stderr)
psql("DELETE FROM customers WHERE username='nopass'")
r = run('import', csvfile('username,password,profile,expiration\nx1,****,Home 10,2099-01-01\nx2,p,Nope,2099-01-01\nx3,p,Home 10,03/04/2099\nx4,p,Home 10,2099-01-01\n'), '--apply')
check('import: hidden passwords, unknown profiles and unclear dates stop it', r.returncode and '3 lines have a problem' in r.stdout and psql("SELECT count(*) FROM customers WHERE username LIKE 'x%'") == '0', r.stdout + r.stderr)

# --- logins ---
for name, how in (('PAP', pap), ('CHAP', chap), ('MS-CHAPv2', mschap2)):
    c, a = login('ali.khan', 'pa ss,1', how=how)
    check(f'login: {name} accepted with speed 5 up, 10 down, pool and report interval', c == 2 and a.get(RATE) == b'5000k/10000k' and a.get(POOL) == b'pool-main' and a.get(INTERIM) == u32(300) and 80 in a, (c, a))
    c, a = login('ali.khan', 'wrong', how=how); check(f'login: {name} wrong password refused', c == 3, (c, a))
check('login: capital letters in the username do not matter', login('ALI.khan', 'pa ss,1')[0] == 2)
c, a = login('sara', 's3cret'); check('login: static address given', a.get(IP) == socket.inet_aton('100.64.9.9') and POOL not in a, a)
left = int.from_bytes(a.get(TIMEOUT, b''), 'big'); check('login: session ends at expiry (capped at the router limit)', left == 2000000000, left)
psql("UPDATE customers SET expires_at = now() + interval '90 minutes' WHERE username='sara'"); left = int.from_bytes(login('sara', 's3cret')[1].get(TIMEOUT, b''), 'big'); check('login: 90 minutes left gives 5400 seconds', 5395 <= left <= 5400, left)
check('login: odd characters in name and password', login("o'brien+1", 'q\'"\\x')[0] == 2, psql('SELECT username, reason FROM auth_log ORDER BY id DESC LIMIT 1'))
check('login: test@sr style name', login('test@sr', 'abc')[0] == 2)
check('login: database trick in the username is harmless', login("x' OR '1'='1", 'x')[0] == 3 and login("'); DROP TABLE auth_log;--", 'x')[0] == 3 and psql('SELECT count(*)>0 FROM auth_log') == 't')
check('login: expired refused', login('late', 'late1')[0] == 3 and psql("SELECT reason FROM auth_log WHERE username='late' ORDER BY id DESC LIMIT 1") == 'expired')
run('setting', 'expired_pool', 'pool-expired'); c, a = login('late', 'late1')
check('login: expired customer let into the slow pool when that is switched on', c == 2 and a.get(POOL) == b'pool-expired' and a.get(RATE) == b'256k/256k' and TIMEOUT not in a, (c, a)); run('setting', 'expired_pool', '')
run('customer', 'disable', 'sara'); check('login: disabled refused', login('sara', 's3cret')[0] == 3); run('customer', 'enable', 'sara')
psql("UPDATE customers SET mac_lock='11:22:33:44:55:66' WHERE username='sara'"); check('login: locked to one device', login('sara', 's3cret')[0] == 3 and login('sara', 's3cret', mac='11:22:33:44:55:66')[0] == 2)

# --- usage ---
G = 2**30; day = lambda u: psql(f"SELECT up_bytes||'/'||down_bytes FROM usage_daily WHERE username='{u}'")
check('usage: start saved', acct('Start', 'Ali.Khan', 's1') == 5 and '1 online' in run('online').stdout)
acct('Update', 'ali.khan', 's1', 300, G, 6 * G); acct('Update', 'ali.khan', 's1', 300, G, 6 * G)
check('usage: 6 GB (above the 4 GB counter) and a repeated report counted once', day('ali.khan') == f'{G}/{6*G}', day('ali.khan'))
check('login: second device refused while online', login('ali.khan', 'pa ss,1', mac='AA:AA:AA:AA:AA:AA')[0] == 3)
check('login: same device can reconnect', login('ali.khan', 'pa ss,1')[0] == 2)
acct('Start', 'ali.khan', 's2'); check('usage: reconnecting closes the old session', psql("SELECT count(*) FROM online WHERE username='ali.khan'") == '1')
acct('Stop', 'ali.khan', 's1', 400, 2 * G, 8 * G); acct('Update', 'ali.khan', 's2', 100, 0, G)
check('usage: late stop report still counted', day('ali.khan') == f'{2*G}/{9*G}', day('ali.khan'))
psql("UPDATE sessions SET updated_at=now()-interval '1 hour' WHERE session_id='s2'"); run('maintain'); gone = psql("SELECT cause FROM sessions WHERE session_id='s2'"); acct('Update', 'ali.khan', 's2', 150, 0, 2 * G)
check('usage: silent session closed, and reopened if the router reports it again', gone == 'Lost' and psql("SELECT stopped_at IS NULL FROM sessions WHERE session_id='s2'") == 't' and day('ali.khan') == f'{2*G}/{10*G}', (gone, day('ali.khan')))
acct('Start', 'sara', 'again', mac='AA:BB:CC:00:00:77'); acct('Stop', 'sara', 'again', 5, 1, 1, mac='AA:BB:CC:00:00:77'); acct('Start', 'sara', 'again', mac='AA:BB:CC:00:00:77')
late = psql("SELECT count(*) FROM online WHERE username='sara'"); psql("UPDATE sessions SET stopped_at = now() - interval '40 seconds' WHERE session_id='again'"); acct('Start', 'sara', 'again', mac='AA:BB:CC:00:00:77')
check('usage: a restarted router that reuses a session number shows the customer online, and a late repeat does not', late == '0' and psql("SELECT count(*) FROM online WHERE username='sara'") == '1', late)
acct('Stop', 'sara', 'again', 5, 1, 1, mac='AA:BB:CC:00:00:77')
psql("UPDATE sessions SET started_at=now()-interval '2 days' WHERE session_id='s2'"); acct('Start', 'ali.khan', 's2')
check('usage: a reused session number starts a new record', psql("SELECT count(*) FROM sessions WHERE session_id='s2'") == '2')
acct('On', '', 'boot'); check('usage: router restart closes everything', psql('SELECT count(*) FROM online') == '0')

# --- disconnect ---
acct('Start', 'ali.khan', 's9'); got = {}
def router():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); s.bind((NAS, 1700)); s.settimeout(8); d, who = s.recvfrom(4096)
    got['ok'] = d[0] == 40 and hashlib.md5(d[:4] + bytes(16) + d[20:] + SECRET).digest() == d[4:20] and b's9' in d
    h = struct.pack('>BBH', 41, d[1], 20); s.sendto(h + hashlib.md5(h + d[4:20] + SECRET).digest(), who); s.close()
t = threading.Thread(target=router); t.start(); time.sleep(.3); r = run('disconnect', 'ali.khan'); t.join()
check('disconnect: signed request reaches the router on port 1700', got.get('ok') and 'was disconnected' in r.stdout, r.stdout + r.stderr)
r = run('test', 'ali.khan'); check('test command shows why a login would be refused', 'already online' in r.stdout, r.stdout + r.stderr)
r = run('test', 'test@sr'); check('test command shows an accepted login', 'ACCEPTED' in r.stdout and '5000k/10000k' in r.stdout, r.stdout + r.stderr)
r = run('backup'); check('backup saved', 'Saved' in r.stdout and os.path.getsize(r.stdout.split()[-1]) > 1000, r.stdout + r.stderr)

psql("UPDATE customers SET username='zoë' WHERE username='sara'"); check('login: accented name', login('zoë', 's3cret', mac='11:22:33:44:55:66')[0] == 2)

# --- everyone reconnects at once, as after a power cut ---
psql("INSERT INTO customers (username,password,profile_id,expires_at) SELECT 'load'||g, 'pw'||g, (SELECT min(id) FROM profiles), now()+interval '20 days' FROM generate_series(1,1500) g")
slow, lost, lock = [], [], threading.Lock(); q = list(range(1, 1501))
def worker():
    while True:
        with lock:
            if not q: return
            n = q.pop()
        m = f'02:00:00:00:{n >> 8:02X}:{n & 255:02X}'; t0 = time.time(); c, _ = login(f'load{n}', f'pw{n}', mac=m, how=mschap2); t1 = time.time() - t0
        ok = c == 2 and acct('Start', f'load{n}', f'L{n}', mac=m, ip=f'100.64.{n >> 8}.{n & 255}') == 5
        with lock: slow.append(t1); ok or lost.append(n)
t0 = time.time(); ts = [threading.Thread(target=worker) for _ in range(100)]; [t.start() for t in ts]; [t.join() for t in ts]; took = time.time() - t0
slow.sort(); check(f'load: 1500 logins and starts in {took:.1f}s, slowest login {slow[-1]*1000:.0f} ms (router waits 3000 ms)', not lost and slow[-1] < 3, f'{len(lost)} failed')
check('load: 1500 shown online', psql("SELECT count(*) FROM online WHERE username LIKE 'load%'") == '1500')

# --- database down: no answer, so the router can try Daddy SAS ---
subprocess.run(['pg_ctlcluster', '16', 'main', 'stop', '-m', 'fast'])
c, _ = login('test@sr', 'abc', timeout=4); check('database down: server stays silent instead of refusing', c is None, c)
check('database down: usage report not acknowledged', acct('Update', 'load1', 'L1', 10, timeout=4) is None)
subprocess.run(['pg_ctlcluster', '16', 'main', 'start'])
ok = False
for _ in range(8):
    time.sleep(1.5); ok = login('test@sr', 'abc')[0] == 2
    if ok: break
check('database back: logins work again by themselves', ok)
print('\nALL PASSED' if not fails else f'\n{fails} FAILED'); sys.exit(bool(fails))
