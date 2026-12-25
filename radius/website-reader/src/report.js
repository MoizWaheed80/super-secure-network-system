import fs from 'node:fs';
import path from 'node:path';
import { makeRedactor, redactShape } from './redact.js';
import { html } from './view.js';

export function writeReport(crawler, shareDir, hideWords) {
  fs.mkdirSync(shareDir, { recursive: true });
  const r = makeRedactor(crawler.pages, hideWords);
  const list = (a) => [...new Set(a.map(r.text).filter((s) => s && s !== '#' && s !== '[hidden]'))];
  const field = (f) => ({ ...f, label: r.text(f.label), name: r.text(f.name) });
  const menu = list(crawler.pages.flatMap((p) => p.menu));
  const seen = new Map();
  const pages = crawler.pages.map((p) => ({
    n: p.n, name: r.text(p.inMenu && p.linkText ? p.linkText : p.headings[0] || p.linkText || p.title) || `Page ${p.n}`,
    address: r.address(p.url), inMenu: p.inMenu, headings: list(p.headings), tabs: list(p.tabs), cards: list(p.cards),
    tables: p.tables.map((t) => ({ columns: t.columns.map(r.text) })),
    forms: p.forms.map((f) => ({ method: f.method, popup: f.popup, action: f.action ? r.address(f.action) : '', fields: f.fields.map(field) })),
    otherFields: p.looseFields.map(field), buttons: list(p.buttons),
  })).filter((p) => { // several records of one kind count as one page
    const id = JSON.stringify([p.address, p.tables, p.forms, p.otherFields]);
    if (seen.has(id)) { seen.get(id).examples++; return false; }
    p.examples = 1; seen.set(id, p);
    return true;
  });
  const site = {
    menu, pages,
    dataSources: [...crawler.api.values()].filter(Boolean).map((a) => ({ method: a.method, address: r.address(a.url), returns: redactShape(a.shape, r) })),
    notOpened: [...crawler.skipped.values()].map((s) => ({ name: r.text(s.text), address: r.address(s.url), reason: s.reason })),
    stoppedRequests: [...crawler.blocked].map(([k, times]) => { const [m, u] = k.split(' '); return { method: m, address: r.address(u), times }; }),
    linksOverLimit: crawler.notOpened || 0,
  };
  fs.writeFileSync(path.join(shareDir, 'site-map.json'), JSON.stringify(site, null, 1));
  fs.writeFileSync(path.join(shareDir, 'report.html'), html(site));
  return site;
}
