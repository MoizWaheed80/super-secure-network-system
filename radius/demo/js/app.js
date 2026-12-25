// Page frame, menu and navigation.
(function (g) {
  const { h, raw, node, on, icon, avatar, toast, modal, say } = g.UI, S = g.Store, main = document.getElementById('main'), view = document.getElementById('view'), slot = document.getElementById('title'), side = document.getElementById('side');
  g.LOGO = document.querySelector('.brand img').src;
  document.querySelectorAll('[data-i]').forEach((b) => { const i = node(icon(b.dataset.i)); if (b.tagName === 'I') b.replaceWith(i); else b.append(i); });
  let current = '';
  const look = (() => { try { return JSON.parse(localStorage.getItem('sr-look')) || {}; } catch { return {}; } })();
  const patterns = Object.keys(g.ROUTES).filter((k) => k.includes(':')).map((k) => [k.split('--'), g.ROUTES[k]]);
  function resolve(r) {
    if (g.ROUTES[r] && !r.includes(':')) return g.ROUTES[r]();
    const a = r.split('--');
    for (const [p, fn] of patterns) if (p.length === a.length && p.every((x, i) => x[0] === ':' || x === a[i])) { const out = fn(...a.filter((_, i) => p[i][0] === ':')); if (out) return out; }
    return null;
  }
  const missing = () => node(h`<div class="page"><header class="head"><h1>We could not find this</h1></header><div class="empty panel"><p>It may have been deleted.</p><a class="btn main" href="#home">Go to Home</a></div></div>`);
  function render(keepScroll) {
    current = (location.hash || '#home').slice(1); let p; const y = view.scrollTop;
    try { p = resolve(current) || missing(); } catch (e) { console.error(e); p = node(h`<div class="page"><header class="head"><h1>This page did not open</h1></header><p class="empty panel">Close the app and open it again. If it still does not work, tell us the name of this page.</p></div>`); }
    const head = p.querySelector(':scope > .head, :scope > .id'), up = current.includes('--') || current === 'issuing-invoice' ? node(h`<button class="icon up" aria-label="Go back">${icon('back')}</button>`) : '';
    if (up) up.onclick = () => (history.length > 1 ? history.back() : g.App.go('home'));
    slot.replaceChildren(up, head); document.body.classList.toggle('at-home', current === 'home'); view.classList.toggle('still', !!keepScroll);
    main.replaceChildren(p, node(h`<p class="end-line">${say(S.db.settings.general.gnrl_footer_text) || 'This is a demo. The names and numbers are samples.'}</p>`)); view.scrollTop = keepScroll ? y : 0;
    document.title = `${head?.querySelector('h1')?.textContent || ''} | ${g.BRAND}`; mark();
  }
  const owner = () => { const base = current.split('--')[0], alias = { invoice: 'subscriber-invoices', policy: 'packages' }[base] || (/^subscribers-(active|expired|offline|today|soon)$/.test(base) ? 'subscribers' : base); return alias; };
  function mark() { const o = owner(); document.querySelectorAll('#side a[data-r],#dock a[data-r]').forEach((a) => (a.dataset.r === o ? a.setAttribute('aria-current', 'page') : a.removeAttribute('aria-current'))); side.querySelectorAll('[data-g]').forEach((b) => { const here = !!b.nextElementSibling.querySelector('[aria-current]'); b.classList.toggle('here', here); if (!mini()) { b.setAttribute('aria-expanded', String(here)); b.nextElementSibling.hidden = !here; } }); }
  const SECTIONS = { 0: '', 1: 'Customers', 3: 'Network', 5: 'Money', 7: 'System' }, ORDER = [0, 1, 2, 3, 4, 9, 10, 5, 6, 7, 8];
  const DOCK = [['home', 'home', 'Home'], ['subscribers', 'users', 'Users'], null, ['subscriber-invoices', 'wallet', 'Bills']];
  const by = (id) => document.getElementById(id), mini = () => document.body.classList.contains('mini') && innerWidth >= 860;
  function shell() {
    const m = S.find('managers', S.db.me), opened = new Set([...side.querySelectorAll('[data-g][aria-expanded=true]')].map((b) => b.dataset.g));
    side.querySelector('nav').innerHTML = String(h`${ORDER.map((i) => { const [key, ic, to] = g.MENU[i], name = say(key), open = opened.has(String(i)); return h`${SECTIONS[i] ? h`<h3>${SECTIONS[i]}</h3>` : ''}${Array.isArray(to) ? h`<div class="grp"><button class="tile" data-g="${i}" aria-expanded="${open}" title="${name}"><span>${icon(ic)}</span><b>${name}</b>${raw(String(icon('down')).replace('class="i"', 'class="i down"'))}</button><div class="sub" ${open ? '' : raw('hidden')}><b>${name}</b>${to.map(([r, l]) => h`<a href="#${r}" data-r="${r}">${say(l)}</a>`)}</div></div>` : h`<a class="tile" href="#${to}" data-r="${to}" title="${name}"><span>${icon(ic)}</span><b>${name}</b></a>`}`; })}`);
    by('who').innerHTML = String(h`${icon('wallet')}<span><b>${m.username}</b><small>${S.money(m.balance)}</small></span>`);
    by('dock').innerHTML = String(h`${DOCK.map((d) => (d ? h`<a href="#${d[0]}" data-r="${d[0]}"><span>${icon(d[1])}</span>${d[2]}</a>` : h`<button class="add" data-create aria-label="Add"><span>${icon('plus')}</span></button>`))}<button id="more"><span>${icon('menu')}</span>More</button>`);
    by('back').hidden = m.id === 1; const ok = S.find('services', 2)?.running; by('state').className = ok ? '' : 'down'; by('state').innerHTML = String(h`${icon(ok ? 'check' : 'warn')}${ok ? 'Login system is working' : 'Login system has stopped. Open to start it.'}`); mark();
  }
  const showSub = (b, open) => { b.setAttribute('aria-expanded', String(open)); b.nextElementSibling.hidden = !open; };
  const closeSubs = (but) => side.querySelectorAll('[data-g]').forEach((b) => { if (b !== but) showSub(b, false); });
  const drawer = (open) => { document.body.classList.toggle('open', open); };
  on(side, 'click', '[data-g]', (b) => { const s = b.nextElementSibling, open = s.hidden; closeSubs(b); showSub(b, open); s.style.top = open && mini() ? Math.max(8, Math.min(b.getBoundingClientRect().top, innerHeight - s.offsetHeight - 8)) + 'px' : ''; });
  on(side, 'click', 'a', () => { if (mini()) closeSubs(); drawer(false); });
  document.addEventListener('click', (e) => { if (e.target.closest('#more')) { drawer(true); return; } if (!e.target.closest('#side')) { if (mini()) closeSubs(); drawer(false); } if (!e.target.closest('#seek,#find')) hide(); if (e.target.closest('[data-create]')) create(); document.querySelectorAll('details.drop[open]').forEach((d) => { if (!d.contains(e.target)) d.open = false; }); });
  document.addEventListener('keydown', (e) => { if (e.key === 'Escape') { if (mini()) closeSubs(); drawer(false); hide(); document.querySelectorAll('details.drop[open]').forEach((d) => { d.open = false; d.querySelector('summary').focus(); }); } if ((e.key === '/' && !e.target.closest('input,textarea,select,dialog')) || (e.key === 'k' && (e.ctrlKey || e.metaKey))) { e.preventDefault(); q.focus(); } });
  by('burger').onclick = () => { closeSubs(); document.body.classList.toggle('mini'); mark(); };
  function create() { const d = modal('What do you want to add?', h`<div class="pickers">${[['subscribers--new', 'adduser', 'User'], ['issuing-invoice', 'bill', 'Bill'], ['managers--new', 'tie', 'Manager'], ['packages--new', 'list', 'Plan'], ['nas--new', 'server', 'Router'], ['new-installations', 'tower', 'New connection']].map(([r, ic, l]) => h`<a href="#${r}"><span class="ic">${icon(ic)}</span>${l}</a>`)}</div>`); on(d, 'click', 'a', () => d.close()); }

  // Search over users and pages
  const q = by('seek-q'), hits = by('hits'); let sel = 0;
  const hide = () => { document.body.classList.remove('seeking'); hits.hidden = true; q.setAttribute('aria-expanded', 'false'); };
  const PAGES = () => g.MENU.flatMap(([n, ic, to]) => (Array.isArray(to) ? to.map(([r, l]) => [r, say(l), say(n), ic, l]) : [[to, say(n), '', ic, n]]));
  function seek() {
    const t = q.value.trim().toLowerCase(); if (!t) { hits.hidden = true; return; }
    const us = S.myUsers().filter((x) => `${x.username} ${x.phone} ${x.firstname} ${x.lastname}`.toLowerCase().includes(t)), ps = PAGES().filter((p) => `${p[1]} ${p[2]} ${p[4]}`.toLowerCase().includes(t)); sel = 0;
    hits.innerHTML = String(h`${us.length ? h`<b class="t">Users</b>${us.slice(0, 6).map((u) => h`<a role="option" href="#subscribers--${u.id}--general">${avatar(`${u.firstname || u.username} ${u.lastname || ''}`, !!u.online)}${u.username}<small>${u.firstname || ''} ${u.lastname || ''}</small></a>`)}` : ''}${ps.length ? h`<b class="t">Pages</b>${ps.slice(0, 6).map((p) => h`<a role="option" href="#${p[0]}">${icon(p[3])}${p[1]}<small>${p[2]}</small></a>`)}` : ''}${us.length || ps.length ? '' : h`<p>Nothing found for “${q.value.trim()}”. Try another word.</p>`}`);
    hits.hidden = false; q.setAttribute('aria-expanded', 'true'); pick();
  }
  const pick = () => hits.querySelectorAll('a').forEach((a, i) => { a.classList.toggle('sel', i === sel); a.setAttribute('aria-selected', String(i === sel)); if (i === sel) a.scrollIntoView({ block: 'nearest' }); });
  q.addEventListener('input', seek); q.addEventListener('focus', seek);
  q.addEventListener('keydown', (e) => { const n = hits.querySelectorAll('a').length; if (n && /^Arrow(Down|Up)$/.test(e.key)) { e.preventDefault(); sel = (sel + (e.key === 'ArrowDown' ? 1 : n - 1)) % n; pick(); } });
  by('seek').addEventListener('submit', (e) => { e.preventDefault(); hits.querySelectorAll('a')[sel]?.click(); });
  on(hits, 'click', 'a', () => { q.value = ''; q.blur(); hide(); });
  document.getElementById('back').onclick = () => { S.db.me = 1; S.save(); shell(); location.hash = 'home'; render(); toast('You are the main admin again'); };

  by('find').onclick = () => { document.body.classList.add('seeking'); q.focus(); };

  // Light or dark. Light is the normal one; the choice is remembered on this device.
  const applyLook = () => { const dark = look.theme === 'dark'; document.documentElement.dataset.theme = dark ? 'dark' : 'light'; by('look').replaceChildren(node(icon(dark ? 'sun' : 'moon'))); by('look').setAttribute('aria-label', dark ? 'Use light colors' : 'Use dark colors'); };
  by('look').onclick = () => { look.theme = look.theme === 'dark' ? 'light' : 'dark'; applyLook(); try { localStorage.setItem('sr-look', JSON.stringify(look)); } catch { /* not remembered */ } };

  g.App = { go(r) { if (location.hash === '#' + r) render(); else location.hash = r; }, refresh() { if (g.App.hold) { g.App.hold = false; return; } render(true); shell(); }, shell };
  S.load(); applyLook(); shell(); addEventListener('hashchange', () => render()); render();
})(window);
