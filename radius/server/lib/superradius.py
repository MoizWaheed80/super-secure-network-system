#!/usr/bin/python3.12
"""Super Radius: customers, routers and sessions from the command line. Run with sudo."""
import argparse, base64, configparser, csv, datetime as dt, getpass, hashlib, ipaddress, os, re, secrets, shutil, subprocess, sys, tempfile, time, zipfile
import xml.etree.ElementTree as ET
from decimal import Decimal
import psycopg2, psycopg2.extras

CONFIG, BACKUPS, DOWNLOADS = '/etc/superradius/config.ini', '/var/backups/superradius', '/var/lib/superradius'


class Stop(Exception):
    pass


def config(section, key):
    c = configparser.ConfigParser(interpolation=None)
    if not c.read(CONFIG):
        raise Stop('Run this with sudo, on the machine where Super Radius is installed.')
    return c[section][key]


def table(rows, heads):
    if not rows:
        print('Nothing to show.')
        return
    rows = [['' if v is None else str(v) for v in r] for r in rows]
    w = [max(len(x[i]) for x in rows + [heads]) for i in range(len(heads))]
    for r in [heads, ['-' * n for n in w]] + rows:
        print('  '.join(v.ljust(n) for v, n in zip(r, w)).rstrip())


def size(n):
    for unit in ('B', 'KB', 'MB', 'GB'):
        if n < 1024:
            return f'{n:.1f} {unit}' if unit != 'B' else f'{n} B'
        n /= 1024
    return f'{n:.1f} TB'


def when(v):
    return v.strftime('%Y-%m-%d %H:%M') if v else 'never'


def one(db, sql, args=()):
    db.execute(sql, args)
    return db.fetchone()


def customer(db, name):
    c = one(db, 'SELECT c.*, p.name AS profile, p.up_kbps, p.down_kbps FROM customers c JOIN profiles p ON p.id=c.profile_id WHERE username=%s', (name.strip().lower(),))
    if not c:
        raise Stop(f'There is no customer called {name}.')
    return c


def mac(v):
    h = re.sub(r'[^0-9a-fA-F]', '', v).upper()
    if len(h) != 12:
        raise ValueError(f'"{v}" is not a MAC address')
    return ':'.join(h[i:i + 2] for i in range(0, 12, 2))


FORMATS = ['%Y-%m-%d %H:%M:%S', '%Y-%m-%d %H:%M', '%Y-%m-%dT%H:%M:%S', '%Y-%m-%d %I:%M:%S %p', '%Y-%m-%d %I:%M %p', '%Y-%m-%d', '%d %b %Y', '%d-%b-%Y', '%d %b %Y %H:%M']


def date(v, fmt=None):
    """A date without a time lasts until the end of that day."""
    for f in [fmt] if fmt else FORMATS:
        try:
            d = dt.datetime.strptime(v.strip(), f)
            return d if '%H' in f or '%I' in f else d.replace(hour=23, minute=59, second=59)
        except ValueError:
            pass
    raise ValueError(f'the date "{v}" is not clear. Use 2027-01-31, or say the order with --date-format')


def radclient(target, kind, secret, attrs):
    """The secret goes through a private file, so it never shows in the process list."""
    with tempfile.NamedTemporaryFile('w') as f:
        f.write(secret + '\n'); f.flush()
        text = ''.join(f'{k} = "{str(v).translate(str.maketrans({chr(92): chr(92) * 2, chr(34): chr(92) + chr(34)}))}"\n' for k, v in attrs.items())
        return subprocess.run(['radclient', '-x', '-r', '2', '-t', '3', '-S', f.name, target, kind], input=text, capture_output=True, text=True).stdout


def hash_password(password):
    salt = os.urandom(16)
    return 'scrypt$' + base64.b64encode(salt).decode() + '$' + base64.b64encode(hashlib.scrypt(password.encode(), salt=salt, n=2**15, r=8, p=1, maxmem=2**26)).decode()


def restart_radius():
    if os.path.isdir('/run/systemd/system'):
        subprocess.run(['systemctl', 'restart', 'freeradius'], check=True)


# ---- commands ----

def router(db, a):
    if a.action == 'list':
        db.execute('SELECT shortname, nasname, coa_port FROM nas ORDER BY id')
        return table(db.fetchall(), ['Name', 'Address', 'Disconnect port'])
    if not a.address:
        raise Stop('Add the router address, for example 192.168.56.2')
    ipaddress.ip_address(a.address)
    row = one(db, 'SELECT * FROM nas WHERE nasname=%s', (a.address,))
    if a.action == 'secret':
        if not row:
            raise Stop('That router is not added yet.')
        print(row['secret'])
    elif a.action == 'remove':
        db.execute('DELETE FROM nas WHERE nasname=%s', (a.address,))
        db.connection.commit(); restart_radius(); print('Removed.')
    elif a.action == 'through':   # the same secret for the router and for the PC that passes its messages on
        if not row or not a.via:
            raise Stop('Add the router first, then: superradius router through ROUTER --via PC_ADDRESS')
        db.execute('INSERT INTO nas (nasname, shortname, secret, coa_port) VALUES (%s,%s,%s,%s) ON CONFLICT (nasname) DO UPDATE SET secret=excluded.secret', (str(ipaddress.ip_address(a.via)), 'through-pc', row['secret'], row['coa_port']))
        db.connection.commit(); restart_radius(); print('Saved.')
    elif row and a.action == 'add':
        raise Stop('That router is already added.')
    elif not row:
        db.execute('INSERT INTO nas (nasname, shortname, secret, coa_port) VALUES (%s,%s,%s,%s)', (a.address, a.name or a.address, secrets.token_hex(16), a.coa_port))
        db.connection.commit()
        if a.action == 'add':
            restart_radius(); print(f'Added. See its secret with: sudo superradius router secret {a.address}')


