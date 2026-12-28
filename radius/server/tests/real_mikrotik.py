"""Checks profiles on a practice MikroTik: boost, priority, address list, a live speed change, and the end of data and time.
Usage: sudo python3 tests/real_mikrotik.py    Test install only, after tests/start_here.sh. It talks to no other device."""
import os, re, sys, time
sys.path.insert(0, os.path.join(os.path.dirname(os.path.realpath(__file__)), '..'))
import practice as t
from client import PROFILE, check, end
sh, sql, KEEP = t.sh, t.sql, t.KEEP


def main():
    os.makedirs(KEEP, mode=0o700, exist_ok=True); t.link(); image = t.fetch()
    sh('superradius', 'router', 'ensure', t.ROUTER, check=False); secret = sh('superradius', 'router', 'secret', t.ROUTER).split()[-1]
    sql("DELETE FROM customers WHERE username = 'mt'; DELETE FROM profiles WHERE name IN ('MT', 'MT end')")
    sql("INSERT INTO profiles (name, down_kbps, up_kbps, pool, burst, priority, address_list) VALUES ('MT', 2000, 1000, 'pool-test', '{4000,3000,1500,800,10,9}', 3, 'vip-users'), ('MT end', 256, 128, 'pool-end', '{}', 0, '')")
    sql("INSERT INTO customers (username, password, profile_id, expires_at) SELECT 'mt', 'pw123', id, now() + interval '3 days' FROM profiles WHERE name = 'MT'")
    wire = f'{KEEP}/wire'
    for f in (wire + '1', wire + '2'):
        if os.path.exists(f):
            os.unlink(f)
    ends = [f'dgram,id=c,local.type=unix,local.path={wire}{a},remote.type=unix,remote.path={wire}{b}' for a, b in ((1, 2), (2, 1))]
    router = t.MikroTik('router', image, '-netdev', f'tap,id=s,ifname={t.LINK},script=no,downscript=no', '-device', 'virtio-net-pci,netdev=s,mac=02:00:00:00:77:02', '-netdev', ends[0], '-device', 'virtio-net-pci,netdev=c,mac=02:00:00:00:77:03')
    home = t.MikroTik('customer', image, '-netdev', ends[1], '-device', 'virtio-net-pci,netdev=c,mac=02:00:00:00:77:04')
    router.sign_in(); home.sign_in(); print('both are on', flush=True)
    for line in (f'/ip address add address={t.ROUTER}/24 interface=ether1', '/ip pool add name=pool-test ranges=10.99.0.10-10.99.0.200', '/ip pool add name=pool-end ranges=10.98.0.10-10.98.0.200', '/ppp profile add name=practice local-address=10.99.0.1',
                 f'/radius add service=ppp address={t.US} secret={secret} timeout=3s', '/radius incoming set accept=yes port=1700', '/ppp aaa set use-radius=yes accounting=yes interim-update=1m',
                 '/interface pppoe-server server add service-name=practice interface=ether2 default-profile=practice disabled=no'):
        router.run(line)
    home.run('/interface pppoe-client add name=line interface=ether1 service-name=practice user=mt password=pw123 disabled=no')
    online = lambda: sql("SELECT id || ' ' || host(ip) FROM online WHERE username = 'mt' LIMIT 1")
    queue = lambda: re.sub(r'\s+', ' ', router.run('/queue simple print detail without-paging'))
    first = t.wait(online, 180); check('online with the profile', bool(first) and ' 10.99.' in first, first)
    if not first:
        print(router.run('/log print without-paging')[-1500:], sh('superradius', 'log', check=False)[-600:]); return
    sh('superradius', 'apply'); q = queue(); print(q[-600:])
    check('MikroTik took the speed, boost and priority', all(x in q for x in ('max-limit=1M/2M', 'burst-limit=3M/4M', 'burst-threshold=800k/1500k', 'burst-time=9s/10s', 'priority=3/3')), q)
    check('the address is on the address list', 'vip-users' in router.run('/ip firewall address-list print without-paging'))
    sql("INSERT INTO profile_rules (profile_id, name, target, down_kbps, up_kbps) SELECT id, 'fast', 'speed', 6000, 5000 FROM profiles WHERE name = 'MT'"); print(sh('superradius', 'apply', '--verbose', check=False)); q = queue(); print(q[-500:])
    check('a speed rule changes the speed without a cut', '5M/6M' in q and online() == first, (q[-500:], online(), first))
    check('  and the address list stays', 'vip-users' in router.run('/ip firewall address-list print without-paging'))
    sql('DELETE FROM profile_rules'); sh('superradius', 'apply'); q = queue(); check('after the rule the normal speed is back, with boost', 'max-limit=1M/2M' in q and 'burst-limit=3M/4M' in q and online() == first, q[-500:])
    sql("INSERT INTO profile_rules (profile_id, name, target, times) SELECT id, 'double', 'speed', 2 FROM profiles WHERE name = 'MT'"); sh('superradius', 'apply'); q = queue(); check('2x rule: double speed, without a new connection', 'max-limit=2M/4M' in q and online() == first, q[-500:])
    sql("UPDATE profiles SET speed_percent = 50 WHERE name = 'MT'; DELETE FROM profile_rules"); sh('superradius', 'apply'); q = queue(); check('speed control at 50%: half speed, without a new connection', 'max-limit=500k/1M' in q and online() == first, q[-500:])
    sql("UPDATE profiles SET speed_percent = 100 WHERE name = 'MT'"); sh('superradius', 'apply'); q = queue(); check('speed control back at 100%', 'max-limit=1M/2M' in q and online() == first, q[-500:])
    sql("UPDATE profiles SET limit_total = 1000 WHERE name = 'MT'; UPDATE customers SET used_down = 2000 WHERE username = 'mt'"); sh('superradius', 'apply'); check('data used up: disconnected', bool(t.wait(lambda: not online(), 20)))
    check('  and refused when it dials again', bool(t.wait(lambda: sql("SELECT 1 FROM auth_log WHERE username = 'mt' AND reason = 'data used up' LIMIT 1"), 120)))
    sql("UPDATE profiles SET limit_total = 0 WHERE name = 'MT'"); again = t.wait(online, 180); check('data added: back online by itself', bool(again))
    sql("UPDATE profiles SET next_profile_id = (SELECT id FROM profiles WHERE name = 'MT end') WHERE name = 'MT'; UPDATE customers SET expires_at = now() - interval '1 minute' WHERE username = 'mt'"); sh('superradius', 'apply')
    ended = t.wait(lambda: (online() or '') if ' 10.98.' in (online() or '') else None, 240); q = queue(); check('after the end date: moved to the other profile, its addresses and speed', bool(ended) and '128k/256k' in q, (ended, q[-400:]))
    sql("UPDATE profiles SET next_profile_id = NULL WHERE name = 'MT'; UPDATE customers SET expires_at = now() + interval '70 seconds' WHERE username = 'mt'"); sh('superradius', 'apply'); back = t.wait(lambda: online() if ' 10.99.' in (online() or '') else None, 120); check('renewed: normal profile again', bool(back), online())
    check('the end date cuts the line at the right minute', bool(t.wait(lambda: not online(), 120)) and sql("SELECT now() - expires_at < interval '40 seconds' AND now() >= expires_at - interval '3 seconds' FROM customers WHERE username = 'mt'") == 't')
    sql("INSERT INTO ip_pools (name, first_ip, last_ip) VALUES ('mt-ours', '10.97.0.10', '10.97.0.20') ON CONFLICT DO NOTHING; UPDATE profiles SET pool_mode = 'server', pool = 'mt-ours' WHERE name = 'MT'; UPDATE customers SET expires_at = now() + interval '3 days' WHERE username = 'mt'")
    ours = t.wait(lambda: online() if ' 10.97.' in (online() or '') else None, 240); check('an address from our own server works on the router', bool(ours) and '10.97.0.' in router.run('/ppp active print without-paging'), online())
    sql("UPDATE customers SET deleted_at = now(), enabled = false WHERE username = 'mt'"); sh('superradius', 'apply'); check('a deleted user is disconnected', bool(t.wait(lambda: not online(), 30)))
    time.sleep(40); check('  and stays off', not online()); sql("UPDATE customers SET deleted_at = NULL, enabled = true WHERE username = 'mt'"); check('  and brought back: online by itself', bool(t.wait(online, 240)))


try:
    main()
finally:
    for m in t.machines:
        m.p.terminate(); m.p.wait()
    sh('ip', 'link', 'del', t.LINK, check=False)
end()
