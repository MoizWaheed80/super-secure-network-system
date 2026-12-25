import fs from 'node:fs';
import path from 'node:path';
import { makeRedactor, redactShape } from './redact.js';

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

const html = (site) => `<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>What is on the website</title><style>
:root{color-scheme:light dark}body{font:16px/1.5 system-ui,sans-serif;max-width:920px;margin:0 auto;padding:24px 16px 110px}
h1{font-size:26px;margin:0 0 4px}.sub{opacity:.75;margin:0 0 20px}article{border-top:1px solid #8885;padding:14px 0}
.top{display:flex;gap:12px;justify-content:space-between;align-items:start;flex-wrap:wrap}h2{font-size:18px;margin:0}
code{font-size:13px;opacity:.75;word-break:break-all}.pick{display:flex;gap:6px}.pick button,footer button{font:inherit;font-size:14px;padding:6px 12px;border:1px solid #8888;border-radius:6px;background:none;color:inherit;cursor:pointer}
.pick button[aria-pressed=true]{background:#1f5fbf;border-color:#1f5fbf;color:#fff}details{margin-top:6px}summary{cursor:pointer}
dt{font-weight:600;margin-top:8px}dd{margin:0}textarea{width:100%;box-sizing:border-box;font:inherit;margin-top:8px}
footer{position:fixed;inset:auto 0 0 0;background:Canvas;border-top:1px solid #8888;padding:12px 16px;display:flex;justify-content:center;gap:16px;align-items:center}
footer button{background:#1f5fbf;color:#fff;border:0;padding:9px 16px}li{margin:4px 0}</style>
<h1>What is on the website</h1><p class="sub" id="sum"></p><main id="m"></main><section id="x"></section>
<footer><span id="c"></span><button id="s">Save my choices</button></footer>
<script type="application/json" id="d">${JSON.stringify(site).replace(/</g, '\\u003c')}</script><script>
const d=JSON.parse(document.getElementById('d').textContent),$=id=>document.getElementById(id);
const el=(t,p={},...k)=>{const e=Object.assign(document.createElement(t),p);e.append(...k.filter(Boolean));return e};
const KEY='choices:'+location.pathname;let c={};try{c=JSON.parse(localStorage.getItem(KEY))||{}}catch{}
const keep=()=>{try{localStorage.setItem(KEY,JSON.stringify(c))}catch{};const n=d.pages.filter(p=>c[p.n]&&c[p.n].choice).length;$('c').textContent=n+' of '+d.pages.length+' decided'};
$('sum').textContent=d.pages.length+' kinds of page read, '+d.dataSources.length+' data sources found, '+d.notOpened.length+' links not opened. Mark each page, then save your choices.';
for(const p of d.pages){const dl=el('dl');const row=(t,a)=>{if(a.length)dl.append(el('dt',{textContent:t}),el('dd',{textContent:a.join(', ')}))};
row('Sections',p.headings);row('Tabs',p.tabs);row('Numbers shown',p.cards);p.tables.forEach(t=>row('Table columns',t.columns.filter(Boolean)));
const fs=f=>f.map(x=>(x.label||x.name||'unnamed')+' ('+x.type+')');p.forms.forEach(f=>row(f.popup?'Pop-up form':'Form',fs(f.fields)));row('Filters and fields',fs(p.otherFields));row('Buttons',p.buttons);
const pick=el('div',{className:'pick'}),v=c[p.n]=c[p.n]||{choice:'',note:''};
const note=el('textarea',{rows:2,value:v.note,placeholder:'What is wrong here, and how it should be calculated',hidden:v.choice!=='fix',oninput(){v.note=note.value;keep()}});note.setAttribute('aria-label','Correction');
for(const[k,t]of[['keep','Keep'],['remove','Remove'],['fix','Keep, fix the numbers']]){const b=el('button',{textContent:t,onclick(){v.choice=v.choice===k?'':k;[...pick.children].forEach(x=>x.setAttribute('aria-pressed',x===b&&!!v.choice));note.hidden=v.choice!=='fix';keep()}});b.setAttribute('aria-pressed',v.choice===k);pick.append(b)}
$('m').append(el('article',{},el('div',{className:'top'},el('div',{},el('h2',{textContent:p.name}),el('code',{textContent:p.address+(p.examples>1?' ('+p.examples+' examples read)':'')})),pick),note,dl.children.length?el('details',{},el('summary',{textContent:'What is on this page'}),dl):null))}
if(d.notOpened.length)$('x').append(el('h2',{textContent:'Links not opened'}),el('ul',{},...d.notOpened.map(s=>el('li',{textContent:(s.name||s.address)+': '+s.reason}))));
if(d.stoppedRequests.length)$('x').append(el('h2',{textContent:'Requests stopped because they might change something'}),el('ul',{},...d.stoppedRequests.map(s=>el('li',{textContent:s.method+' '+s.address}))));
$('s').onclick=()=>{const out={...d,pages:d.pages.map(p=>({...p,...c[p.n]}))};const a=el('a',{href:URL.createObjectURL(new Blob([JSON.stringify(out,null,1)],{type:'application/json'})),download:'my-choices.json'});a.click()};keep();
</script></html>`;