def profile(db, a):
    if a.action == 'list':
        db.execute('SELECT p.name, p.down_kbps, p.up_kbps, p.pool, p.price, count(c.id) FROM profiles p LEFT JOIN customers c ON c.profile_id=p.id GROUP BY p.id ORDER BY p.down_kbps')
        return table(db.fetchall(), ['Profile', 'Download kbps', 'Upload kbps', 'Pool', 'Price', 'Customers'])
    if not a.name or not a.down:
        raise Stop('Example: superradius profile set "Home 10" --down 10 --up 10 --pool pool1 --price 1800')
    db.execute('''INSERT INTO profiles (name, down_kbps, up_kbps, pool, price) VALUES (%s,%s,%s,%s,%s) ON CONFLICT (name) DO UPDATE
                  SET down_kbps=excluded.down_kbps, up_kbps=excluded.up_kbps, pool=coalesce(excluded.pool, profiles.pool), price=coalesce(%s, profiles.price)''',
               (a.name.strip(), round(a.down * 1000), round((a.up or a.down) * 1000), a.pool, a.price or 0, a.price))
    print('Saved. Customers who are online get the new speed when they next connect.')


def customers(db, a):
    if a.action == 'list':
        db.execute('SELECT username, full_name, p.name, enabled, expires_at FROM customers c JOIN profiles p ON p.id=profile_id WHERE deleted_at IS NULL ORDER BY username')
        return table([[r[0], r[1], r[2], 'yes' if r[3] else 'no', when(r[4])] for r in db.fetchall()], ['Username', 'Name', 'Profile', 'Enabled', 'Expires'])
    if not a.username:
        raise Stop('Add the username.')
    name = a.username.strip().lower()
    if a.action == 'add':
        if not a.profile:
            raise Stop('Add the profile, for example --profile "Home 10"')
        p = one(db, 'SELECT id FROM profiles WHERE name=%s', (a.profile,))
        if not p:
            raise Stop(f'There is no profile called {a.profile}.')
        password = getpass.getpass('Password for this customer: ')
        if not password:
            raise Stop('The password is empty.')
        try:
            db.execute('INSERT INTO customers (username, password, profile_id, expires_at) VALUES (%s,%s,%s,%s)', (name, password, p[0], date(a.expires) if a.expires else None))
        except psycopg2.errors.UniqueViolation:
            raise Stop(f'{name} already exists.')
        return print(f'Added {name}.')
    c = customer(db, name)
    if a.action == 'show':
        s = one(db, 'SELECT * FROM online WHERE username=%s ORDER BY started_at DESC LIMIT 1', (name,))
        u = one(db, "SELECT coalesce(sum(down_bytes),0)::bigint, coalesce(sum(up_bytes),0)::bigint FROM usage_daily WHERE username=%s AND day>=date_trunc('month', current_date)", (name,))
        table([['Name', c['full_name']], ['Profile', c['profile']], ['Enabled', 'yes' if c['enabled'] else 'no'], ['Expires', when(c['expires_at'])],
               ['Online', f"since {when(s['started_at'])}, address {s['ip']}" if s else 'no'], ['This month', f'{size(u[0])} down, {size(u[1])} up']], ['Item', 'Value'])
    elif a.action in ('enable', 'disable'):
        db.execute('UPDATE customers SET enabled=%s WHERE id=%s', (a.action == 'enable', c['id']))
        db.connection.commit(); print(f'{name} is {a.action}d.')
        if a.action == 'disable':
            disconnect(db, a)
    elif a.action == 'password':
        password = getpass.getpass('New password: ')
        if not password:
            raise Stop('The password is empty.')
        db.execute('UPDATE customers SET password=%s WHERE id=%s', (password, c['id'])); print('Saved.')
    elif a.action == 'expires':
        if not a.expires:
            raise Stop('Add --expires, for example --expires 2027-01-31')
        db.execute('UPDATE customers SET expires_at=%s WHERE id=%s', (date(a.expires), c['id'])); print('Saved.')
    elif a.action == 'profile':
        p = one(db, 'SELECT id FROM profiles WHERE name=%s', (a.profile,))
        if not p:
            raise Stop(f'There is no profile called {a.profile}.')
        db.execute('UPDATE customers SET profile_id=%s WHERE id=%s', (p[0], c['id'])); print('Saved. It applies when they next connect.')


