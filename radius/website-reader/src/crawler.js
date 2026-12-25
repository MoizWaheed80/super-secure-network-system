import fs from 'node:fs';
import path from 'node:path';
import crypto from 'node:crypto';
import { extractPage } from './extract.js';
import { linkRisk, isReadRequest, isPlainMenuText } from './safety.js';
import { shape } from './redact.js';

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

/** Same page with different ids gets the same key. */
export function pageKey(url) {
  const u = new URL(url);
  const num = (s) => s.replace(/[0-9a-f]{8}-[0-9a-f-]{27,}/gi, '{n}').replace(/\d+/g, '{n}');
  const q = [...u.searchParams].filter(([k]) => !/^(_|t|ts|token|csrf|sort|order|dir|page|per_page|limit|offset)$/i.test(k) || /[a-z]{3}/i.test(u.searchParams.get(k)))
    .map(([k, v]) => `${k}=${num(v)}`).sort().join('&');
  const hash = /^#!?\//.test(u.hash) ? num(u.hash.split('?')[0]) : '';
  return num(u.pathname).replace(/\/+$/, '') + (q ? '?' + q : '') + hash;
}

const familyOf = (key) => key.replace(/[^/=]+$/, '*');

export class Crawler {
  constructor({ context, page, outDir, maxPages = 400, delay = 400, log = console.log, askLogin }) {
    Object.assign(this, { context, page, outDir, maxPages, delay, log, askLogin });
    this.host = new URL(page.url()).host;
    this.pages = []; this.api = new Map(); this.skipped = new Map(); this.blocked = new Map();
    this.done = new Set(); this.queue = []; this.queued = new Set(); this.families = new Map();
    this.scripts = new Set(); this.auto = false; this.pending = new Set();
    for (const d of ['pages', 'screens', 'scripts', 'answers']) fs.mkdirSync(path.join(outDir, d), { recursive: true });
    context.on('response', (r) => { const p = this.#onResponse(r).catch(() => {}); this.pending.add(p); p.finally(() => this.pending.delete(p)); });
    // In automatic mode pop-up questions are answered "cancel". While the person drives, they answer.
    const onDialog = (d) => { if (this.auto) d.dismiss().catch(() => {}); };
    context.pages().forEach((p) => p.on('dialog', onDialog));
    context.on('page', (p) => p.on('dialog', onDialog));
  }

  async run() {
    this.auto = true;
    const guard = (route) => {
      const q = route.request();
      if (isReadRequest({ method: q.method(), url: q.url(), body: q.postData(), type: q.resourceType() })) return route.continue();
      const k = `${q.method()} ${q.url().split('?')[0]}`;
      this.blocked.set(k, (this.blocked.get(k) || 0) + 1);
      return route.abort();
    };
    await this.context.route('**/*', guard);
    try {
      this.#add({ url: this.page.url(), text: '', nav: true });
      await this.#exploreMenu();
      while (this.queue.length && this.pages.length < this.maxPages) {
        const next = this.queue.shift();
        if (!next.nav && this.#familyKnown(next.key)) { this.#skip(next.url, next.text, 'same layout as pages already read'); continue; }
        await this.#visit(next);
        await sleep(this.delay);
      }
      if (this.queue.length) this.log(`Stopped at the limit of ${this.maxPages} pages; ${this.queue.length} links were not opened.`);
      this.notOpened = this.queue.length;
    } finally {
      await this.context.unroute('**/*', guard);
      this.auto = false;
    }
  }

  /** Opens side-menu entries that are not ordinary links, to find the pages behind them. */
  async #exploreMenu() {
    const home = this.page.url();
    const find = () => {
      const areas = 'nav,aside,[role=navigation],.sidebar,.main-sidebar,.sidebar-menu,#sidebar,[class*=sidebar],[class*=side-nav],[class*=sidenav]';
      const seen = new Set();
      return [...document.querySelectorAll(areas)].flatMap((n) => [...n.querySelectorAll('a,button,li,[role=menuitem]')])
        .filter((e) => !seen.has(e) && seen.add(e))
        .filter((e) => { const h = e.tagName === 'A' && e.getAttribute('href'); return !h || h === '#' || /^javascript:/i.test(h); })
        .filter((e) => !(e.tagName === 'LI' && e.querySelector('a,button,[role=menuitem]')))
        .filter((e) => e.offsetParent !== null && !e.closest('form') && e.type !== 'submit');
    };
    const tried = new Set();
    for (let i = 0; i < 80; i++) {
      const texts = await this.page.evaluate(`(${find})().map((e) => (e.textContent || '').replace(/\\s+/g, ' ').trim())`).catch(() => []);
      const at = texts.findIndex((t) => !tried.has(t) && isPlainMenuText(t));
      if (at < 0) break;
      const text = texts[at];
      tried.add(text);
      await this.page.evaluate(`(${find})()[${at}]?.click()`).catch(() => {});
      await sleep(700);
      const d = await this.#read().catch(() => null);
      d?.links.forEach((l) => this.#add(l));
      if (this.page.url() !== home) {
        this.#add({ url: this.page.url(), text, nav: true });
        await this.page.goto(home, { waitUntil: 'domcontentloaded' }).catch(() => {});
        await this.settle();
      }
    }
  }

  async #visit(item, retried = false) {
    try {
      await this.page.goto(item.url, { waitUntil: 'domcontentloaded', timeout: 45000 });
    } catch (e) {
      if (/ERR_ABORTED|Download/.test(e.message)) return this.#skip(item.url, item.text, 'did not open as a page');
      this.log(`  Could not open ${item.text || item.key}`);
      return this.#skip(item.url, item.text, 'failed to open');
    }
    await this.settle();
    if (new URL(this.page.url()).host !== this.host) return this.#skip(item.url, item.text, 'goes to another website');
    const data = await this.#read();
    if (this.#signedOut(data)) {
      if (!retried && this.askLogin) {
        this.auto = false;
        await this.askLogin();
        this.auto = true;
        return this.#visit(item, true);
      }
      return this.#skip(item.url, item.text, 'asked for a login');
    }
    await this.#save(data, item);
  }

  #signedOut(d) {
    const fields = d.forms.flatMap((f) => f.fields);
    return d.hasPassword && fields.length <= 4 && d.menu.length < 5 && this.pages.some((p) => p.menu.length >= 5 || !p.hasPassword);
  }

  async settle() {
    await this.page.waitForLoadState('networkidle', { timeout: 6000 }).catch(() => {});
    await sleep(250);
  }

  async #read(page = this.page) {
    let main;
    for (const f of page.frames()) {
      let same = f === page.mainFrame();
      try { same ||= new URL(f.url()).host === this.host; } catch { /* blank frame */ }
      if (!same) continue;
      const d = await f.evaluate(extractPage).catch(() => null);
      if (!d) continue;
      if (!main) { main = d; continue; }
      for (const k of ['headings', 'menu', 'tabs', 'cards', 'tables', 'forms', 'looseFields', 'buttons', 'labels', 'links', 'values']) main[k].push(...d[k]);
    }
    if (!main) throw new Error('The page could not be read');
    return main;
  }

