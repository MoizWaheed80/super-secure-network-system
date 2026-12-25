// The panel's data and everything that changes it.
// The demo keeps its data in this browser. To go live, replace load/save and the functions in Ops with calls to the server.
(function (g) {
  const C = g.Calc, KEY = 'super-radius-demo-v1';
  let db, saveTimer;

  function rng(seed) { return () => { seed = (seed + 0x6D2B79F5) | 0; let t = Math.imul(seed ^ (seed >>> 15), 1 | seed); t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t; return ((t ^ (t >>> 14)) >>> 0) / 4294967296; }; }

  const find = (table, id) => db[table].find((x) => x.id === Number(id));
  const next = (table) => db[table].reduce((m, x) => Math.max(m, x.id), 0) + 1;
  const add = (table, row) => { const r = { id: next(table), created_at: Date.now(), ...row }; db[table].push(r); return r; };
  const admin = () => db.managers[0];
  const number = (prefix, table) => prefix + String(next(table)).padStart(5, '0');
  const bad = (message) => { throw Object.assign(new Error(message), { user: true }); };
  const log = (event, description, at, by) => add('syslog', { created_at: at || Date.now(), manager_id: by || db.me, event, description, ip: '10.0.0.' + (20 + (by || db.me)) });

  /** The only place a manager's balance changes, so the journal always adds up to the balance. */
  function journal(m, { cr = 0, dr = 0, operation, description, at }) {
    m.balance = C.money(m.balance + cr - dr);
    return add('journal', { manager_id: m.id, created_at: at || Date.now(), cr: C.money(cr), dr: C.money(dr), balance: m.balance, operation, description });
  }
  const positive = (n) => { n = C.money(n); if (!(n > 0)) bad('Write an amount above zero.'); return n; };

  const Ops = {
    /** Renews a subscriber. Checks the balance before anything changes. */
    activate(user, { profileId, payer, method = 'Manager balance', at = Date.now(), makeInvoice = true } = {}) {
      const p = find('profiles', profileId || user.next_profile_id || user.profile_id), m = find('managers', payer || user.parent_id);
      const sum = C.activation(p, m);
      if (method === 'Manager balance' && m.balance < sum.cost) bad(`${m.username} has ${money(m.balance)}, and this costs ${money(sum.cost)}. Add money to ${m.username} first.`);
      if (method === 'User balance' && user.balance < sum.userPrice) bad(`${user.username} has ${money(user.balance)}, and this costs ${money(sum.userPrice)}. Add money to this user first.`);
      const old = user.expiration, expiration = C.newExpiration(old, p, at);
      if (method === 'Manager balance') journal(m, { dr: sum.cost, operation: 'Activation', description: `${user.username}, ${p.name}`, at });
      if (method === 'User balance') { user.balance = C.money(user.balance - sum.userPrice); userJournal(user, { dr: sum.userPrice, operation: 'Activation', description: p.name, at }); }
      Object.assign(user, { profile_id: p.id, next_profile_id: 0, expiration, last_activation: at });
      m.reward_points += p.reward_points || 0;
      const a = add('activations', { user_id: user.id, manager_id: m.id, profile_id: p.id, price: sum.cost, user_price: sum.userPrice, vat: sum.vat, created_at: at, old_expiration: old, new_expiration: expiration, method, refunded: false });
      if (makeInvoice) add('userInvoices', { invoice_number: number('INV-', 'userInvoices'), user_id: user.id, type: 'Activation', amount: sum.userPrice, subtotal: p.price, discount: 0, vat: sum.vat, due_date: at, description: p.name, items: [{ item: p.name, qty: 1, unit_price: p.price }], paid: true, paid_on: at, payment_method: method, created_by: m.id, created_at: at });
      return a;
    },
    refund(a) {
      if (a.refunded) bad('The money for this one was already given back.');
      const m = find('managers', a.manager_id), u = find('users', a.user_id);
      if (a.method === 'Manager balance') journal(m, { cr: a.price, operation: 'Refund', description: u ? u.username : 'Deleted user' });
      if (a.method === 'User balance' && u) { u.balance = C.money(u.balance + a.user_price); userJournal(u, { cr: a.user_price, operation: 'Refund', description: 'Activation refunded' }); }
      a.refunded = true;
      if (u) u.expiration = Math.max(a.old_expiration, u.expiration - (a.new_expiration - Math.max(a.old_expiration, a.created_at)));
      log('Refund', `Activation refunded for ${u ? u.username : 'deleted user'}`);
    },
    extend(user, amount, unit, note) {
      if (!(amount > 0)) bad('Write how much extra time to give, 1 or more.');
      user.expiration = C.addPeriod(Math.max(user.expiration, Date.now()), Number(amount), unit);
      add('compensations', { user_id: user.id, amount: Number(amount), unit, reason: note || 'Extension', manager_id: db.me });
      log('Extend', `${user.username} extended by ${amount} ${unit}`);
    },
    changeProfile(user, profileId, when) {
      const from = find('profiles', user.profile_id), to = find('profiles', profileId);
      if (from.id === to.id) bad('This user already has this plan. Choose another plan.');
      if (when === 'renewal') { user.next_profile_id = to.id; log('Change profile', `${user.username} moves to ${to.name} at renewal`); return 0; }
      const { charge } = C.profileChange(from, to, user.expiration, Date.now()), m = find('managers', user.parent_id);
      if (m.balance < charge) bad(`${m.username} has ${money(m.balance)}, and this costs ${money(charge)}. Add money to ${m.username} first.`);
      if (charge) journal(m, { dr: charge, operation: 'Profile change', description: `${user.username}, ${from.name} to ${to.name}` });
      user.profile_id = to.id; user.expiration = C.addPeriod(Date.now(), to.expiration_amount, to.expiration_unit);
      log('Change profile', `${user.username} moved from ${from.name} to ${to.name}`);
      return charge;
    },
    userMoney(user, amount, kind, comment) {
      amount = positive(amount);
      if (kind === 'withdraw' && user.balance < amount) bad(`${user.username} has only ${money(user.balance)}. Write a smaller amount.`);
      if (kind === 'debt' && user.debt < amount) bad(`${user.username} owes only ${money(user.debt)}. Write that amount or less.`);
      if (kind === 'debt') user.debt = C.money(user.debt - amount);
      else user.balance = C.money(user.balance + (kind === 'withdraw' ? -amount : amount));
      const name = { deposit: 'Deposit', withdraw: 'Withdrawal', debt: 'Debt payment' }[kind];
      userJournal(user, { [kind === 'withdraw' ? 'dr' : 'cr']: amount, operation: name, description: comment || '' });
      add('userReceipts', { receipt_number: number('RCP-', 'userReceipts'), user_id: user.id, type: name, amount, description: comment || '', created_by: db.me });
      log(name, `${money(amount)} for ${user.username}`);
    },
    /** Money moves from one manager to another, so the total across managers never changes except at the main admin. */
    managerMoney(m, amount, kind, { comment = '', loan = false, at, by } = {}) {
      amount = positive(amount); by = by || find('managers', m.parent_id || 1);
      if (kind === 'withdraw' && m.balance < amount) bad(`${m.username} has only ${money(m.balance)}. Write a smaller amount.`);
      if (kind === 'debt') {
        if (m.debt < amount) bad(`${m.username} owes only ${money(m.debt)}. Write that amount or less.`);
        m.debt = C.money(m.debt - amount);
        add('debts', { created_at: at || Date.now(), manager_id: m.id, cr: amount, dr: 0, balance: m.debt, description: comment || 'Debt payment' });
      } else {
        if (kind === 'deposit' && by.id !== m.id && by.id !== 1 && by.balance < amount) bad(`${by.username} has only ${money(by.balance)}. Write a smaller amount, or add money to ${by.username} first.`);
        if (kind === 'deposit' && loan && m.debt_limit && m.debt + amount > m.debt_limit) bad(`${m.username} can owe ${money(m.debt_limit)} at most. Write a smaller amount.`);
        const out = kind === 'withdraw', word = out ? 'Withdrawal' : loan ? 'Loan deposit' : 'Deposit';
        journal(m, { [out ? 'dr' : 'cr']: amount, operation: word, description: comment || `${out ? 'to' : 'from'} ${by.username}`, at });
        if (by.id !== m.id && by.id !== 1) journal(by, { [out ? 'cr' : 'dr']: amount, operation: 'Transfer', description: `${out ? 'from' : 'to'} ${m.username}`, at });
        add('transfers', { created_at: at || Date.now(), from_id: out ? m.id : by.id, to_id: out ? by.id : m.id, amount, type: word, comment });
        if (loan && !out) { m.debt = C.money(m.debt + amount); add('debts', { created_at: at || Date.now(), manager_id: m.id, cr: 0, dr: amount, balance: m.debt, description: 'Loan deposit' }); }
        if (!out) add('managerInvoices', { created_at: at || Date.now(), invoice_number: number('MIN-', 'managerInvoices'), manager_id: m.id, type: word, amount, description: comment || word, paid: !loan, payment_method: loan ? 'Loan' : 'Cash', created_by: by.id });
      }
      if (kind === 'debt' || (kind === 'deposit' && !loan)) add('managerReceipts', { created_at: at || Date.now(), receipt_number: number('MRC-', 'managerReceipts'), manager_id: m.id, type: kind === 'debt' ? 'Debt payment' : 'Deposit', amount, description: comment, created_by: by.id });
      if (!at) log('Manager ' + kind, `${money(amount)} for ${m.username}`);
    },
    disconnect(users) { const n = users.filter((u) => u.online); n.forEach(closeSession); if (n.length) log('Disconnect', `${n.length} user${n.length > 1 ? 's' : ''} disconnected`); return n.length; },
  };
  function closeSession(u, cause = 'Admin-Reset') { if (!u.online) return; add('sessions', { user_id: u.id, nas_id: u.online.nas_id, start: u.online.start, stop: Date.now(), ip: u.online.ip, mac: u.online.mac, dl: u.online.dl, ul: u.online.ul, cause, profile_id: u.profile_id }); u.last_online = Date.now(); u.online = null; }
  const userJournal = (u, { cr = 0, dr = 0, operation, description, at }) => add('userJournal', { user_id: u.id, created_at: at || Date.now(), cr: C.money(cr), dr: C.money(dr), balance: u.balance, operation, description });
  const money = (n) => (db?.settings.general.gnrl_currency || 'PKR') + ' ' + Number(n || 0).toLocaleString('en-PK', { maximumFractionDigits: 2 });

  /** One day of use for a subscriber. The same day always gives the same figure, so every report agrees. */
  function dayTraffic(user, date) {
    const d = new Date(date), stamp = d.getFullYear() * 10000 + (d.getMonth() + 1) * 100 + d.getDate();
    if (d.getTime() < user.created_at - C.DAY || d.setHours(0, 0, 0, 0) > Math.min(Date.now(), user.expiration)) return { dl: 0, ul: 0 };
    const r = rng(user.id * 7919 + stamp), idle = r() < 0.08, p = find('profiles', user.profile_id);
    const base = (p ? p.downrate : 8192) / 1024 * 0.55 * (0.3 + r() * 1.5) * (0.4 + (user.id * 37 % 100) / 60);
    const part = d.toDateString() === new Date().toDateString() ? (Date.now() - new Date().setHours(0, 0, 0, 0)) / C.DAY : 1;
    const dl = idle ? 0 : Math.round(base * part * 1024 ** 3 * 0.35);
    return { dl, ul: Math.round(dl * (0.08 + r() * 0.12)) };
  }
  function monthTraffic(user, y, m) { let dl = 0, ul = 0; for (let i = 1, n = new Date(y, m + 1, 0).getDate(); i <= n; i++) { const t = dayTraffic(user, new Date(y, m, i, 12)); dl += t.dl; ul += t.ul; } return { dl, ul }; }

  const save = () => { clearTimeout(saveTimer); saveTimer = setTimeout(() => { try { localStorage.setItem(KEY, JSON.stringify(db)); } catch { /* storage is off or full: the session still works */ } }, 250); };
  /** Data saved by an earlier version of the demo: drop what the panel no longer has. */
  function upgrade() {
    ['groups', 'series', 'cards', 'cardJobs'].forEach((t) => delete db[t]); delete db.cardDesign;
    db.transfers = db.transfers.filter((t) => t.kind !== 'cards'); db.services = db.services.filter((s) => s.name !== 'Cards Generator');
    db.acl.forEach((a) => { a.permissions = a.permissions.filter((p) => g.PERMISSIONS.includes(p)); }); db.activations.forEach((a) => { if (a.method === 'Card') a.method = 'Prepaid'; });
  }
  function load() {
    try { const s = JSON.parse(localStorage.getItem(KEY)); if (s && s.users && s.settings) { db = s; upgrade(); return; } } catch { /* start fresh */ }
    db = g.seed({ rng, Ops, add, journal, set: (d) => { db = d; }, find });
  }
  const reset = () => { clearTimeout(saveTimer); try { localStorage.removeItem(KEY); } catch { /* nothing saved */ } load(); };
  /** A manager and everyone below them. */
  function team(id) { const out = [id]; for (let i = 0; i < out.length; i++) db.managers.forEach((m) => { if (m.parent_id === out[i] && m.id !== out[i]) out.push(m.id); }); return out; }
  const myUsers = () => { const t = new Set(team(db.me)); return db.users.filter((u) => t.has(u.parent_id)); };

  g.Store = { get db() { return db; }, load, save, reset, find, add, next, Ops, log, money, dayTraffic, monthTraffic, team, myUsers, admin, closeSession, bad, rng, number, remove(table, ids) { const s = new Set(ids); db[table] = db[table].filter((x) => !s.has(x.id)); } };
})(typeof window === 'undefined' ? globalThis : window);