NAMES = {'username': {'username', 'user', 'login', 'user name'}, 'password': {'password', 'pass', 'ct password', 'clear text password', 'cleartext password'}, 'profile': {'profile', 'profile name', 'package', 'plan', 'service'},
         'expires_at': {'expiration', 'expiry', 'expires', 'expiration date', 'expiry date'}, 'full_name': {'full name', 'name', 'customer name'},
         'first': {'firstname', 'first name'}, 'last': {'lastname', 'last name'}, 'phone': {'phone', 'mobile', 'phone number'}, 'address': {'address'},
         'static_ip': {'static ip'}, 'city': {'city'}, 'email': {'email'}, 'national_id': {'national id', 'cnic'}, 'company': {'company'}, 'contract_id': {'contract id'}, 'max_sessions': {'max sessions'}, 'enabled': {'enabled', 'status'}, 'notes': {'notes', 'comments'}, 'manager': {'manager', 'owner', 'parent', 'parent name', 'manager name', 'parent username'}}

MORE = ('city', 'email', 'national_id', 'company', 'contract_id', 'max_sessions')   # saved as they are, when the file has them


def speed_in(name):
    """The speed written in a plan's name, in kbps, such as 10 for "Home 10 Mbps". None when it is not clear."""
    found = {float(n) for n in re.findall(r'(\d+(?:\.\d+)?)\s*m(?:b|bps|bit|bits|eg)?(?![a-z])', name, re.I)}
    return round(found.pop() * 1000) if len(found) == 1 and min(found) > 0 else None


def create_missing(db, a, rows, found, profiles, managers):
    """Adds the plans and managers that the file names. Undone together with the import when it is not saved."""
    def names(field):
        i = found.get(field)
        return sorted({r[i].strip() for r in rows[1:] if i is not None and i < len(r) and r[i].strip().lower() not in ('', 'n/a', 'null')}, key=str.lower)
    new, unclear, people = [], [], []
    for n in names('profile'):
        if n.lower() not in profiles:
            kbps = speed_in(n)
            profiles[n.lower()] = one(db, 'INSERT INTO profiles (name, down_kbps, up_kbps) VALUES (%s,%s,%s) RETURNING id', (n, kbps or 1, kbps or 1))[0]
            new.append(f'"{n}"' + (f' {kbps / 1000:g} Mbps' if kbps else '')); unclear += [] if kbps else [f'"{n}"']
    for n in names('manager'):
        if n.lower() == 'admin':
            managers.setdefault('admin', None)   # the main office
        elif n.lower() not in managers:   # switched off until an admin gives them a password
            managers[n.lower()] = one(db, "INSERT INTO panel_users (username, password_hash, role, enabled) VALUES (%s,%s,'manager',false) RETURNING id", (n.lower(), hash_password(secrets.token_hex(16))))[0]
            people.append(n)
    if new:
        a.say('New profiles: ' + ', '.join(new) + '. Set their prices in the app, and check the speeds.')
    if unclear:
        a.say('The speed is not in the name of: ' + ', '.join(unclear) + '. They show 1 kbps until you set the speed in the app.')
    if people:
        a.say('New managers, not able to sign in yet: ' + ', '.join(people))


def read_xlsx(path):
    """The first sheet of an Excel file as rows of text, and the (row, column) places where Excel kept a bare number."""
    M = '{http://schemas.openxmlformats.org/spreadsheetml/2006/main}'
    with zipfile.ZipFile(path) as z:
        if sum(i.file_size for i in z.infolist()) > 300_000_000:
            raise Stop('The Excel file is too big.')
        tree = lambda name: ET.fromstring(z.read(name)) if name in z.namelist() else ET.Element('none')
        text = lambda e: ''.join(t.text or '' for run in e if run.tag in (M + 't', M + 'r') for t in ([run] if run.tag == M + 't' else run.findall(M + 't')))
        shared = [text(e) for e in tree('xl/sharedStrings.xml')]
        styles = tree('xl/styles.xml')
        codes = {int(e.get('numFmtId')): e.get('formatCode') for e in styles.iter(M + 'numFmt')}
        formats = [int(e.get('numFmtId') or 0) for x in styles.iter(M + 'cellXfs') for e in x]
        sheets = sorted((n for n in z.namelist() if re.fullmatch(r'xl/worksheets/sheet\d+\.xml', n)), key=lambda n: int(re.search(r'\d+', n)[0]))
        if not sheets:
            raise Stop('This is not an Excel file with a list in it.')
        old = tree('xl/workbook.xml').find(f'{M}workbookPr')
        start = dt.datetime(1904, 1, 1) if old is not None and old.get('date1904') in ('1', 'true') else dt.datetime(1899, 12, 30)
        rows, numbers = [], set()
        for row in tree(sheets[0]).iter(M + 'row'):
            cells = []
            for c in row.findall(M + 'c'):
                at = 0
                for letter in re.match(r'[A-Z]*', c.get('r') or '')[0]:
                    at = at * 26 + ord(letter) - 64
                at = at - 1 if at else len(cells)
                cells += [''] * (at + 1 - len(cells))
                kind, v = c.get('t', 'n'), c.findtext(M + 'v') or ''
                if kind == 's':
                    v = shared[int(v)] if v else ''
                elif kind == 'inlineStr':
                    v = text(c.find(M + 'is')) if c.find(M + 'is') is not None else ''
                elif kind == 'e':
                    v = ''
                elif kind == 'n' and v:
                    fid = formats[int(c.get('s') or 0)] if int(c.get('s') or 0) < len(formats) else 0
                    code = re.sub(r'"[^"]*"|\[[^\]]*\]|\\.', '', codes.get(fid, ''))
                    if 14 <= fid <= 22 or 45 <= fid <= 47 or re.search(r'[dyhs]', code, re.I):
                        v = (start + dt.timedelta(seconds=round(float(v) * 86400))).strftime('%Y-%m-%d %H:%M:%S')
                    else:
                        n = Decimal(v)
                        v = str(int(n)) if n == int(n) else format(n, 'f')
                        if re.fullmatch('0{2,}', code):
                            v = v.zfill(len(code))   # shown in Excel with its zeros in front
                        else:
                            numbers.add((len(rows), at))
                cells[at] = v
            rows.append(cells)
    return rows, numbers