  async #save(d, item, page = this.page) {
    const url = page.url();
    const key = pageKey(url);
    if (this.done.has(key) && this.done.has(item.key)) return;
    const n = String(this.pages.length + 1).padStart(3, '0');
    fs.writeFileSync(path.join(this.outDir, 'pages', `${n}.html`), d.html);
    delete d.html;
    await page.screenshot({ path: path.join(this.outDir, 'screens', `${n}.png`), fullPage: true, timeout: 15000 }).catch(() => {});
    const rec = { n, url, key, linkText: item.text, inMenu: !!item.nav, ...d };
    this.pages.push(rec);
    this.done.add(key); this.done.add(item.key);
    fs.writeFileSync(path.join(this.outDir, 'pages', `${n}.json`), JSON.stringify(rec, null, 1));
    const fam = this.families.get(familyOf(key)) || new Map();
    const sig = crypto.createHash('md5').update(JSON.stringify([d.tables.map((t) => t.columns), d.forms.map((f) => f.fields.map((x) => x.name)), d.labels])).digest('hex');
    fam.set(sig, (fam.get(sig) || 0) + 1);
    this.families.set(familyOf(key), fam);
    for (const l of d.links) this.#add(l);
    const usual = (h) => this.pages.length > 3 && this.pages.filter((p) => p.headings.includes(h)).length > this.pages.length / 2;
    this.log(`  ${n}  ${d.headings.find((h) => !usual(h)) || item.text || key}   (${this.queue.length} left)`);
  }

  #familyKnown(key) { return [...(this.families.get(familyOf(key))?.values() || [])].some((c) => c >= 3); }

  #add({ url, text, nav }) {
    let u; try { u = new URL(url); } catch { return; }
    if (!/^https?:$/.test(u.protocol) || u.host !== this.host) return;
    if (!/^#!?\//.test(u.hash)) u.hash = '';
    const key = pageKey(u.href);
    if (this.done.has(key) || this.queued.has(key)) return;
    const risk = linkRisk(u.href, text);
    if (risk) return this.#skip(u.href, text, risk);
    this.queued.add(key);
    const item = { url: u.href, text, nav, key };
    if (!nav) { this.queue.push(item); return; }
    const at = this.queue.findIndex((q) => !q.nav); // menu pages first
    if (at < 0) this.queue.push(item); else this.queue.splice(at, 0, item);
  }

  #skip(url, text, reason) {
    const k = pageKey(url);
    if (!this.skipped.has(k)) this.skipped.set(k, { url, text, reason });
  }

  async #onResponse(res) {
    const q = res.request();
    const u = new URL(res.url());
    if (!this.recording || u.host !== this.host) return;
    const type = q.resourceType();
    if (type === 'script' && !this.scripts.has(u.pathname) && res.ok()) {
      this.scripts.add(u.pathname);
      fs.writeFileSync(path.join(this.outDir, 'scripts', u.pathname.replace(/[^\w.-]+/g, '_').slice(-120)), await res.body());
      return;
    }
    if (!['xhr', 'fetch'].includes(type) || !/json/i.test(res.headers()['content-type'] || '')) return;
    const id = `${q.method()} ${pageKey(res.url())}`;
    if (this.api.has(id)) return;
    this.api.set(id, null);
    const json = await res.json();
    this.api.set(id, { method: q.method(), url: res.url(), shape: shape(json) });
    fs.writeFileSync(path.join(this.outDir, 'answers', `${String(this.api.size).padStart(3, '0')}.json`), JSON.stringify({ request: id, answer: json }, null, 1));
  }

  /** The person drives; every new page they open is recorded. Resolves when stop() settles. */
  async follow(stop) {
    let finished = false;
    stop.then(() => { finished = true; });
    while (!finished) {
      await Promise.race([sleep(1000), stop]);
      for (const p of this.context.pages()) {
        let key; try { if (new URL(p.url()).host !== this.host) continue; key = pageKey(p.url()); } catch { continue; }
        if (this.done.has(key)) continue;
        try {
          await p.waitForLoadState('networkidle', { timeout: 4000 }).catch(() => {});
          if (pageKey(p.url()) !== key) continue;
          const d = await this.#read(p);
          if (this.#signedOut(d)) continue;
          await this.#save(d, { text: '', key, nav: false }, p);
          this.skipped.delete(key);
        } catch { /* page moved on; next round picks it up */ }
      }
    }
  }

  async finish() { await Promise.allSettled([...this.pending]); }
}
