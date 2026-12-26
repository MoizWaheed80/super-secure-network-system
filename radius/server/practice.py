#!/usr/bin/python3
"""Practice test in one go: our server, a practice MikroTik and a practice customer, all inside this computer.
Usage: sudo python3 practice.py    It talks to no other device on your network."""
import getpass, hashlib, os, re, secrets, shutil, socket, subprocess, sys, tempfile, time, urllib.request, zipfile

HERE = os.path.dirname(os.path.realpath(__file__))
VERSION, SUM = '7.25.2', 'b0df0acb3f2070fb94d9e30bd8a8566bb622034786bb4f759f837cf2aa05bacb'
LINK, US, ROUTER = 'srpractice', '192.168.77.1', '192.168.77.2'
KEEP, MARK = '/var/lib/superradius-practice', '/etc/superradius/practice'
machines = []


def stop(message):
    sys.exit(f'\nSTOPPED: {message}')


def sh(*a, check=True, **k):
    r = subprocess.run(a, capture_output=True, text=True, **k)
    if check and r.returncode:
        stop(f"this step did not work: {' '.join(a[:3])}\n{(r.stderr or r.stdout).strip()[-600:]}")
    return r.stdout


def sql(q):
    return sh('runuser', '-u', 'postgres', '--', 'psql', '-qtAX', 'superradius', '-c', q, cwd='/').strip()


def wait(what, seconds):
    end = time.time() + seconds
    while time.time() < end:
        got = what()
        if got:
            return got
        time.sleep(1)


class MikroTik:
    """A practice MikroTik, typed to through its own screen cable (serial port)."""
    def __init__(self, name, image, *cards):
        disk, self.name = f'{KEEP}/{name}.img', name
        shutil.copy(image, disk)
        self.path, self.password = f'{KEEP}/{name}.sock', secrets.token_hex(8)
        if os.path.exists(self.path):
            os.unlink(self.path)
        fast = ['-accel', 'kvm'] if os.path.exists('/dev/kvm') else []
        self.p = subprocess.Popen(['qemu-system-x86_64', *fast, '-accel', 'tcg', '-m', '256', '-display', 'none', '-monitor', 'none', '-drive', f'file={disk},format=raw,if=virtio', '-serial', f'unix:{self.path},server=on,wait=off', *cards], stdout=subprocess.DEVNULL, stderr=open(f'{KEEP}/{name}.log', 'w'))
        machines.append(self)

    def read(self, seconds, until, quiet=0.0):
        """What the screen shows once it matches and nothing more came for `quiet` seconds."""
        out, end, last = '', time.time() + seconds, time.time()
        self.s.settimeout(0.3)
        while time.time() < end:
            try:
                got = self.s.recv(65536).decode('utf8', 'replace')
            except socket.timeout:
                got = None
            if got == '':
                stop(f'the practice {self.name} stopped by itself. See {KEEP}/{self.name}.log')
            if got:
                out += got; last = time.time()
                if '\x1b[6n' in got:
                    self.s.send(b'\x1b[24;200R')
            clean = re.sub(r'\x1b\[[0-9;?]*[A-Za-z]|\x1bZ', '', out).replace('\r', '')
            if time.time() - last >= quiet and re.search(until, clean[-300:]):
                return clean
        return None

    def sign_in(self):
        if not wait(lambda: os.path.exists(self.path) or self.p.poll() is not None, 20) or self.p.poll() is not None:
            stop(f"the practice {self.name} did not start: {open(f'{KEEP}/{self.name}.log').read()[-300:]}")
        self.s = socket.socket(socket.AF_UNIX); self.s.connect(self.path)
        end = time.time() + 900
        while time.time() < end:   # answer the question on the screen, only after the screen has stopped changing
            t = self.read(20, r'[Ll]ogin: ?$|assword: ?$|\[Y/n\]: ?$|password> ?$|\] > ?$', 2)
            asked = (t or '').rstrip()
            if asked.endswith('] >'):
                return self.settle()
            self.s.send(b'admin+ct200w\r' if asked.lower().endswith('login:') else b'n' if '[Y/n]' in asked[-10:] else (self.password + '\r').encode() if asked.endswith('password>') else b'\r')
        stop(f'could not sign in to the practice {self.name} in 15 minutes.')

    def settle(self):
        """Clears anything half typed, then waits until the MikroTik answers a word made up just now."""
        for _ in range(6):
            word = secrets.token_hex(4)
            self.s.send(f'\x03:put "{word}"\r'.encode())
            if self.read(30, rf'\n{word}\n[^\n]*\] > ?$', 0.5):
                return
        stop(f'the practice {self.name} does not answer.')

    def run(self, line, seconds=90):
        self.s.send((line + '\r').encode())
        t = self.read(seconds, r'\n.*\] > ?$', 0.5)
        if t is None or re.search(r'failure:|bad command|syntax error|expected end of command|input does not match', t):
            stop(f'the practice {self.name} did not accept a command:\n{line.split(" secret=")[0].split(" password=")[0]}\n{(t or "no answer")[-300:]}')
        self.settle()
        return t