def import_csv(db, a):
    a.say = getattr(a, 'say', print)   # the panel collects the lines to show them
    end = getattr(a, 'expires', None)     # a new end date for everyone in the file
    plain_numbers = set()
    if zipfile.is_zipfile(a.file):
        rows, plain_numbers = read_xlsx(a.file)
    else:
        with open(a.file, newline='', encoding='utf-8-sig') as f:
            text = f.read()
        try:
            dialect = csv.Sniffer().sniff(text.split('\n')[0], ',;\t')
        except csv.Error:
            dialect = csv.excel
        rows = list(csv.reader(text.splitlines(True), dialect))
    if not rows:
        raise Stop('The file is empty.')
    found, extra = {}, []
    given = dict(x.split('=', 1) for x in a.map or [] if '=' in x)
    for i, h in enumerate(rows[0]):
        k = re.sub(r'[\s_]+', ' ', h).strip().lower()
        field = next((f for f, col in given.items() if col.strip().lower() == h.strip().lower()), None) or next((f for f, n in NAMES.items() if k in n and f not in given), None)
        if field and field not in found:
            found[field] = i
        else:
            extra.append(h)
    a.say('Columns used: ' + ', '.join(f'{f} = "{rows[0][i]}"' for f, i in found.items()))
    if extra:
        a.say('Columns ignored: ' + ', '.join(extra))
    missing = [f for f in ('username', 'password', 'profile', 'expires_at') if f not in found and not (f == 'password' and a.no_passwords) and not (f == 'expires_at' and end)]
    if missing:
        raise Stop('The file has no column for: ' + ', '.join(missing) + '. If it has another name, add for example --map password="PIN code"')
    db.execute('SELECT name, id FROM profiles')
    profiles = {n.lower(): i for n, i in db.fetchall()}
    db.execute("SELECT username, id, role FROM panel_users")
    managers = {n: i if role == 'manager' else None for n, i, role in db.fetchall()}
    if a.create:
        create_missing(db, a, rows, found, profiles, managers)
    good, problems, seen, unknown, digits = [], [], set(), {}, 0
    for line, r in enumerate(rows[1:], 2):
        if not any(v.strip() for v in r):
            continue
        # A password is taken exactly as written. Everything else is trimmed.
        v = {f: (r[i] if f == 'password' else r[i].strip()) if i < len(r) else '' for f, i in found.items()}
        v = {f: '' if x.strip().lower() in ('n/a', 'null') else x for f, x in v.items()}
        if found.get('password') is not None and (line - 1, found['password']) in plain_numbers and v['password']:
            digits += 1
        try:
            u = v['username'].lower()
            if not u:
                raise ValueError('no username')
            if u in seen:
                raise ValueError(f'{u} is in the file twice')
            seen.add(u)
            known = v.get('password', '')
            if set(known.strip()) <= {'*', '•'}:
                if not a.no_passwords:
                    raise ValueError(f'{u} has no readable password. To see customers without passwords, add --no-passwords')
                known = None
            if v['profile'].lower() not in profiles:
                unknown[v['profile']] = unknown.get(v['profile'], 0) + 1
                raise ValueError(f'{u} has the unknown profile "{v["profile"]}"')
            if not end and not v['expires_at']:
                raise ValueError(f'{u} has no expiry date')
            owner = v.get('manager', '').lower()
            if owner and owner not in managers:
                raise ValueError(f'{u} belongs to "{v["manager"]}", who has no panel account yet')
            state = v.get('enabled', '').lower()
            good.append(dict(username=u, manager_id=managers.get(owner), password=known, profile_id=profiles[v['profile'].lower()], expires_at=end or date(v['expires_at'], a.date_format),
                             enabled=state not in ('0', 'no', 'false', 'disabled'), full_name=v.get('full_name') or f"{v.get('first', '')} {v.get('last', '')}".strip() or None,
                             phone=v.get('phone') or None, address=v.get('address') or None, notes=v.get('notes') or None,
                             static_ip=str(ipaddress.ip_address(v['static_ip'])) if v.get('static_ip', '') not in ('', '0', '0.0.0.0') else None))
            for k in MORE:
                if k in found:
                    good[-1][k] = (int(v[k] or 1) if k == 'max_sessions' else v[k] or None)
        except ValueError as e:
            problems.append(f'  line {line}: {e}')
    if unknown:
        a.say('Create these profiles first: ' + ', '.join(f'"{n}" ({c} customers)' for n, c in unknown.items()))
    if problems:
        a.say(f'{len(problems)} lines have a problem:'); a.say('\n'.join(problems[:20]))
        if len(problems) > 20:
            a.say(f'  and {len(problems) - 20} more')
    if digits:
        a.say(f'CHECK: Excel kept {digits} passwords as numbers, so zeros at the front may be lost. Compare one with Daddy SAS before you save.')
    now = dt.datetime.now()
    a.say(f"{sum(bool(c['password']) for c in good)} of them have a password.")
    a.say(f"{len(good)} customers are ready: {sum(c['expires_at'] > now for c in good)} active, {sum(c['expires_at'] <= now for c in good)} expired.")
    if a.ask and good:
        a.apply = a.skip_bad = input('\nSave these customers? Type yes and press Enter: ').strip().lower() == 'yes'
    if not a.apply:
        if a.say is print:
            db.connection.rollback(); print('Nothing was saved.' if a.ask else 'Nothing was saved. When this looks right, run it again with --apply at the end.')
        return len(good)
    if problems and not a.skip_bad:
        raise Stop('Nothing was saved. Fix the lines above, or add --skip-bad to leave them out.')
    cols = list(good[0]) if good else []
    if good:
        # Columns that the file does not have keep what is already saved.
        optional = {'manager_id', 'full_name', 'phone', 'address', 'notes', 'static_ip', 'enabled'}
        have = {c for c in cols if c not in optional or c in found or (c == 'full_name' and 'first' in found) or (c == 'manager_id' and 'manager' in found)}
        psycopg2.extras.execute_values(db, f"INSERT INTO customers ({', '.join(cols)}) VALUES %s ON CONFLICT (username) DO UPDATE SET "
                                       + ', '.join('password=coalesce(excluded.password, customers.password)' if c == 'password' else f'{c}=excluded.{c}' for c in cols if c != 'username' and c in have), [[c[k] for k in cols] for c in good])
    a.say(f'Saved {len(good)} customers.')
    if blank := sum(c['password'] is None for c in good):
        a.say(f'{blank} came without a password. You can see and manage them, but they cannot connect until a password is saved.')
    if a.ask and len(good) <= 20:
        db.connection.commit()
        a.say('\nTrying a login for each one, only inside this server:')
        for c in good:
            if c['password']:
                out = radclient('127.0.0.1:1812', 'auth', config('local', 'secret'), {'User-Name': c['username'] + '@sr', 'User-Password': c['password'], 'Calling-Station-Id': '00:00:00:00:00:00'})
                why = '' if 'Access-Accept' in out else (one(db, 'SELECT reason FROM auth_log WHERE username=%s ORDER BY id DESC LIMIT 1', (c['username'],)) or ['no answer'])[0]
                a.say(f"  {c['username']}: " + (f'REFUSED, {why}' if why else 'OK'))
    return len(good)


