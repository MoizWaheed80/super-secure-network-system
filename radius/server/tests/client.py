"""Shared by the checks here: signs in to the panel like a browser, and counts what failed."""
import json, ssl, subprocess, urllib.error, urllib.request
CTX = ssl._create_unverified_context(); failed = []
def check(n, ok, d=''):
    if not ok: failed.append(n)
    print(('PASS ' if ok else 'FAIL ') + n + ('' if ok else f'   {d}'), flush=True)
def psql(q): return subprocess.run(['runuser', '-u', 'postgres', '--', 'psql', '-qtAX', 'superradius', '-c', q], capture_output=True, text=True, cwd='/').stdout.strip()
def end(): print('\nALL PASSED' if not failed else f'\n{len(failed)} FAILED'); raise SystemExit(bool(failed))
# A plain profile. Tests change only what they need.
PROFILE = dict(down_kbps=10000, up_kbps=10000, pool='p', price=0, vat=0, enabled=True, kind='Prepaid', limit_time=True, period_amount=1, period_unit='months', month_day=0, grace_days=0, limit_down=0, limit_up=0, limit_total=0, limit_secs=0,
               daily_down=0, daily_up=0, daily_total=0, daily_secs=0, daily_then='stop', slow_down_kbps=0, slow_up_kbps=0, priority=0, max_price=0, pay_days=0, allow_refund=True, points=0, points_price=0, free_hours=0, free_bytes=0, free_secs=0, next_profile_id=0,
               quota_then='same', quota_next_profile_id=0, daily_next_profile_id=0, pool_mode='router', ignore_static_ip=False, in_portal=False, site_id=0, is_private=False)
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
