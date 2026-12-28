// The panel's data, read from the server. Nothing is kept in the browser.
(function (g) {
  const EMPTY = { users: [], profiles: [], nas: [], hours: [], settings: {}, managers: [], roles: [], groups: [], team: [], accounts: [], prices: [], sites: [], pools: [], me: 0 };
  let db = { ...EMPTY, settings: { general: {} } };
  async function call(path, body) {
    let r;
    try { r = await fetch('/api/' + path, body ? { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-Super-Radius': '1' }, body: JSON.stringify(body) } : {}); }
    catch { throw Object.assign(new Error('We cannot reach the server. Check your internet and try again.'), { user: true }); }
    const out = await r.json().catch(() => ({ error: 'The server did not answer. Try again in a minute.' }));
    if (r.status === 401 && path !== 'login') { location.reload(); return new Promise(() => {}); }
    if (!r.ok) throw Object.assign(new Error(out.error || 'That did not work and nothing was saved. Please try again.'), { user: true, status: r.status });
    return out;
  }
  async function load() {
    const d = await call('data'), live = new Map(d.online.map((o) => [o.username, o]));
    d.users.forEach((u) => { u.never = !u.expiration; u.expiration = u.expiration || Infinity; u.firstname = u.full_name || ''; u.lastname = ''; u.phone = u.phone || ''; u.online = live.get(u.username) || null; });
    db = { ...d, me: d.me.id, managers: [d.me], config: d.settings, settings: { general: {} } };
  }
  const find = (t, id) => db[t].find((x) => x.id === Number(id));
  g.BRAND = 'Super Secure Network';
  g.Store = { get db() { return db; }, call, load, find, save() {}, myUsers: () => db.users, isAdmin: () => db.managers[0]?.role === 'admin', can: (...k) => k.some((x) => db.managers[0]?.can.includes(x)), money: (n) => 'PKR ' + Number(n || 0).toLocaleString('en-PK', { maximumFractionDigits: 2 }) };
})(window);