def online(db, a):
    db.execute('SELECT username, ip, mac, started_at, down_bytes, up_bytes FROM online ORDER BY username')
    rows = db.fetchall()
    table([[r[0], r[1], r[2], when(r[3]), size(r[4]), size(r[5])] for r in rows], ['Username', 'Address', 'Device', 'Since', 'Download', 'Upload'])
    print(f'{len(rows)} online')


def log(db, a):
    db.execute('SELECT at, username, mac, accepted, reason FROM auth_log WHERE %s IS NULL OR username=lower(%s) ORDER BY id DESC LIMIT 40', (a.username, a.username))
    table([[r[0].strftime('%m-%d %H:%M:%S'), r[1], r[2], 'accepted' if r[3] else 'refused', r[4]] for r in db.fetchall()], ['Time', 'Username', 'Device', 'Result', 'Reason'])


def usage(db, a):
    db.execute("SELECT day, down_bytes, up_bytes FROM usage_daily WHERE username=lower(%s) AND day > current_date - 31 ORDER BY day", (a.username,))
    table([[r[0], size(r[1]), size(r[2])] for r in db.fetchall()], ['Day', 'Download', 'Upload'])


def disconnect(db, a):
    db.execute('SELECT o.username, coalesce(o.login, o.username) AS login, o.session_id, n.nasname, n.secret, n.coa_port FROM online o JOIN nas n ON n.nasname=host(o.nas) WHERE o.username=lower(%s)', (a.username,))
    rows = db.fetchall()
    if not rows:
        print(f'{a.username} is not online.')
    for r in rows:
        out = radclient(f"{r['nasname']}:{r['coa_port']}", 'disconnect', r['secret'], {'User-Name': r['login'], 'Acct-Session-Id': r['session_id']})
        if 'Disconnect-ACK' in out:
            print(f"{r['username']} was disconnected.")
        else:
            raise Stop('The router refused.' if 'Disconnect-NAK' in out else 'The router did not answer. Check that RADIUS > Incoming is on and uses the same port.')


def moving(db, a):
    """Checks with a made-up name that this server stays silent for customers who have not moved."""
    out = radclient('127.0.0.1:1812', 'auth', config('local', 'secret'), {'User-Name': f'nobody-{secrets.token_hex(6)}', 'User-Password': 'x'})
    print('moving is on' if 'Access-Reject' not in out and 'Access-Accept' not in out and one(db, "SELECT value FROM settings WHERE key = 'moving'")[0] == '1' and status_answers() else 'moving is off')


def status_answers():
    return 'Access-Accept' in radclient('127.0.0.1:1812', 'status', config('local', 'secret'), {'Message-Authenticator': '0x00'})


