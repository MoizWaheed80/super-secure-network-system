// Made-up sample data. No real customer, manager or address is in here.
(function (g) {
  g.seed = function ({ rng, Ops, add, set, find }) {
    const C = g.Calc, r = rng(20261), now = Date.now(), D = C.DAY, H = 3600000;
    const pick = (a) => a[Math.floor(r() * a.length)], int = (a, b) => a + Math.floor(r() * (b - a + 1));
    const first = 'Adeel Bilal Danish Ehsan Faisal Ghazala Hamza Iqra Junaid Kiran Laiba Mahnoor Nabeel Omair Parveen Qasim Rabia Saad Tehmina Umair Vaneeza Waqas Yasir Zoya'.split(' ');
    const last = 'Abbasi Bhatti Chaudhry Dar Gondal Hashmi Janjua Khokhar Mughal Niazi Paracha Rajput Siddiqui Tareen Warraich'.split(' ');
    const areas = ['Canal View', 'Garden Block', 'Model Colony', 'Railway Road', 'Satellite Town', 'Civil Lines'];
    const names = 'users managers profiles nas addons notifications tickets compensations activations userInvoices userReceipts userJournal managerInvoices managerReceipts journal debts transfers  sessions syslog authlog radiuslog gateway pools sites acl policies attributes services dashboards widgets announcements backups exports freezone emailTemplates documents customFields sections comms repairs installs stages calls checks routes'.split(' ');
    const db = Object.fromEntries(names.map((n) => [n, []]));
    db.me = 1; db.settings = { general: { gnrl_currency: 'PKR' } }; set(db);

    [['Administrator', 'all'], ['Franchise', 'franchise'], ['Cashier', 'cashier']].forEach(([name]) => add('acl', { name, dashboard: 'Main', permissions: name === 'Administrator' ? g.PERMISSIONS.slice() : g.PERMISSIONS.filter((p, i) => (name === 'Franchise' ? i % 5 !== 4 : i % 3 === 0)) }));
    add('sites', { name: 'Main site', domain: 'demo.example.com', title: 'Super Secure Network', company_name: 'Super Secure Network', company_email: 'info@example.com', company_website: 'https://example.com', company_phone: '555-0100', company_address: '1 Sample Road', email_from: 'no-reply@example.com', email_support: 'help@example.com', enabled: true });
    db.settings = g.DEFAULT_SETTINGS();

    const mgr = [['admin', 'Main', 'Admin', 0, 1, 0], ['north_office', 'Hamza', 'Bhatti', 1, 2, 10], ['south_office', 'Rabia', 'Dar', 1, 2, 10], ['garden_dealer', 'Junaid', 'Mughal', 2, 2, 7], ['canal_dealer', 'Saad', 'Niazi', 2, 2, 7], ['civil_dealer', 'Kiran', 'Hashmi', 3, 2, 8], ['front_desk', 'Iqra', 'Janjua', 1, 3, 0]];
    mgr.forEach(([username, firstname, lastname, parent_id, acl_id, discount_rate], i) => add('managers', { username, firstname, lastname, parent_id, acl_id, discount_rate, balance: i ? 0 : 1000000, debt: 0, debt_limit: 200000, reward_points: 0, enabled: true, city: 'Sample City', phone: '0300-555-01' + String(10 + i), email: username + '@example.com', company: i ? 'Partner ' + i : 'Super Secure Network', address: pick(areas), site_id: 1, max_users: 500, subscriber_prefix: '', subscriber_suffix: '', notes: '', created_at: now - 700 * D + i * 9 * D, allowed_nas: [1, 2, 3], limits: {} }));

    [['Home 5 Mbps', 5, 1200], ['Home 10 Mbps', 10, 1800], ['Home 15 Mbps', 15, 2300], ['Home 20 Mbps', 20, 2800], ['Family 30 Mbps', 30, 3600], ['Business 50 Mbps', 50, 6500], ['Student 8 Mbps', 8, 1400], ['Weekend pass', 10, 450]].forEach(([name, mb, price], i) => add('profiles', { name, enabled: true, type: 'Prepaid', price, vat: 0, downrate: mb * 1024, uprate: mb * 512, pool: 'pool-main', expiration_amount: i === 7 ? 3 : 1, expiration_unit: i === 7 ? 'days' : 'months', limit_expiration: true, burst_enabled: i > 3, monthly: false, reward_points: Math.round(price / 100), site_id: 1, description: '', next_expired_id: 0, bandwidth_multiplier: 100, created_at: now - 690 * D, traffic_amount: i === 6 ? 400 : 0, limit_traffic: i === 6 }));
    ['Core router', 'North tower', 'South tower'].forEach((shortname, i) => add('nas', { shortname, nasname: `10.10.${i}.1`, type: 'MikroTik', version: '7.x', secret: 'sample-secret', enabled: true, monitor: true, ping_time: [2, 9, 14][i], ping_loss: 0, coa_port: 3799, http_port: 80, api_port: 8728, pool_name: 'pool-main', ip_accounting_enabled: false, snmp_community: 'public', ssh_username: 'monitor', ssh_password: '', ssh_port: 22, description: '', created_at: now - 690 * D }));
    [['pool-main', '100.64.0.0/20', 1], ['pool-expired', '100.65.0.0/24', 1], ['pool-business', '100.66.0.0/24', 2]].forEach(([name, range, nas_id]) => add('pools', { name, range, nas_id }));
    [['Static IP', 500, 1, 'months'], ['Extra 100 GB', 700, 30, 'days'], ['TV box rental', 300, 1, 'months']].forEach(([name, price, expiration_amount, expiration_unit]) => add('addons', { name, price, expiration_amount, expiration_unit, enabled: true, allow_user: true, description: '' }));

    // Everyone's history is replayed in date order through the same functions the buttons use.
    const events = [];
    for (let i = 0; i < 186; i++) {
      const f = pick(first), l = pick(last), created = now - int(25, 330) * D - int(0, 20) * H;
      const u = add('users', { username: `${f.toLowerCase()}_${l.toLowerCase().slice(0, 4)}${100 + i}`, password: 'sample', firstname: f, lastname: l, phone: `0300-555-${String(1000 + i)}`, email: '', city: 'Sample City', address: `House ${int(1, 90)}, ${pick(areas)}`, company: '', street: '', apartment: '', national_id: '', contract_id: 'C-' + (1000 + i), notes: '', parent_id: pick([2, 3, 4, 4, 5, 5, 6, 6, 1]), profile_id: pick([1, 1, 2, 2, 2, 3, 3, 4, 4, 5, 6, 7]), site_id: 1, enabled: true, mac_auth: false, auto_renew: r() < 0.3, balance: 0, debt: 0, expiration: 0, simultaneous_sessions: 1, static_ip: '', restricted: false, portal: true, macs: [], online: null, last_online: 0, created_at: created, created_by: 1, addons: [] });
      let at = created + H; const leaves = r() < 0.17 ? int(20, 120) * D : 0;
      while (at < now - (leaves || 0)) { events.push([at, u]); at = C.addPeriod(at, 1, 'months') + (r() < 0.25 ? int(0, 4) * D : -int(0, 2) * D); }
    }
    events.sort((a, b) => a[0] - b[0]);
    const topUp = (m, need, at) => {
      if (m.id === 1) return;
      const amount = Math.max(60000, Math.ceil(need / 1000) * 1000), by = find('managers', m.parent_id);
      if (by.id !== 1 && by.balance < amount) topUp(by, amount, at - 60000);
      Ops.managerMoney(m, amount, 'deposit', { at: at - 30000, loan: r() < 0.12 && m.debt + amount < m.debt_limit, comment: '' });
    };
    for (const [at, u] of events) {
      const m = find('managers', u.parent_id), cost = C.activation(find('profiles', u.profile_id), m).cost;
      if (m.balance < cost) topUp(m, cost, at);
      Ops.activate(u, { at });
    }
    db.managers.filter((m) => m.debt > 30000).forEach((m) => Ops.managerMoney(m, Math.round(m.debt / 2), 'debt', { at: now - int(2, 20) * D, comment: 'Part payment' }));
    for (const k of ['journal', 'transfers', 'managerInvoices', 'managerReceipts', 'debts']) db[k].sort((a, b) => a.created_at - b.created_at || a.id - b.id);

    const mac = () => '02:' + Array.from({ length: 5 }, () => int(0, 255).toString(16).padStart(2, '0')).join(':').toUpperCase();
    db.users.forEach((u, i) => {
      const own = mac(), ip = `100.64.${1 + Math.floor(i / 200)}.${2 + i % 200}`, nas_id = 1 + u.id % 3;
      u.macs = [own];
      let stop = now - int(1, 60) * H; if (u.expiration < now) stop = Math.min(stop, u.expiration);
      for (let k = 0; k < 6; k++) { const len = int(3, 60) * H, start = stop - len; if (start < u.created_at) break; const dl = Math.round(len / H * (0.2 + r()) * 1024 ** 3 * 0.6); add('sessions', { user_id: u.id, nas_id, start, stop, ip, mac: own, dl, ul: Math.round(dl * 0.12), cause: pick(['User-Request', 'Lost-Carrier', 'Session-Timeout', 'NAS-Reboot']), profile_id: u.profile_id }); if (!k) u.last_online = stop; stop = start - int(5, 200) * 60000; }
      if (u.expiration > now && r() < 0.88) { const start = now - Math.min(int(4, 900) * 60000, now - u.last_online - 60000), h = (now - start) / H; u.online = { start, ip, mac: own, nas_id, dl: Math.round(h * (0.2 + r()) * 1024 ** 3 * 0.6), ul: Math.round(h * 0.08 * 1024 ** 3) }; }
    });
    db.users[7].enabled = false; db.users[7].online = null;
    db.users.slice(20, 26).forEach((u) => { u.debt = int(3, 20) * 100; });
    [30, 44, 61].forEach((i) => { db.users[i].balance = 2500; add('userJournal', { user_id: db.users[i].id, cr: 2500, dr: 0, balance: 2500, operation: 'Deposit', description: 'Cash', created_at: now - 5 * D }); add('userReceipts', { receipt_number: 'RCP-0000' + (db.userReceipts.length + 1), user_id: db.users[i].id, type: 'Deposit', amount: 2500, description: 'Cash', created_by: 1, created_at: now - 5 * D }); });

    const subjects = ['Slow speed at night', 'No internet since morning', 'Wants a bigger plan', 'Router replaced', 'Bill question', 'Address change'];
    subjects.forEach((subject, i) => add('tickets', { user_id: db.users[i * 9].id, subject, status: ['Open', 'Open', 'Answered', 'Closed'][i % 4], priority: ['High', 'Normal', 'Low'][i % 3], messages: [{ by: 'user', at: now - (i + 1) * 7 * H, text: subject + '. Please check.' }], created_at: now - (i + 1) * 7 * H }));
    [[3, 'Fibre cut'], [2, 'Tower maintenance'], [1, 'Late installation']].forEach(([amount, reason], i) => add('compensations', { user_id: db.users[i * 11 + 4].id, amount, unit: 'days', reason, manager_id: 1, created_at: now - (i + 3) * D }));
    [['Expires in 3 days', 'Expiration', 3], ['80 percent of data used', 'Traffic', 80]].forEach(([name, type, threshold]) => add('notifications', { name, type, threshold, profile_id: 0, by_sms: true, by_email: false, by_telegram: false, enabled: true }));
    db.syslog = []; [['Login', 'admin logged in'], ['Settings', 'General settings saved'], ['User added', 'New subscriber added'], ['Backup', 'Daily backup finished'], ['NAS', 'Core router updated'], ['Login', 'north_office logged in']].forEach(([event, description], i) => add('syslog', { event, description, manager_id: i === 5 ? 2 : 1, ip: '10.0.0.21', created_at: now - i * 5 * H - 9 * 60000 }));
    for (let i = 0; i < 90; i++) { const u = pick(db.users), ok = u.expiration > now && u.enabled && r() < 0.9, at = now - i * 11 * 60000; add('authlog', { username: u.username, reply: ok ? 'Accepted' : u.expiration <= now ? 'Rejected: expired' : !u.enabled ? 'Rejected: disabled' : 'Rejected: wrong password', mac: u.macs[0], nas_id: 1 + u.id % 3, created_at: at }); add('radiuslog', { created_at: at, line: `Auth: (${4000 - i}) Login ${ok ? 'OK' : 'incorrect'}: [${u.username}] (from client nas-${1 + u.id % 3} port ${int(1, 300)} cli ${u.macs[0]})` }); }
    ['Paid', 'Paid', 'Failed', 'Pending'].forEach((status, i) => add('gateway', { user_id: db.users[i * 13 + 2].id, gateway: 'bKash', amount: [1800, 1200, 2800, 1800][i], status, reference: 'SAMPLE-' + (7001 + i), created_at: now - (i + 1) * 13 * H }));
    [['Night boost', '00:00', '06:00', 200], ['Evening limit', '19:00', '23:00', 80]].forEach(([name, start_time, end_time, pct]) => add('policies', { profile_id: 2, name, type: 'Time based', start_time, end_time, days: [0, 1, 2, 3, 4, 5, 6], target: 'Bandwidth', downrate: Math.round(10240 * pct / 100), uprate: Math.round(5120 * pct / 100), burst: false, threshold: 0 }));
    ['Remote Access Tunnel', 'FreeRadius', 'Session Poller', 'System Manager', 'Traffic Monitor', 'Policy Manager', 'Update Manager', 'Mail Poller', 'Crontab Service', 'Users Disconnect Daemon', 'SMS Service', 'Radius Log Monitor', 'User Live Traffic'].forEach((name, i) => add('services', { name, running: i !== 0 && i !== 10, since: now - int(1, 40) * D }));
    add('dashboards', { name: 'Main' }); [['Total users', 'total', 'Number'], ['Online users', 'online', 'Number'], ['Expired users', 'expired', 'Number']].forEach(([name, source, type]) => add('widgets', { name, source, type, width: '1/4', interval: 60, dashboard_id: 1 }));
    for (let i = 0; i < 5; i++) add('backups', { name: 'daily-backup-' + (i + 1), size: 48e6 + i * 3e5, type: 'Automatic', created_at: now - i * D - 3 * H });
    [['Welcome', 'Your connection is ready', 'Hello {firstname}, your username is {username}.'], ['Expiry reminder', 'Your plan ends soon', 'Hello {firstname}, your plan ends on {expiration}.']].forEach(([name, subject, body]) => add('emailTemplates', { name, subject, body }));
    add('freezone', { name: 'Speed test', ip: '10.10.0.50', netmask: '255.255.255.255', free: 100, enabled: true });
    add('customFields', { form: 'User', key: 'installation_box', label: 'Installation box', type: 'text', cols: 6, required: false, enabled: true });
    [['North section', 'North tower', 1], ['South section', 'South tower', 2], ['Garden section', 'Rooftop 3', 1]].forEach(([name, tower, k]) => add('sections', { name, tower, technician: ['Umair', 'Waqas'][k - 1], nas_id: k + 1, users: 0, status: 'Working' }));
    db.users.slice(70, 76).forEach((u, i) => { add('comms', { user_id: u.id, channel: ['Call', 'WhatsApp', 'Visit'][i % 3], topic: subjects[i], note: '', status: i % 2 ? 'Done' : 'Follow up' }); add('repairs', { user_id: u.id, fault: ['Weak signal', 'Cable damaged', 'Router fault'][i % 3], technician: ['Umair', 'Waqas'][i % 2], cost: i * 150, status: ['New', 'In progress', 'Completed', 'Completed', 'Reviewed', 'New'][i], rating: i === 4 ? 5 : 0, created_at: now - i * D }); add('installs', { name: `${pick(first)} ${pick(last)}`, phone: '0300-555-2' + (100 + i), address: pick(areas), profile_id: 1 + i, technician: ['Umair', 'Waqas'][i % 2], stage: g.STAGES[i % g.STAGES.length], created_at: now - i * 20 * H }); });
    g.STAGES.forEach((name, i) => add('stages', { name, order: i + 1 }));
    db.users.slice(80, 85).forEach((u, i) => add('calls', { user_id: u.id, reason: ['Renewal reminder', 'Repair follow-up'][i % 2], result: ['No answer', 'Will renew', 'Satisfied'][i % 3], next_call: now + (i + 1) * D }));
    [['Signal check, North tower', 'Pass'], ['Speed test, South tower', 'Pass'], ['Cable inspection, Garden', 'Needs work']].forEach(([name, result], i) => add('checks', { name, result, inspector: 'Umair', score: [96, 91, 64][i], created_at: now - i * 3 * D }));
    db.network = { hostname: 'radius-server', gateway: '10.0.0.1', nameservers: '1.1.1.1, 8.8.8.8', interfaces: [{ id: 1, name: 'ens18', ip: '10.0.0.10', netmask: '255.255.255.0' }] };
    db.license = { hardware_id: 'SAMPLE-0000-0000', status: 'Not needed', }; db.invoiceDesign = { title: 'Invoice', footer: 'Thank you', color: '#0b5fff', logo: true, notes: true };
    return db;
  };
})(typeof window === 'undefined' ? globalThis : window);
