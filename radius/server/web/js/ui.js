// Building blocks: safe templates, dialogs, forms, data tables and charts.
(function (g) {
  const S = g.Store, C = g.Calc, { say, val: sayVal, sayHtml } = g.Words, ICONS = g.ICONS;
  const esc = (v) => String(v ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  class Raw { constructor(s) { this.s = s; } toString() { return this.s; } }
  const raw = (s) => new Raw(s);
  const put = (v) => (v instanceof Raw ? v.s : Array.isArray(v) ? v.map(put).join('') : v === false || v === null || v === undefined ? '' : esc(v));
  /** Template tag. Every value is escaped unless it is itself made with h or raw. */
  const easy = new WeakMap();
  const h = (parts, ...vals) => { let t = easy.get(parts); if (!t) easy.set(parts, t = parts.map(sayHtml)); return raw(t.reduce((s, p, i) => s + put(vals[i - 1]) + p)); };
  const node = (t) => { const d = document.createElement('template'); d.innerHTML = String(t).trim(); return d.content.firstElementChild; };
  const on = (root, type, sel, fn) => root.addEventListener(type, (e) => { const t = e.target.closest(sel); if (t && root.contains(t)) fn(t, e); });

  const icon = (n) => raw(`<svg class="i" viewBox="0 0 256 256" aria-hidden="true">${ICONS[n] || ICONS.list}</svg>`);

  const date = (t) => (t ? new Date(t).toLocaleDateString('en-GB', { day: '2-digit', month: 'short', year: 'numeric' }) : 'Never');
  const when = (t) => (t ? date(t) + ', ' + new Date(t).toLocaleTimeString('en-GB', { hour: '2-digit', minute: '2-digit' }) : 'Never');
  const ymd = (t) => { const d = new Date(t), p = (n) => String(n).padStart(2, '0'); return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}`; };
  const tag = (text, tone) => h`<span class="tag ${tone || 'plain'}">${sayVal(text)}</span>`;
  /** Initials of a name. dot: true or false shows online or offline. */
  const avatar = (name, dot, cls = '') => { const s = String(name || '?'), w = s.split(/[\s_.-]+/).filter(Boolean); return h`<span class="av ${cls}" aria-hidden="true">${((w[0]?.[0] || '?') + (w[1]?.[0] || '')).toUpperCase()}${dot === undefined ? '' : h`<i class="${dot ? 'yes' : ''}"></i>`}</span>`; };
  const link = (route, text) => h`<a href="#${route}">${text}</a>`;

  function toast(text, bad) { text = say(text); const t = node(h`<div class="toast ${bad ? 'bad' : ''}" role="${bad ? 'alert' : 'status'}">${text}</div>`); document.getElementById('toasts').append(t); setTimeout(() => t.remove(), bad ? 7000 : 3500); }
  /** Runs a change, saves it, and shows either the result or the reason it was refused. */
  function attempt(fn, done) { try { const r = fn(); S.save(); if (done) toast(typeof done === 'function' ? done(r) : done); return true; } catch (e) { if (!e.user) console.error(e); toast(e.user ? e.message : 'That did not work and nothing was saved. Please try again.', true); return false; } }

  function modal(title, body, { wide, foot } = {}) {
    const back = document.activeElement; title = say(title);
    const d = node(h`<dialog class="${wide ? 'wide' : ''}" aria-label="${title}"><header><h2>${title}</h2><button class="icon" data-close aria-label="Close">${icon('x')}</button></header><div class="body"></div></dialog>`);
    const slot = d.querySelector('.body'); if (body instanceof Node) slot.append(body); else slot.innerHTML = String(body);
    if (foot) d.append(foot);
    on(d, 'click', '[data-close]', () => d.close());
    d.addEventListener('click', (e) => { if (e.target === d) d.close(); });
    d.addEventListener('close', () => { d.remove(); if (back && back.isConnected) back.focus(); });
    document.body.append(d); d.showModal(); return d;
  }
  function confirm(title, text, yes, fn) {
    const f = node(h`<footer class="foot"><button class="btn" data-close>Cancel</button><button class="btn danger">${say(yes)}</button></footer>`);
    const d = modal(title, h`<p>${say(text)}</p>`, { foot: f }); f.querySelector('.danger').onclick = () => { d.close(); fn(); };
  }

  let uid = 0;
  /** fields: {k,label,type,opts,req,hint,wide,min,max,value}. opts are strings or [value,label]. */
  function field(f, v) {
    f = { ...f, label: say(f.label), hint: say(f.hint) }; const word = (ov, ol) => (ov === ol ? sayVal(ol) : typeof ov === 'string' && ov !== '' && isNaN(ov) ? say(ol) : ol);
    const id = 'f' + ++uid + '-' + f.k, val = v ?? f.value ?? '', a = raw(`id="${id}" name="${esc(f.k)}" ${f.req ? 'required' : ''} ${f.min !== undefined ? `min="${f.min}"` : ''} ${f.max !== undefined ? `max="${f.max}"` : ''} ${f.ro ? 'readonly' : ''}`);
    const lab = h`<label for="${id}">${f.label}${f.req ? h` <span class="req" title="Required">*</span>` : ''}</label>`, hint = f.hint ? h`<small>${f.hint}</small>` : '';
    if (f.type === 'toggle') return h`<div class="field tog"><input type="checkbox" role="switch" ${a} ${val ? raw('checked') : ''}>${lab}${hint}</div>`;
    if (f.type === 'checks') return h`<fieldset class="field wide ${f.ticks ? 'ticks' : ''}"><legend>${f.label}</legend><div class="checks">${f.opts.map((o) => { const [ov, ol] = Array.isArray(o) ? o : [o, o]; return h`<label><input type="checkbox" data-many="${f.k}" value="${ov}" ${(val || []).map(String).includes(String(ov)) ? raw('checked') : ''}> ${ol}</label>`; })}</div></fieldset>`;
    let c;
    if (f.type === 'select') c = h`<select ${a}>${(typeof f.opts === 'function' ? f.opts() : f.opts).map((o) => { const [ov, ol] = Array.isArray(o) ? o : [o, o]; return h`<option value="${ov}" ${String(ov) === String(val) ? raw('selected') : ''}>${word(ov, ol)}</option>`; })}</select>`;
    else if (f.type === 'textarea') c = h`<textarea rows="3" ${a}>${val}</textarea>`;
    else if (f.type === 'file') c = h`<input type="file" ${a} accept="${f.accept || 'image/*'}">`;
    else { const t = f.type || 'text'; c = h`<input type="${t}" ${a} value="${t === 'date' && typeof val === 'number' ? (val ? ymd(val) : '') : val}" ${t === 'number' ? raw(`step="${f.step || 'any'}" inputmode="decimal"`) : ''} ${t === 'password' ? raw('autocomplete="new-password"') : ''} ${f.list ? raw(`list="${id}-l"`) : ''}>${f.list ? h`<datalist id="${id}-l">${f.list().map((x) => h`<option value="${x}">`)}</datalist>` : ''}`; }
    return h`<div class="field ${f.wide || f.type === 'textarea' ? 'wide' : ''}">${lab}${c}${hint}</div>`;
  }
  const problem = (i) => { const v = i.validity; return v.valueMissing ? 'please fill this in.' : v.badInput ? 'please write a number.' : v.rangeUnderflow ? `please use ${i.min} or more.` : v.rangeOverflow ? `please use ${i.max} or less.` : v.typeMismatch ? 'please write it like name@example.com.' : 'please check this and try again.'; };
  function form(sections, values, submit, { button = 'Save', cancel } = {}) {
    if (sections[0] && sections[0].k) sections = [{ fields: sections }];
    const el = node(h`<form class="form" novalidate>${sections.map((s) => { const inner = h`${s.note ? h`<p class="note">${say(s.note)}</p>` : ''}<div class="grid2">${s.fields.map((f) => field(f, values?.[f.k]))}</div>`; return s.fold ? h`<details class="panel fold" ${s.fold(values || {}) ? raw('open') : ''}><summary><h2>${say(s.title)}</h2><span>${say(s.about)}</span>${icon('down')}</summary>${inner}</details>` : h`<section class="${s.title ? 'panel' : ''}">${s.title ? h`<h2>${say(s.title)}</h2>` : ''}${inner}</section>`; })}<p class="error" role="alert" hidden></p><footer class="foot">${cancel === false ? '' : h`<button type="button" class="btn" data-cancel>Cancel</button>`}<button class="btn main">${say(button)}</button></footer></form>`);
    const all = sections.flatMap((s) => s.fields);
    const read = () => { const out = {}; for (const f of all) {
      if (f.type === 'checks') { out[f.k] = [...el.querySelectorAll(`[data-many="${f.k}"]:checked`)].map((x) => x.value); continue; }
      const i = el.elements[f.k]; if (!i) continue;
      out[f.k] = f.type === 'toggle' ? i.checked : f.type === 'number' ? (i.value === '' ? 0 : Number(i.value)) : f.type === 'date' ? (i.value ? new Date(i.value + 'T12:00').getTime() : 0) : f.type === 'file' ? (i.files[0]?.name || values?.[f.k] || '') : f.num ? Number(i.value) : i.value.trim(); } return out; };
    el.read = read;
    // Boxes that only matter with another choice stay hidden until that choice is made.
    const linked = all.filter((f) => f.when), sync = () => { const v = read(); linked.forEach((f) => { const x = f.type === 'checks' ? [...el.querySelectorAll(`[data-many="${f.k}"]`)] : [el.elements[f.k]]; x.forEach((i) => { const box = i?.closest('.field'); if (box) box.hidden = !f.when(v); }); }); };
    if (linked.length) { el.addEventListener('input', sync); el.addEventListener('change', sync); sync(); }
    el.addEventListener('submit', (e) => { e.preventDefault(); const bad = [...el.elements].find((i) => i.willValidate && !i.closest('.field[hidden]') && !i.checkValidity()), p = el.querySelector('.error');
      el.querySelectorAll('[aria-invalid]').forEach((i) => i.removeAttribute('aria-invalid'));
      if (bad) { bad.setAttribute('aria-invalid', 'true'); p.textContent = `${(bad.labels?.[0]?.firstChild?.textContent || 'A field').trim()}: ${problem(bad)}`; p.hidden = false; const d = bad.closest('details'); if (d) d.open = true; bad.focus(); return; }
      p.hidden = true; submit(read(), el); });
    el.querySelector('[data-cancel]')?.addEventListener('click', () => { const d = el.closest('dialog'); if (d) d.close(); else if (typeof cancel === 'function') cancel(); else history.back(); });
    return el;
  }
  /** A form in a dialog. fn does the change; the dialog stays open if the change is refused. */
  function ask(title, fields, values, fn, { button, done, wide, note } = {}) {
    const f = form(fields, values, (v) => { if (attempt(() => fn(v), done === false ? '' : done || 'Saved')) { d.close(); g.App.refresh(); } }, { button });
    const box = document.createElement('div'); if (note) box.append(node(h`<p class="note">${say(note)}</p>`)); box.append(f);
    const d = modal(title, box, { wide }); f.querySelector('input:not([type=checkbox]),select,textarea')?.focus(); return { d, f };
  }

  async function download(name, text, type = 'text/csv') {
    try {
      const api = g.claude?.use ? await g.claude.use('downloads') : undefined;
      if (api) { await api.save({ filename: name, data: new Blob([text], { type }) }); return; }
      if (api === null) { showText(name, text); return; }
      const a = document.createElement('a'); a.href = URL.createObjectURL(new Blob([text], { type })); a.download = name; a.click(); setTimeout(() => URL.revokeObjectURL(a.href), 5000);
    } catch { toast('The file was not saved. Please try again.', true); }
  }
  function showText(name, text) { const b = node(h`<div><p>This page cannot save files. Copy the text instead.</p><textarea rows="12" readonly aria-label="${name}">${text}</textarea><p><button class="btn main">Copy</button></p></div>`); b.querySelector('button').onclick = () => navigator.clipboard.writeText(text).then(() => toast('Copied'), () => toast('Copying did not work. Hold on the text, choose all, then copy.', true)); modal(name, b, { wide: true }); }
  /** Text that a spreadsheet would run as a formula is prefixed so it stays text. */
  const csv = (rows) => '\ufeff' + rows.map((r) => r.map((c) => { let s = String(c ?? ''); if (/^[=+\-@\t]/.test(s) && !/^-?[\d.,]+$/.test(s)) s = "'" + s; return /[",\n]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s; }).join(',')).join('\r\n');

  const prefs = (id, v) => { try { const k = 'sr2-table-' + id; if (v) localStorage.setItem(k, JSON.stringify(v)); else return JSON.parse(localStorage.getItem(k)) || {}; } catch { return {}; } };
  // The icon in front of each row, by the kind of list.
  const ROW_ICONS = [[/invoice|receipt/, 'bill'], [/journal|debt|transfer|payment|gateway/, 'coins'], [/session|online|login/, 'wifi'], [/activation|history|extra|renewal/, 'clock'], [/manager|acl/, 'tie'], [/nas|pool|net-|freezone|sites/, 'server'], [/profile|polic|addon|widget/, 'list'], [/ticket|comms|announce|calls|email|notif/, 'chat'], [/repair|install|section|check/, 'tower'], [/backup/, 'disk'], [/log/, 'log']];
  const rowIcon = (id) => ROW_ICONS.find(([r]) => r.test(id))?.[1] || 'paper';
  /**
   * Data table. cols: {k,label,get,show,num,date,opts,hide,lead,spot}. On phones a row shows the lead column, the 'mid' one under it and the 'end' one on the right. get returns the sortable value, show returns what is displayed.
   * actions: {label,run(rows),need:'any'|'one'|'some',danger,line}. Rows are read again on every draw.
   */
  function table({ id, cols, rows, actions = [], add, filters = {}, sort, tools, empty = 'Nothing here yet.', onOpen, total }) {
    cols = cols.map((c) => ({ ...c, label: say(c.label) }));
    const p = prefs(id), st = { q: '', page: 0, size: p.size || 10, sort: sort || ['id', -1], hide: new Set(p.hide || cols.filter((c) => c.hide).map((c) => c.k)), dense: p.dense || 0, f: { ...filters }, sel: new Set(), every: 0 };
    const el = node(h`<section class="table panel"><div class="bar"></div><div class="filters" hidden></div><div class="phone"></div><div class="scroll" tabindex="0" aria-label="Table"></div><div class="pager"></div></section>`);
    const val = (c, r) => (c.get ? c.get(r) : r[c.k]), txt = (c, r) => { const v = val(c, r); return c.date ? when(v) : c.money ? S.money(v) : v === true ? 'Yes' : v === false ? 'No' : (c.opts ? sayVal(v) : v) ?? ''; };
    const cell = (c, r) => (c.show ? c.show(r) : typeof val(c, r) === 'boolean' ? tag(val(c, r) ? 'Yes' : 'No', val(c, r) ? 'good' : 'plain') : txt(c, r));
    const shown = () => cols.filter((c) => !st.hide.has(c.k));
    function data() {
      let a = rows(); const q = st.q.toLowerCase();
      if (q) a = a.filter((r) => cols.some((c) => String(txt(c, r)).toLowerCase().includes(q)));
      for (const [k, v] of Object.entries(st.f)) { if (v === '' || v === undefined) continue; const c = cols.find((x) => x.k === k); if (c) a = a.filter((r) => (c.opts ? String(txt(c, r)) === String(v) : String(txt(c, r)).toLowerCase().includes(String(v).toLowerCase()))); }
      const c = cols.find((x) => x.k === st.sort[0]) || { k: st.sort[0] };
      return [...a].sort((x, y) => { const m = val(c, x), n = val(c, y); return (typeof m === 'number' && typeof n === 'number' ? m - n : String(m ?? '').localeCompare(String(n ?? ''), undefined, { numeric: true })) * st.sort[1] || (y.id || 0) - (x.id || 0); });
    }
    const chosen = () => rows().filter((r) => st.sel.has(r.id));
    function bar() {
      const n = st.sel.size, active = Object.values(st.f).filter((v) => v !== '' && v !== undefined).length;
      el.querySelector('.bar').innerHTML = String(h`<label class="find">${icon('search')}<input type="search" placeholder="Search this list" aria-label="Search this list" value="${st.q}"></label>
        <div class="tools">${add ? h`<button class="btn ${n ? '' : 'main'}" data-add>${icon('plus')}${say(add.label || 'Add')}</button>` : ''}
        ${actions.length ? h`<details class="drop"><summary class="btn ${n ? 'main' : ''}">Actions${n ? ` (${n})` : ''}${icon('down')}</summary><div class="menu">${actions.map((a, i) => { const off = (a.need === 'one' && n !== 1) || (a.need === 'some' && !n); return h`${a.line ? raw('<hr>') : ''}<button data-act="${i}" class="${a.danger ? 'bad' : ''}" ${off ? raw('disabled') : ''}>${say(a.label)}${off ? h`<small>${a.need === 'one' ? 'tick one first' : 'tick some first'}</small>` : ''}</button>`; })}</div></details>` : ''}
        <button class="btn" data-filter aria-expanded="${!el.querySelector('.filters').hidden}">${icon('filter')}<span>Filter${active ? ` (${active})` : ''}</span></button>
        <details class="drop"><summary class="btn sq" aria-label="More for this list" title="More for this list">${icon('dots')}</summary><div class="menu"><button data-export>Save as file${icon('save')}</button><button data-dense>Row height: ${['normal', 'small', 'big'][st.dense]}${icon('rows')}</button><hr><b>Update by itself</b><div class="nums">${[0, 5, 10, 30, 60].map((s) => h`<button data-every="${s}" aria-pressed="${st.every === s}">${s ? s + ' sec' : 'Off'}</button>`)}</div><hr><b>Show in the list</b>${cols.map((c) => h`<label><input type="checkbox" data-col="${c.k}" ${st.hide.has(c.k) ? '' : raw('checked')}> ${c.label}</label>`)}</div></details>${tools || ''}</div>`);
    }
    function filtersBox() {
      el.querySelector('.filters').innerHTML = String(h`${cols.map((c) => { const i = `flt-${id}-${c.k}`; return h`<div class="field"><label for="${i}">${c.label}</label>${c.opts ? h`<select id="${i}" data-f="${c.k}"><option value="">All</option>${[...new Set(rows().map((r) => String(txt(c, r))))].concat(st.f[c.k] || []).filter((v, k, a) => v !== '' && a.indexOf(v) === k).sort().map((v) => h`<option ${String(st.f[c.k]) === v ? raw('selected') : ''}>${v}</option>`)}</select>` : h`<input id="${i}" data-f="${c.k}" value="${st.f[c.k] || ''}">`}</div>`; })}<button class="btn" data-clear>Clear filters</button>`);
    }
    function body() {
      const all = data(), pages = Math.max(1, Math.ceil(all.length / st.size)); st.page = Math.min(st.page, pages - 1);
      const part = all.slice(st.page * st.size, (st.page + 1) * st.size), vis = shown(), lead = vis.find((c) => c.lead) || vis.find((c) => /^(username|name|shortname|subject|invoice_number|receipt_number|reference|event|operation|user|attribute)$/.test(c.k)) || vis[0], others = vis.filter((c) => c !== lead), end = others.find((c) => c.spot === 'end') || others.find((c) => c.money) || others.find((c) => c.num) || others.find((c) => c.opts), mid = others.find((c) => c.spot === 'mid' && c !== end) || others.find((c) => c.date && c !== end) || others.find((c) => c !== end), side = new Set(others.filter((c) => c !== end && c !== mid)), full = part.length && part.every((r) => st.sel.has(r.id));
      el.className = `table panel d${st.dense} ${actions.length ? '' : 'no-pick'}`;
      const keep = el.querySelector('.scroll').scrollLeft;
      el.querySelector('.scroll').innerHTML = String(h`<table><thead><tr><th class="pick"><input type="checkbox" data-all aria-label="Select all on this page" ${full ? raw('checked') : ''}></th>${vis.map((c) => h`<th class="${c.num || c.money ? 'num' : ''}" aria-sort="${st.sort[0] === c.k ? (st.sort[1] > 0 ? 'ascending' : 'descending') : 'none'}"><button data-sort="${c.k}">${c.label}<span aria-hidden="true">${st.sort[0] === c.k ? (st.sort[1] > 0 ? ' ↑' : ' ↓') : ''}</span></button></th>`)}</tr></thead>
        <tbody>${part.map((r) => h`<tr data-id="${r.id}" class="${st.sel.has(r.id) ? 'on' : ''}"><td class="pick"><input type="checkbox" data-row="${r.id}" aria-label="Select row" ${st.sel.has(r.id) ? raw('checked') : ''}></td>${vis.map((c) => h`<td data-l="${c.label}" class="${c.num || c.money ? 'num' : ''} ${c === lead ? 'first' : c === end ? 'end' : c === mid ? 'mid' : 'rest'}">${c === lead && !c.lead ? h`<span class="who"><span class="ic">${icon(rowIcon(id))}</span><span>${cell(c, r)}</span></span>` : cell(c, r)}</td>`)}${side.size ? h`<td class="pick more-cell"><button class="more" data-more aria-label="Show all details">${icon('down')}</button></td>` : ''}</tr>`)}</tbody>${total ? h`<tfoot><tr><td colspan="${vis.length + 1}">${total(all)}</td></tr></tfoot>` : ''}</table>${part.length ? '' : h`<p class="empty">${st.q || Object.values(st.f).some(Boolean) ? 'Nothing found. Try another word, or show all again.' : say(empty)}</p>`}`);
      el.querySelector('.scroll').scrollLeft = keep;
      el.querySelector('.phone').innerHTML = part.length ? String(h`<input type="checkbox" data-all aria-label="Select all on this page" ${full ? raw('checked') : ''}><label>Sort by <select data-order>${st.sort[0] === 'id' ? raw('<option value="">Newest</option>') : ''}${vis.flatMap((c) => [[`${c.k}|1`, c.label], [`${c.k}|-1`, c.label + ', last to first']]).map(([v, l]) => h`<option value="${v}" ${v === st.sort.join('|') ? raw('selected') : ''}>${l}</option>`)}</select></label>`) : '';
      el.querySelector('.pager').innerHTML = String(h`<label>Show <select data-size aria-label="Rows per page">${[10, 25, 50, 100].map((n) => h`<option ${n === st.size ? raw('selected') : ''}>${n}</option>`)}</select></label><span>${all.length ? st.page * st.size + 1 : 0} to ${Math.min(all.length, (st.page + 1) * st.size)} of ${all.length.toLocaleString('en')}</span>${actions.length && full && all.length > part.length ? (all.every((r) => st.sel.has(r.id)) ? h`<button class="btn" data-every-row="0">Untick all</button>` : h`<button class="btn" data-every-row="1">Tick all ${all.length.toLocaleString('en')}</button>`) : ''}<button class="icon" data-go="-1" aria-label="Previous page" ${st.page ? '' : raw('disabled')}>${icon('left')}</button><button class="icon" data-go="1" aria-label="Next page" ${st.page < pages - 1 ? '' : raw('disabled')}>${icon('right')}</button>`);
    }
    const keepPrefs = () => prefs(id, { size: st.size, hide: [...st.hide], dense: st.dense });
    const draw = () => { const live = new Set(rows().map((r) => r.id)); st.sel.forEach((i) => live.has(i) || st.sel.delete(i)); bar(); filtersBox(); body(); };
    on(el, 'input', '[type=search]', (t) => { st.q = t.value; st.page = 0; body(); });
    on(el, 'click', '[data-add]', () => (typeof add.run === 'function' ? add.run() : g.App.go(add.run)));
    on(el, 'click', '[data-act]', (t) => { t.closest('details').open = false; actions[t.dataset.act].run(chosen()); });
    on(el, 'click', '[data-every]', (t) => { st.every = +t.dataset.every; clearInterval(el.timer); if (st.every) el.timer = setInterval(() => (el.isConnected ? body() : clearInterval(el.timer)), st.every * 1000); bar(); });
    on(el, 'change', '[data-col]', (t) => { if (t.checked) st.hide.delete(t.dataset.col); else st.hide.add(t.dataset.col); keepPrefs(); body(); });
    on(el, 'click', '[data-filter]', (t) => { const f = el.querySelector('.filters'); f.hidden = !f.hidden; t.setAttribute('aria-expanded', !f.hidden); });
    const flt = (t) => { st.f[t.dataset.f] = t.value; st.page = 0; body(); };
    on(el, 'input', 'input[data-f]', flt); on(el, 'change', 'select[data-f]', flt);
    on(el, 'click', '[data-clear]', () => { st.f = {}; draw(); });
    on(el, 'click', '[data-dense]', () => { st.dense = (st.dense + 1) % 3; keepPrefs(); bar(); body(); });
    on(el, 'click', '[data-export]', () => download(`${id}.csv`, csv([shown().map((c) => c.label), ...data().map((r) => shown().map((c) => txt(c, r)))])));
    on(el, 'click', '[data-sort]', (t) => { const k = t.dataset.sort; st.sort = [k, st.sort[0] === k ? -st.sort[1] : 1]; body(); });
    on(el, 'change', '[data-order]', (t) => { const [k, d] = t.value.split('|'); if (k) { st.sort = [k, +d]; st.page = 0; body(); } });
    on(el, 'change', '[data-row]', (t) => { if (t.checked) st.sel.add(+t.dataset.row); else st.sel.delete(+t.dataset.row); bar(); body(); });
    on(el, 'change', '[data-all]', (t) => { el.querySelectorAll('[data-row]').forEach((x) => (t.checked ? st.sel.add(+x.dataset.row) : st.sel.delete(+x.dataset.row))); bar(); body(); });
    on(el, 'click', '[data-every-row]', (t) => { data().forEach((r) => (t.dataset.everyRow === '1' ? st.sel.add(r.id) : st.sel.delete(r.id))); bar(); body(); });
    on(el, 'click', '[data-more]', (t) => { t.closest('tr').classList.toggle('wide'); });
    on(el, 'change', '[data-size]', (t) => { st.size = +t.value; st.page = 0; keepPrefs(); body(); });
    on(el, 'click', '[data-go]', (t) => { st.page += +t.dataset.go; body(); });
    if (onOpen) on(el, 'dblclick', 'tr[data-id]', (t) => onOpen(rows().find((r) => r.id === +t.dataset.id)));
    draw(); el.redraw = draw; el.redrawRows = body; return el;
  }

  // Charts. Colours come from the page's chart tokens; every chart has a hover label and a table of its values.
  let tip;
  const showTip = (e, text) => { tip = tip || document.body.appendChild(node('<div class="tip" role="status"></div>')); tip.textContent = text; tip.hidden = false; const w = tip.offsetWidth; tip.style.left = Math.max(8, Math.min(innerWidth - w - 8, e.clientX - w / 2)) + 'px'; tip.style.top = Math.max(8, e.clientY - 46) + 'px'; };
  const hideTip = () => { if (tip) tip.hidden = true; };
  const nice = (m) => { if (m <= 0) return 1; const p = 10 ** Math.floor(Math.log10(m)); return [1, 2, 2.5, 5, 10].map((k) => k * p).find((k) => k >= m); };
  /** type 'bar' or 'line'. series: [{name, data:[numbers]}], at most three. */
  function chart({ title, labels, series, type = 'bar', fmt = (v) => v.toLocaleString('en'), height = 240 }) {
    const el = node(h`<figure class="chart"><figcaption><strong>${say(title)}</strong>${series.length > 1 ? h`<span class="legend">${series.map((s, i) => h`<span><i style="background:var(--c${i + 1})"></i>${say(s.name)}</span>`)}</span>` : ''}</figcaption><div class="plot"></div><details><summary>Show the numbers</summary><div class="scroll"><table><thead><tr><th></th>${series.map((s) => h`<th class="num">${say(s.name)}</th>`)}</tr></thead><tbody>${labels.map((l, i) => h`<tr><td>${l}</td>${series.map((s) => h`<td class="num">${fmt(s.data[i] || 0)}</td>`)}</tr>`)}</tbody></table></div></details></figure>`);
    const plot = el.querySelector('.plot');
    function draw() {
      const W = plot.clientWidth; if (!W) return;
      const max = nice(Math.max(...series.flatMap((s) => s.data), 0)), ticks = [0, max / 2, max], L = Math.max(...ticks.map((t) => fmt(t).length)) * 8.4 + 10, B = 24, T = 10, H = height, iw = W - L - 6, ih = H - B - T, n = labels.length || 1, step = iw / n;
      const y = (v) => T + ih - v / max * ih, every = Math.ceil(n * Math.max(...labels.map((l) => String(l).length), 1) * 7.5 / iw), x = (i) => L + step * (i + 0.5);
      let s = ticks.map((t) => `<line x1="${L}" x2="${W}" y1="${y(t)}" y2="${y(t)}" class="gl"/><text x="${L - 8}" y="${y(t) + 4}" text-anchor="end">${esc(fmt(t))}</text>`).join('');
      s += labels.map((l, i) => (i % every ? '' : `<text x="${x(i)}" y="${H - 6}" text-anchor="middle">${esc(l)}</text>`)).join('');
      if (type === 'bar') { const bw = Math.min(26, Math.max(2, (step * 0.7 - 2 * (series.length - 1)) / series.length)), all = bw * series.length + 2 * (series.length - 1);
        series.forEach((se, k) => se.data.forEach((v, i) => { const hgt = v / max * ih; if (hgt <= 0) return; const r = Math.min(4, bw / 2, hgt), x0 = x(i) - all / 2 + k * (bw + 2), y0 = y(v), y1 = y(0); s += `<path d="M${x0} ${y1}V${y0 + r}Q${x0} ${y0} ${x0 + r} ${y0}H${x0 + bw - r}Q${x0 + bw} ${y0} ${x0 + bw} ${y0 + r}V${y1}Z" fill="var(--c${k + 1})"/>`; }));
      } else series.forEach((se, k) => { const pts = se.data.map((v, i) => `${x(i)} ${y(v)}`); s += (series.length === 1 ? `<path d="M${x(0)} ${y(0)}L${pts.join('L')}L${x(se.data.length - 1)} ${y(0)}Z" fill="var(--c1)" opacity=".13"/>` : '') + `<path d="M${pts.join('L')}" fill="none" stroke="var(--c${k + 1})" stroke-width="2" stroke-linejoin="round"/>`; });
      s += '<line class="cross" y1="' + T + '" y2="' + (T + ih) + '" visibility="hidden"/>';
      plot.innerHTML = `<svg viewBox="0 0 ${W} ${H}" width="${W}" height="${H}" role="img" aria-label="${esc(say(title))}">${s}</svg>`;
      const svg = plot.firstChild, cross = svg.querySelector('.cross');
      svg.onpointermove = (e) => { const i = Math.floor((e.clientX - svg.getBoundingClientRect().left - L) / step); if (i < 0 || i >= n) { hideTip(); return; } cross.setAttribute('x1', x(i)); cross.setAttribute('x2', x(i)); cross.setAttribute('visibility', 'visible'); showTip(e, `${labels[i]}: ` + series.map((se) => (series.length > 1 ? say(se.name) + ' ' : '') + fmt(se.data[i] || 0)).join(', ')); };
      svg.onpointerleave = () => { hideTip(); cross.setAttribute('visibility', 'hidden'); };
    }
    new ResizeObserver(draw).observe(plot); return el;
  }
  /** Horizontal bars for ranked lists. items: [{label, value, route}] */
  function ranks(title, items, fmt) { const max = Math.max(...items.map((i) => i.value), 1); return node(h`<section class="ranks"><h3>${say(title)}</h3>${items.length ? h`<ol>${items.map((i) => h`<li><span>${i.route ? link(i.route, say(i.label)) : say(i.label)}</span><b>${fmt(i.value)}</b><i style="width:${Math.max(1, i.value / max * 100)}%"></i></li>`)}</ol>` : h`<p class="empty">No data for this period.</p>`}</section>`); }

  const page = (title, sub, ...kids) => { const d = document.createElement('div'); d.className = 'page'; d.append(node(h`<header class="head"><h1>${say(title)}</h1>${sub ? h`<p>${say(sub)}</p>` : ''}</header>`)); kids.flat().filter(Boolean).forEach((k) => d.append(k instanceof Node ? k : node(k))); return d; };
  const facts = (list) => h`<dl class="facts">${list.map(([k, v]) => h`<div><dt>${say(k)}</dt><dd>${v === '' || v === null || v === undefined ? '–' : sayVal(v)}</dd></div>`)}</dl>`;
  const tabs = (items, now) => h`<nav class="tabs scroll" aria-label="Sections">${items.map(([r, l]) => h`<a href="#${r}" ${r === now ? raw('aria-current="page"') : ''}>${say(l)}</a>`)}</nav>`;
  g.UI = { h, raw, esc, node, on, icon, date, when, ymd, tag, avatar, link, toast, attempt, modal, confirm, form, field, ask, download, csv, table, chart, ranks, page, facts, tabs, say, sayVal, C, S };
})(window);