def test(db, a):
    c = customer(db, a.username)
    out = radclient('127.0.0.1:1812', 'auth', config('local', 'secret'), {'User-Name': c['username'] + '@sr', 'User-Password': c['password'], 'Calling-Station-Id': c['mac_lock'] or '00:00:00:00:00:00'})
    if 'Access-Accept' in out:
        print('ACCEPTED. The router would be told:')
        print('\n'.join('  ' + x.strip() for x in out.split('Received', 1)[1].splitlines()[1:] if ' = ' in x and 'Message-Authenticator' not in x))
    elif 'Access-Reject' in out:
        print('REFUSED. Reason: ' + (one(db, 'SELECT reason FROM auth_log WHERE username=%s ORDER BY id DESC LIMIT 1', (c['username'],)) or ['unknown'])[0])
    else:
        raise Stop('The RADIUS service did not answer.')


def status(db, a):
    out = radclient('127.0.0.1:1812', 'status', config('local', 'secret'), {'Message-Authenticator': '0x00'})
    last = one(db, 'SELECT max(updated_at) FROM sessions')[0]
    n = one(db, 'SELECT count(*), count(*) FILTER (WHERE enabled AND (expires_at IS NULL OR expires_at > now())), (SELECT count(DISTINCT username) FROM online) FROM customers WHERE deleted_at IS NULL')
    table([['RADIUS service', 'running' if 'Access-Accept' in out else 'NOT ANSWERING'], ['Customers', n[0]], ['Active', n[1]], ['Online', n[2]],
           ['Last report from the router', when(last) if last else 'none yet']], ['Item', 'Value'])


def health(db, a):
    """How things are, without any customer names."""
    status(db, a)
    print(f"\nServer on since {when(dt.datetime.now() - dt.timedelta(seconds=float(open('/proc/uptime').read().split()[0])))}")
    db.execute("SELECT accepted, CASE WHEN accepted THEN 'let in' ELSE reason END, count(*), max(at) FROM auth_log WHERE at > now() - interval '1 day' GROUP BY 1, 2 ORDER BY 1 DESC, 3 DESC")
    print('\nLogins in the last 24 hours:'); table([[r[1], r[2], when(r[3])] for r in db.fetchall()], ['Result', 'Times', 'Last'])
    db.execute("SELECT coalesce(cause, 'still online'), count(*), max(updated_at) FROM sessions WHERE updated_at > now() - interval '1 day' GROUP BY 1 ORDER BY 2 DESC")
    print('\nConnections in the last 24 hours, by how they ended:'); table([[r[0], r[1], when(r[2])] for r in db.fetchall()], ['Ended', 'Times', 'Last report'])
    seen = {}
    for name in ('/var/log/freeradius/radius.log.1', '/var/log/freeradius/radius.log'):
        for line in open(name, errors='replace') if os.path.exists(name) else ():
            m = re.search(r'from unknown client (\S+)', line) or re.search(r'(?i)(invalid Message-Authenticator|shared secret is incorrect)', line)
            if m:
                seen[m[1]] = seen.get(m[1], 0) + 1
    for what, n in seen.items():
        print(f'NOTE: {n} messages were not accepted: {what}')


def setting(db, a):
    if a.value is not None:
        db.execute('UPDATE settings SET value=%s WHERE key=%s', (a.value, a.key))
        if not db.rowcount:
            raise Stop(f'There is no setting called {a.key}.')
    db.execute('SELECT key, value FROM settings ORDER BY key'); table(db.fetchall(), ['Setting', 'Value'])


def panel_user(db, a):
    if a.action == 'list':
        db.execute('SELECT username, role, enabled FROM panel_users ORDER BY username')
        return table([[r[0], r[1], 'yes' if r[2] else 'no'] for r in db.fetchall()], ['Username', 'Role', 'Enabled'])
    if not a.username:
        raise Stop('Add the username.')
    name = a.username.strip().lower()
    row = one(db, 'SELECT id FROM panel_users WHERE username=%s', (name,))
    if a.action != 'add' and not row:
        raise Stop(f'There is no panel user called {name}.')
    if a.action == 'add' and row:
        raise Stop(f'{name} already exists. To change the password: sudo superradius panel-user password {name}')
    if a.action in ('add', 'password'):
        password = getpass.getpass('Panel password, at least 10 characters: ')
        if len(password) < 10:
            raise Stop('The password is too short.')
        if getpass.getpass('Type it again: ') != password:
            raise Stop('The two passwords are different.')
        if row:
            db.execute('UPDATE panel_users SET password_hash=%s WHERE id=%s', (hash_password(password), row[0]))
        else:
            db.execute('INSERT INTO panel_users (username, password_hash, role) VALUES (%s,%s,%s)', (name, hash_password(password), 'staff' if a.viewer else 'admin'))
    else:
        db.execute('UPDATE panel_users SET enabled=%s WHERE id=%s', (a.action == 'enable', row[0]))
    if row:
        db.execute('DELETE FROM panel_sessions WHERE user_id=%s', (row[0],))
    print('Saved.')


