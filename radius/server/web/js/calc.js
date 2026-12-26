// Every money, date and usage calculation in the panel. Nothing else in the code does arithmetic on these.
// Money is held in paisa-exact rupees: each result is rounded to 2 decimals once, at the end.
(function (g) {
  const DAY = 86400000;
  const money = (n) => Math.round((Number(n) + Number.EPSILON) * 100) / 100;
  const vat = (amount, percent) => money(amount * (percent || 0) / 100);

  /** What a subscriber pays and what the manager's balance is charged for one activation. */
  function activation(profile, manager) {
    const userPrice = money(profile.price + vat(profile.price, profile.vat));
    const discount = vat(profile.price, manager.discount_rate);
    const cost = money(userPrice - discount);
    return { userPrice, discount, cost, profit: money(userPrice - cost), vat: vat(profile.price, profile.vat) };
  }

  /** Adds days, hours or calendar months. 31 January plus one month is the last day of February. */
  function addPeriod(from, amount, unit) {
    const d = new Date(from);
    if (unit === 'days') d.setDate(d.getDate() + amount);
    else if (unit === 'hours') d.setTime(d.getTime() + amount * 3600000);
    else if (unit === 'minutes') d.setTime(d.getTime() + amount * 60000);
    else {
      const day = d.getDate();
      d.setDate(1);
      d.setMonth(d.getMonth() + amount);
      d.setDate(Math.min(day, new Date(d.getFullYear(), d.getMonth() + 1, 0).getDate()));
    }
    return d.getTime();
  }

  /** Unused days are kept: a renewal before expiry starts at the old expiry, after expiry it starts now. */
  function newExpiration(oldExpiration, profile, now) {
    return addPeriod(Math.max(oldExpiration || 0, now), profile.expiration_amount, profile.expiration_unit);
  }

  const remainingDays = (expiration, now) => (expiration <= now ? 0 : Math.ceil((expiration - now) / DAY));

  /** Moving to another profile: the unused part of the old price becomes credit towards the new one. */
  function profileChange(oldP, newP, expiration, now) {
    const full = (addPeriod(now, oldP.expiration_amount, oldP.expiration_unit) - now) / DAY;
    const left = Math.max(0, (expiration - now) / DAY);
    const credit = money(Math.min(oldP.price * left / full, oldP.price * Math.ceil(left / full)));
    return { credit, charge: Math.max(0, money(newP.price - credit)) };
  }

  /** Lines, then discount, then tax on what is left. */
  function invoice(items, discount, vatPercent) {
    const subtotal = money(items.reduce((s, i) => s + i.qty * i.unit_price, 0));
    const off = Math.min(money(discount || 0), subtotal);
    const tax = vat(subtotal - off, vatPercent);
    return { subtotal, discount: off, vat: tax, total: money(subtotal - off + tax) };
  }

  const TB = [[1024 ** 4, 'TB'], [1024 ** 3, 'GB'], [1024 ** 2, 'MB'], [1024, 'KB']];
  const bytes = (n) => { for (const [s, u] of TB) if (n >= s) return (n / s).toFixed(n / s >= 100 ? 0 : 1) + ' ' + u; return Math.round(n || 0) + ' B'; };
  const speed = (kbps) => (kbps >= 1024 ? +(kbps / 1024).toFixed(1) + ' Mbps' : (kbps || 0) + ' Kbps');
  const duration = (ms) => { const m = Math.floor(ms / 60000), d = Math.floor(m / 1440), h = Math.floor(m % 1440 / 60); return (d ? d + 'd ' : '') + (d || h ? h + 'h ' : '') + m % 60 + 'm'; };

  /** Dashboard counts. Active plus expired is always the total; online plus offline is always active. */
  function userCounts(users, now) {
    const c = { total: users.length, active: 0, expired: 0, online: 0, offline: 0, today: 0, soon: 0, disabled: 0 };
    const end = new Date(now); end.setHours(23, 59, 59, 999);
    for (const u of users) {
      if (!u.enabled) c.disabled++;
      if (u.expiration > now) {
        c.active++;
        if (u.online) c.online++;
        if (u.expiration <= end.getTime()) c.today++;
        if (u.expiration <= now + 3 * DAY) c.soon++;
      } else c.expired++;
    }
    c.offline = c.active - c.online;
    return c;
  }
  g.Calc = { DAY, money, vat, activation, addPeriod, newExpiration, remainingDays, profileChange, invoice, bytes, speed, duration, userCounts };
})(typeof window === 'undefined' ? globalThis : window);