def prepare():
    if os.geteuid():
        stop('start it with sudo: sudo python3 practice.py')
    release = open('/etc/os-release').read()
    if 'VERSION_ID="24.04"' not in release or '\nID=ubuntu' not in release:
        stop('this needs Ubuntu 24.04.')
    if not os.path.isdir('/run/systemd/system'):
        stop('Ubuntu cannot start services by itself here. In PowerShell run: wsl --update   then: wsl --shutdown   then open Ubuntu and run this again.')
    if os.path.exists('/etc/superradius/config.ini') and not os.path.exists(MARK):
        stop('our server is already installed here for real use. Run the practice on another computer.')
    if '192.168.77.' in sh('ip', 'route') and LINK not in sh('ip', 'route'):
        stop('your network already uses 192.168.77.x, so the practice cannot use it. Tell Claude.')
    os.makedirs(KEEP, mode=0o700, exist_ok=True); os.makedirs('/etc/superradius', mode=0o700, exist_ok=True); open(MARK, 'w').close()


def link():
    if not os.path.exists('/dev/net/tun'):
        sh('modprobe', 'tun')
    sh('ip', 'link', 'del', LINK, check=False)
    sh('ip', 'tuntap', 'add', LINK, 'mode', 'tap'); sh('ip', 'addr', 'add', US + '/24', 'dev', LINK); sh('ip', 'link', 'set', LINK, 'up')


def fetch():
    image = f'{KEEP}/chr-{VERSION}.img'
    if os.path.exists(image):
        return image
    try:
        data = urllib.request.urlopen(f'https://download.mikrotik.com/routeros/{VERSION}/chr-{VERSION}.img.zip', timeout=120).read()
    except OSError as e:
        stop(f'could not download the practice MikroTik ({e}). Check your internet and run this again.')
    if hashlib.sha256(data).hexdigest() != SUM:
        stop('the MikroTik download is damaged or has changed. Run this again. If it stays the same, tell Claude.')
    with tempfile.NamedTemporaryFile(dir=KEEP) as f:
        f.write(data); f.flush()
        with zipfile.ZipFile(f.name) as z:
            z.extract(f'chr-{VERSION}.img', KEEP)
    return image


def install():
    env = {**os.environ, 'DEBIAN_FRONTEND': 'noninteractive'}
    sh('apt-get', 'update', '-q', env=env); sh('apt-get', 'install', '-y', '-q', '--no-install-recommends', 'qemu-system-x86', 'iproute2', 'kmod', env=env)
    link(); sh('bash', f'{HERE}/install.sh', ROUTER, env=env)
    sql("UPDATE settings SET value = '0' WHERE key = 'moving'")   # here is no other server, so every customer is ours


def online():
    return sql("SELECT host(ip) FROM online WHERE username = 'test' LIMIT 1")