def renew_by_itself(db):
    """Renews users who have "renew by itself" on, in the minute that their profile ends. The money rules are the same as for the button.
    When it is refused, for example because the manager has no balance, it tries again every 15 minutes for 3 days."""
    import billing
    db.execute("""SELECT id FROM customers WHERE auto_renew AND enabled AND deleted_at IS NULL AND expires_at <= now() AND expires_at > now() - interval '3 days'
        AND (auto_tried_at IS NULL OR auto_tried_at < expires_at OR auto_tried_at < now() - interval '15 minutes') ORDER BY id""")
    for (n,) in db.fetchall():
        c = one(db, 'SELECT * FROM customers WHERE id = %s AND auto_renew AND expires_at <= now() FOR UPDATE', (n,))
        if c:
            first = c['auto_tried_at'] is None or c['auto_tried_at'] < c['expires_at']
            db.execute('UPDATE customers SET auto_tried_at = now() WHERE id = %s', (n,)); db.connection.commit()
            try:
                billing.activate(db, [dict(one(db, 'SELECT * FROM customers WHERE id = %s FOR UPDATE', (n,)))], None, False, None, f"auto-{n}-{c['expires_at']:%Y%m%d%H%M%S}", 'By itself')
                what = ('Renewed by itself', c['username'])
            except billing.Refused as e:
                db.connection.rollback(); what = ('Not renewed by itself', f"{c['username']}: {e}") if first else None
            if what:
                db.execute("INSERT INTO panel_log (who, event, detail) VALUES ('By itself', %s, %s)", what)
        db.connection.commit()


def apply_changes(db, a):
    """Gives people who are online what they should have now: a new speed without a cut, or a disconnect when their time, data or hours are over.
    Runs every minute. Each change is sent once, and only to connections that this server let in."""
    if not one(db, 'SELECT pg_try_advisory_lock(7718)')[0]:
        return   # the last run is still busy
    try:
        renew_by_itself(db)
        wanted, ready = one(db, "SELECT value FROM settings WHERE key = 'backup_wanted'")[0], DOWNLOADS + '/backup.dump'
        if os.path.exists(ready) and time.time() - os.path.getmtime(ready) > 3600:
            os.remove(ready)   # a copy to download stays for an hour
        if wanted:
            db.execute("UPDATE settings SET value = '' WHERE key = 'backup_wanted'"); db.connection.commit(); saved = backup(db, a)
            if wanted == 'download':
                os.makedirs(DOWNLOADS, exist_ok=True); os.chmod(DOWNLOADS, 0o755); shutil.copyfile(saved, ready + '.new'); shutil.chown(ready + '.new', 'srpanel', 'srpanel'); os.replace(ready + '.new', ready)
    except Exception as e:   # a problem here must never stop the speeds from being updated
        db.connection.rollback(); print(f'NOTE: {e}', file=sys.stderr)
    db.execute("""SELECT o.id, o.username, coalesce(o.login, o.username) AS login, o.session_id, r.nasname, r.secret, r.coa_port, n.*,
            g.mode AS had_mode, g.rate AS had_rate, g.pool AS had_pool, g.list AS had_list
        FROM online o JOIN customers c ON c.username = o.username JOIN nas r ON r.nasname = host(o.nas) CROSS JOIN LATERAL plan_now(o.username) n LEFT JOIN session_given g ON g.session_id = o.id
        ORDER BY o.username, o.started_at""")
    silent, count = set(), {'speed': 0, 'disconnect': 0, 'refused': 0}
    for r in db.fetchall():
        now, had = (r['mode'], r['rate'], r['pool'], r['list']), (r['had_mode'], r['had_rate'], r['had_pool'], r['had_list'])
        if r['nasname'] in silent or r['allowed'] and now == had:
            continue
        who = {'User-Name': r['login'], 'Acct-Session-Id': r['session_id']}
        target = f"{r['nasname']}:{r['coa_port']}"
        # A changed address group or list in the profile waits for the next connection. A change because of a rule or an ended profile happens now.
        cut = not r['allowed'] or had[0] and now[0] != had[0] and (now[2:] != had[2:] or 'ended' in (now[0], had[0]))
        if not cut and had[0] and now[1] != had[1]:
            out = radclient(target, 'coa', r['secret'], {**who, 'Mikrotik-Rate-Limit': r['rate']})
            if 'CoA-ACK' in out:
                count['speed'] += 1
            elif 'CoA-NAK' in out:
                cut = True   # this router cannot change it while connected, so they dial in again
            else:
                silent.add(r['nasname']); continue
        if cut:
            out = radclient(target, 'disconnect', r['secret'], who)
            if 'Disconnect-ACK' in out:
                count['disconnect'] += 1
            elif 'Disconnect-NAK' in out:
                count['refused'] += 1
            else:
                silent.add(r['nasname'])
            continue   # their next login gets the new values
        db.execute("""INSERT INTO session_given VALUES (%s,%s,%s,%s,%s) ON CONFLICT (session_id) DO UPDATE SET mode = excluded.mode, rate = excluded.rate, pool = excluded.pool, list = excluded.list""", (r['id'], *now))
        db.connection.commit()
    if a.verbose:
        table([[k, v] for k, v in count.items()] + [['router did not answer', len(silent)]], ['What', 'How many'])


def maintain(db, a):
    db.execute('SELECT maintain()')


