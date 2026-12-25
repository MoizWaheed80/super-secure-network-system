// Runs inside the page. Collects structure (safe to describe) and values (stay on this computer).
export function extractPage() {
  const clean = (s) => (s || '').replace(/\s+/g, ' ').trim();
  const all = (sel, root = document) => [...root.querySelectorAll(sel)];
  const uniq = (a) => [...new Set(a.filter(Boolean))];
  const NAV = 'nav,aside,[role=navigation],[role=menu],[role=menubar],.sidebar,.main-sidebar,.sidebar-menu,.navbar,.menu,#menu,#sidebar';
  const BUTTON = 'button,input[type=submit],input[type=button],[role=button],a.btn,a.button';

  const labelOf = (el) => {
    const byFor = el.id && document.querySelector(`label[for="${CSS.escape(el.id)}"]`);
    const near = byFor || el.closest('label') || el.closest('.form-group,.mb-3,.field,.form-item')?.querySelector('label');
    return clean(near?.textContent || el.getAttribute('aria-label') || el.placeholder || '').slice(0, 100);
  };
  const field = (el) => ({
    label: labelOf(el), name: el.name || el.id || '',
    type: el.tagName === 'SELECT' ? 'dropdown' : el.tagName === 'TEXTAREA' ? 'long text' : el.type || 'text',
    required: !!el.required, choices: el.tagName === 'SELECT' ? el.options.length : undefined,
  });
  const inputs = 'input:not([type=hidden]):not([type=submit]):not([type=button]),select,textarea';

  const links = [];
  const addLink = (raw, el, text) => {
    if (!raw || /^(javascript|mailto|tel|data|blob):/i.test(raw) || raw === '#') return;
    try { links.push({ url: new URL(raw, document.baseURI).href, text: clean(text).slice(0, 80), nav: !!el.closest(NAV) }); } catch { /* bad address */ }
  };
  for (const a of all('a[href],area[href]')) addLink(a.getAttribute('href'), a, a.textContent || a.title);
  for (const e of all('[data-href],[data-url]')) addLink(e.dataset.href || e.dataset.url, e, e.textContent);
  for (const e of all('[onclick]')) {
    const m = e.getAttribute('onclick').match(/location(?:\.href)?\s*=\s*['"]([^'"]+)['"]\s*;?\s*$/);
    if (m) addLink(m[1], e, e.textContent);
  }

  const cells = [];
  for (const td of all('td,dd')) {
    const c = td.cloneNode(true);
    all(BUTTON + ',script,style', c).forEach((n) => n.remove());
    cells.push(clean(c.textContent).slice(0, 200));
  }
  // Grids built without a real table: everything inside a cell is data, buttons included.
  for (const g of all('[role=gridcell]')) cells.push(clean(g.textContent).slice(0, 200));
  for (const el of all('input,textarea')) {
    if (!['password', 'hidden', 'submit', 'button', 'checkbox', 'radio'].includes(el.type)) cells.push(clean(el.value).slice(0, 200));
  }
  for (const o of all('option')) cells.push(clean(o.textContent).slice(0, 200));

  const copy = document.documentElement.cloneNode(true);
  all('input[type=password]', copy).forEach((n) => n.removeAttribute('value'));

  return {
    title: clean(document.title),
    headings: uniq(all('h1,h2,h3,h4,legend,.card-title,.panel-title,.modal-title').map((e) => clean(e.textContent).slice(0, 100))).slice(0, 60),
    menu: uniq(all(NAV).flatMap((n) => all('a,button', n)).map((e) => clean(e.textContent).slice(0, 60))).slice(0, 300),
    tabs: uniq(all('[role=tab],.nav-tabs a').map((e) => clean(e.textContent).slice(0, 60))),
    cards: uniq(all('.small-box,.info-box,.stat,.stat-card,.widget,.card,.kpi').map((e) => clean(e.innerText || e.textContent)).filter((t) => t.length <= 90 && /\d/.test(t))).slice(0, 40),
    tables: all('table').map((t) => ({
      columns: all('thead th', t).length ? all('thead tr:last-child th', t).map((e) => clean(e.textContent).slice(0, 60)) : all('tr:first-child th', t).map((e) => clean(e.textContent).slice(0, 60)),
      rows: all('tbody tr', t).length,
    })).filter((t) => t.columns.length),
    forms: all('form').map((f) => ({
      method: (f.getAttribute('method') || 'get').toUpperCase(), action: f.getAttribute('action') || '',
      popup: !!f.closest('.modal,[role=dialog]'), fields: all(inputs, f).map(field),
    })).filter((f) => f.fields.length),
    looseFields: all(inputs).filter((e) => !e.closest('form')).map(field).slice(0, 60),
    buttons: uniq(all(BUTTON).filter((e) => !e.closest(NAV) && !e.closest('[role=gridcell]')).map((e) => clean(e.textContent || e.value || e.title || e.getAttribute('aria-label')).slice(0, 60))).slice(0, 80),
    labels: uniq(all('th,label').map((e) => clean(e.textContent).slice(0, 100))),
    links, values: uniq(cells),
    hasPassword: all('input[type=password]').some((e) => e.offsetParent !== null),
    html: '<!doctype html>\n' + copy.outerHTML,
  };
}