def main():
    print('Practice test. This takes 3 to 15 minutes. Your real router is not used.\n')
    prepare(); print('1/5 Installing our server…', flush=True); install()
    if not sql('SELECT 1 FROM panel_users LIMIT 1'):
        print('\nMake your sign-in for the app. The username is admin. The password does not show while you type.')
        while subprocess.run(['superradius', 'panel-user', 'add', 'admin']).returncode:
            print('Please try again.')
        print()
    print('2/5 Getting the practice MikroTik…', flush=True); image = fetch()
    print('3/5 Starting the practice MikroTik and one customer. This is the slow part…', flush=True)
    wire = f'{KEEP}/wire'
    for f in (wire + '1', wire + '2'):
        if os.path.exists(f):
            os.unlink(f)
    ends = [f'dgram,id=c,local.type=unix,local.path={wire}{a},remote.type=unix,remote.path={wire}{b}' for a, b in ((1, 2), (2, 1))]
    router = MikroTik('router', image, '-netdev', f'tap,id=s,ifname={LINK},script=no,downscript=no', '-device', 'virtio-net-pci,netdev=s,mac=02:00:00:00:77:02', '-netdev', ends[0], '-device', 'virtio-net-pci,netdev=c,mac=02:00:00:00:77:03')
    home = MikroTik('customer', image, '-netdev', ends[1], '-device', 'virtio-net-pci,netdev=c,mac=02:00:00:00:77:04')
    router.sign_in(); home.sign_in()

    print('4/5 Connecting the MikroTik to our server…', flush=True)
    secret, password = sh('superradius', 'router', 'secret', ROUTER).split()[-1], secrets.token_hex(6)
    sql("UPDATE sessions SET stopped_at = now(), cause = 'Practice ended' WHERE username = 'test' AND stopped_at IS NULL")   # left open by an earlier practice
    sql(f"INSERT INTO profiles (name, down_kbps, up_kbps, pool) VALUES ('Test', 500, 500, 'pool-test') ON CONFLICT (name) DO UPDATE SET down_kbps = 500, up_kbps = 500, pool = 'pool-test'")
    sql(f"INSERT INTO customers (username, password, profile_id, full_name, expires_at) SELECT 'test', '{password}', id, 'Practice customer', now() + interval '30 days' FROM profiles WHERE name = 'Test' ON CONFLICT (username) DO UPDATE SET password = excluded.password, profile_id = excluded.profile_id, expires_at = excluded.expires_at, enabled = true")
    for line in (f'/ip address add address={ROUTER}/24 interface=ether1', '/ip pool add name=pool-test ranges=10.99.0.10-10.99.0.200', '/ppp profile add name=practice local-address=10.99.0.1',
                 f'/radius add service=ppp address={US} secret={secret} timeout=3s', '/radius incoming set accept=yes port=1700', '/ppp aaa set use-radius=yes accounting=yes interim-update=5m',
                 '/interface pppoe-server server add service-name=practice interface=ether2 default-profile=practice disabled=no', '/tool bandwidth-server set enabled=yes authenticate=no'):
        router.run(line)
    home.run(f'/interface pppoe-client add name=line interface=ether1 service-name=practice user=test password={password} disabled=no')

    print('5/5 Checking…\n', flush=True); bad = 0

    def check(name, ok):
        nonlocal bad; bad += not ok; print(('  OK      ' if ok else '  FAILED  ') + name, flush=True); return ok
    address = wait(online, 180)
    if check('The MikroTik asked our server, and the customer got online', bool(address)):
        check(f'The customer got an address from the plan ({address})', address.startswith('10.99.0.'))
        t = home.run('/tool bandwidth-test address=10.99.0.1 direction=receive duration=15s protocol=tcp', 60)
        speeds = [float(n) * {'k': 1, 'M': 1000}.get(u, 0.001) for n, u in re.findall(r'rx-10-second-average: ([\d.]+)([kM]?)bps', t)]
        check(f'The speed limit works (plan 500 kbps, measured {speeds[-1]:.0f} kbps)' if speeds else 'The speed limit works', bool(speeds) and 300 < speeds[-1] < 600)
        key = sql("SELECT max(id) FROM sessions WHERE username = 'test'")
        sh('superradius', 'disconnect', 'test', check=False)
        check('Our server can disconnect the customer', bool(wait(lambda: sql(f'SELECT 1 FROM sessions WHERE id = {key} AND stopped_at IS NOT NULL'), 20)))
        check('The internet use was saved', int(sql(f'SELECT down_bytes FROM sessions WHERE id = {key}') or 0) > 300_000)
        check('The customer comes back by itself', bool(wait(online, 180)))
        off = sql("UPDATE customers SET enabled = false WHERE username = 'test' RETURNING now()").splitlines()[0]; sh('superradius', 'disconnect', 'test', check=False)
        refused = wait(lambda: sql("SELECT 1 FROM auth_log WHERE username = 'test' AND NOT accepted AND reason = 'disabled' AND at >= '" + off + "' LIMIT 1"), 180)
        check('A customer who is turned off cannot connect', bool(refused) and not online())
        sql("UPDATE customers SET enabled = true WHERE username = 'test'")
        check('A customer who is turned on again can connect', bool(wait(online, 180)))
    else:
        print(sh('superradius', 'log', check=False)[-800:])
    windows = 'microsoft' in open('/proc/version').read().lower()
    print('\n' + (f'{bad} checks FAILED. Copy everything above and send it to Claude.' if bad else 'EVERYTHING WORKS. Our server and MikroTik understand each other.'))
    print(f"\nOpen the app in your browser: https://{'localhost' if windows else sh('hostname', '-I').split()[0]}\nThe browser warns once, because this is a practice server. Choose Advanced, then Continue.\nUsername: admin")
    input('\nLeave this window open while you look around. Press Enter here to finish. ')
    return bad


if __name__ == '__main__':
    code = 1
    try:
        code = main()
    except (KeyboardInterrupt, EOFError):
        print('\nStopped.')
    finally:
        for m in machines:
            m.p.terminate(); m.p.wait()
        if os.geteuid() == 0:
            subprocess.run(['ip', 'link', 'del', LINK], capture_output=True)
    sys.exit(bool(code))