def backup(db, a):
    os.makedirs(BACKUPS, mode=0o700, exist_ok=True); os.umask(0o077)
    path = f"{BACKUPS}/{dt.datetime.now():%Y-%m-%d_%H%M%S}.dump"
    env = {**os.environ, 'PGPASSWORD': config('db', 'admin_password')}
    r = subprocess.run(['pg_dump', '-h', '127.0.0.1', '-U', 'superradius', '-Fc', '-f', path, 'superradius'], env=env)
    if r.returncode:
        raise Stop('The backup failed.')
    for old in sorted(f for f in os.listdir(BACKUPS) if f.endswith('.dump'))[:-14]:
        os.remove(f'{BACKUPS}/{old}')
    names = {f for f in os.listdir(BACKUPS) if f.endswith('.dump')}
    db.execute('DELETE FROM backups WHERE NOT name = ANY(%s)', (list(names),))
    for f in names:
        i = os.stat(f'{BACKUPS}/{f}'); db.execute('INSERT INTO backups VALUES (%s, %s, to_timestamp(%s)) ON CONFLICT DO NOTHING', (f, i.st_size, i.st_mtime))
    print(f'Saved {path}')
    return path


def restore(db, a):
    """Puts back everything as it was in a backup. What is there now is saved first."""
    if subprocess.run(['pg_restore', '-l', a.file], capture_output=True).returncode:
        raise Stop('This file is not a backup, or it is damaged. Nothing was changed.')
    if not a.yes and input('Everything since this backup will be lost. Type yes and press Enter: ').strip().lower() != 'yes':
        raise Stop('Nothing was changed.')
    backup(db, a); db.connection.commit()
    env = {**os.environ, 'PGPASSWORD': config('db', 'admin_password')}; here = os.path.dirname(os.path.realpath(__file__))
    for c in (['pg_restore', '--clean', '--if-exists', '--no-owner', '--single-transaction', '-d', 'superradius', a.file], ['psql', '-qX', '-v', 'ON_ERROR_STOP=1', '-1', '-f', here + '/schema.sql', 'superradius']):   # an older backup also gets what is new since then
        r = subprocess.run([c[0], '-h', '127.0.0.1', '-U', 'superradius', *c[1:]], env=env, capture_output=True, text=True)
        if r.returncode:
            raise Stop('The backup could not be put back: ' + r.stderr.strip()[-400:])
    print('Done. The backup is back in place.')


def main():
    p = argparse.ArgumentParser(prog='superradius', description=__doc__)
    s = p.add_subparsers(dest='command', required=True)
    def cmd(name, fn, help, *args):
        c = s.add_parser(name, help=help); c.set_defaults(fn=fn)
        for names, kw in args:
            c.add_argument(*names, **kw)
    O = lambda *n, **k: (n, k)
    cmd('status', status, 'is everything running, and how many are online')
    cmd('router', router, 'routers and their secrets', O('action', choices=['list', 'add', 'ensure', 'secret', 'remove', 'through']), O('address', nargs='?'), O('--name'), O('--via'), O('--coa-port', type=int, default=1700))
    cmd('profile', profile, 'speeds, in Mbps', O('action', choices=['list', 'set']), O('name', nargs='?'), O('--down', type=float), O('--up', type=float), O('--pool'), O('--price', type=Decimal))
    cmd('health', health, 'how things are, without customer names')
    cmd('customer', customers, 'add or change a customer', O('action', choices=['list', 'show', 'add', 'enable', 'disable', 'password', 'expires', 'profile']), O('username', nargs='?'), O('--profile'), O('--expires'))
    cmd('import', import_csv, 'check or save a CSV of customers', O('file'), O('--apply', action='store_true'), O('--skip-bad', action='store_true'), O('--no-passwords', action='store_true'), O('--create', action='store_true', help='add missing plans and managers'), O('--ask', action='store_true', help='show the result, then ask before saving'), O('--date-format'), O('--map', action='append', metavar='FIELD=COLUMN'))
    cmd('online', online, 'who is connected now')
    cmd('log', log, 'latest logins, and why any were refused', O('username', nargs='?'))
    cmd('usage', usage, 'daily use for a customer', O('username'))
    cmd('disconnect', disconnect, 'disconnect a customer; their router dials in again', O('username'))
    cmd('test', test, 'try a login here, without the router', O('username'))
    cmd('moving', moving, 'is it safe to let the router ask here first, while most customers are still on the other server')
    cmd('setting', setting, 'see or change settings', O('key', nargs='?'), O('value', nargs='?'))
    cmd('panel-user', panel_user, 'who may sign in to the web panel', O('action', choices=['list', 'add', 'password', 'enable', 'disable']), O('username', nargs='?'), O('--viewer', action='store_true', help='may look, but not change anything'))
    cmd('apply', apply_changes, 'give people online their new speed, or end what is over (runs by itself every minute)', O('--verbose', action='store_true'))
    cmd('maintain', maintain, 'tidy up (runs by itself)')
    cmd('backup', backup, 'save a backup now (also runs every night)')
    cmd('restore', restore, 'put a backup back in place', O('file'), O('--yes', action='store_true', help='do not ask'))
    a = p.parse_args()
    try:
        con = psycopg2.connect(host='127.0.0.1', dbname='superradius', user='superradius', password=config('db', 'admin_password'), cursor_factory=psycopg2.extras.DictCursor)
        with con, con.cursor() as db:
            a.fn(db, a)
    except (Stop, ValueError) as e:
        sys.exit(f'STOPPED: {e}')
    except FileNotFoundError as e:
        sys.exit(f'STOPPED: cannot find {e.filename}')
    except psycopg2.OperationalError:
        sys.exit('STOPPED: the database is not running.')


if __name__ == '__main__':
    main()
