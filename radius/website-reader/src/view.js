// The report page. With data it shows that data; without, it asks for a site-map.json or my-choices.json file.
export const html = (site) => `<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none';style-src 'unsafe-inline';script-src 'unsafe-inline'">
<title>What is on the website</title><style>
:root{color-scheme:light dark}body{font:16px/1.5 system-ui,sans-serif;max-width:920px;margin:0 auto;padding:24px 16px 110px}
h1{font-size:26px;margin:0 0 4px}.sub{opacity:.8;margin:0 0 20px}article{border-top:1px solid #8885;padding:14px 0}
.top{display:flex;gap:12px;justify-content:space-between;align-items:start;flex-wrap:wrap}h2{font-size:21px;margin:0}h3{font-size:17px;margin:0}
.group{margin:34px 0 10px;align-items:center}code{font-size:13px;opacity:.75;word-break:break-all}.pick{display:flex;gap:6px}
button{font:inherit;font-size:14px;padding:6px 12px;border:1px solid #8888;border-radius:6px;background:none;color:inherit;cursor:pointer}
button[aria-pressed=true]{background:#1f5fbf;border-color:#1f5fbf;color:#fff}details{margin-top:6px}summary{cursor:pointer}
dt{font-weight:600;margin-top:8px}dd{margin:0}textarea{width:100%;box-sizing:border-box;font:inherit;margin-top:8px}
footer{position:fixed;inset:auto 0 0 0;background:Canvas;border-top:1px solid #8888;padding:12px 16px;display:flex;justify-content:center;gap:16px;align-items:center}
footer button{background:#1f5fbf;color:#fff;border:0;padding:9px 16px}li{margin:4px 0}[hidden]{display:none!important}</style>
<h1>What is on the website</h1><p class="sub" id="sum"></p>
<div id="open" hidden><p>Choose the file <b>site-map.json</b> from the <b>SHARE-structure-only</b> folder. If you already saved choices, choose <b>my-choices.json</b> instead. The file stays on this computer.</p><input type="file" id="f" accept=".json" aria-label="site-map.json or my-choices.json"><p id="err" role="alert"></p></div>
<main id="m"></main><section id="x"></section>
<footer hidden><span id="c"></span><button id="s">Save my choices</button></footer>
<script type="application/json" id="d">${JSON.stringify(site || null).replace(/</g, '\\u003c')}</script><script>
const $=id=>document.getElementById(id);
const el=(t,p={},...k)=>{const e=Object.assign(document.createElement(t),p);e.append(...k.filter(Boolean));return e};
const uniq=a=>[...new Set(a)];
const nice=s=>{s=s.replace(/([a-z])([A-Z])/g,'$1 $2').replace(/[-_]+/g,' ').trim();return s.charAt(0).toUpperCase()+s.slice(1)};
const fieldText=x=>(x.label||x.name||'unnamed')+' ('+x.type+')';

// Finds what repeats on most pages (such as the account menu), so pages are named by what is special to them.
function tidy(site){
  const all=site.pages,LISTS=['headings','tabs','cards','buttons','fields'];
  const rows=all.map(p=>({...p,fields:uniq(p.otherFields.map(fieldText)),ns:[p.n]}));
  const common={};
  for(const k of LISTS){const n=new Map();rows.forEach(p=>uniq(p[k]).forEach(v=>n.set(v,(n.get(v)||0)+1)));common[k]=new Set(rows.length<8?[]:[...n].filter(([,c])=>c>rows.length/2).map(([v])=>v))}
  const byAddress=new Map();
  for(const p of rows){for(const k of LISTS)p[k]=uniq(p[k]).filter(v=>!common[k].has(v));
    const id=JSON.stringify([p.address,p.choice||'',p.note||'']); // never merge pages that were decided differently
    const same=byAddress.get(id);
    if(!same){p.examples=p.examples||1;byAddress.set(id,p);continue}
    same.ns.push(p.n);same.examples+=p.examples||1;for(const k of LISTS)same[k]=uniq([...same[k],...p[k]]);
    for(const k of['tables','forms'])for(const v of p[k])if(!same[k].some(o=>JSON.stringify(o)===JSON.stringify(v)))same[k].push(v)}
  const pages=[...byAddress.values()];
  const parts=p=>{const [path,query='']=p.address.split('#').pop().split('?');const route=/\\.php$/.test(path)?(query.split('&').map(q=>q.split('=')[1]||'').find(v=>/[a-z]/i.test(v))||path):path;return route.split('/').filter(Boolean)};
  const segs=pages.map(parts);
  while(pages.length>1&&segs.every(s=>s.length&&s[0]===segs[0][0])&&segs.some(s=>s.length>1))segs.forEach(s=>s.shift());
  pages.forEach((p,i)=>{const w=segs[i].filter(s=>s!=='{item}');p.stem=(w[0]||'home').replace(/([a-z])([A-Z])/g,'$1 $2').toLowerCase().split(/[-_ ]+/)[0].replace(/(?<=[a-z]{3})s$/,'');p.path=w.map(nice).join(' / ')||'Home';
    const ok=s=>s&&!common.headings.has(s)&&/[^\\s#\\[\\]]/.test(s.replace(/\\[(hidden|email|device)\\]/g,''))&&!/^Page \\d+$/.test(s);
    p.title=(p.inMenu&&ok(p.name)&&p.name)||p.headings.find(ok)||(ok(p.name)&&p.name)||p.path});
  const times=new Map();pages.forEach(p=>times.set(p.title,(times.get(p.title)||0)+1));
  pages.forEach(p=>{if(times.get(p.title)>1&&p.title!==p.path)p.title+=' ('+p.path+')'});
  // Addresses such as subscribers, subscribers-online and subscriber-tickets form one section.
  const size=new Map();pages.forEach(p=>size.set(p.stem,(size.get(p.stem)||0)+1));
  const label=new Map();pages.forEach(p=>{if(!label.has(p.stem))label.set(p.stem,nice(p.path.split(' / ')[0].split(' ')[0]))});
  pages.forEach(p=>{p.section=size.get(p.stem)>1?label.get(p.stem):'Other pages'});
  pages.sort((a,b)=>(a.section==='Other pages')-(b.section==='Other pages'));
  const sections=new Map();pages.forEach(p=>sections.set(p.section,[...(sections.get(p.section)||[]),p]));
  return{pages,sections,common};
}

function show(d){
  const {pages,sections,common}=tidy(d),KEY='choices:'+pages.length+':'+location.pathname;
  let c={};try{c=JSON.parse(localStorage.getItem(KEY))||{}}catch{}
  for(const p of d.pages)if(p.choice)c[p.n]={choice:p.choice,note:p.note||''};
  const refresh=[];
  const keep=()=>{try{localStorage.setItem(KEY,JSON.stringify(c))}catch{}$('c').textContent=pages.filter(p=>c[p.ns[0]]?.choice).length+' of '+pages.length+' decided'};
  $('sum').textContent=pages.length+' different pages in '+sections.size+' sections, '+d.dataSources.length+' data sources found, '+d.notOpened.length+' links not opened. Mark each page or a whole section, then save your choices.';
  const dl=p=>{const l=el('dl'),row=(t,a)=>{if(a.length)l.append(el('dt',{textContent:t}),el('dd',{textContent:a.join(', ')}))};
    row('Sections',p.headings);row('Tabs',p.tabs);row('Numbers shown',p.cards);p.tables.forEach(t=>row('Table columns',t.columns.filter(Boolean)));
    p.forms.forEach(f=>row(f.popup?'Pop-up form':'Form',f.fields.map(fieldText)));row('Filters and fields',p.fields);row('Buttons',p.buttons);return l};
  for(const [name,list] of sections){
    const bulk=el('div',{className:'pick'});
    for(const [k,t] of [['keep','Keep all'],['remove','Remove all']])bulk.append(el('button',{textContent:t,onclick(){list.forEach(p=>{c[p.ns[0]].choice=k});refresh.forEach(f=>f());keep()}}));
    $('m').append(el('div',{className:'top group'},el('h2',{textContent:name+' ('+list.length+')'}),bulk));
    for(const p of list){
      const v=c[p.ns[0]]=c[p.ns[0]]||{choice:'',note:''},pick=el('div',{className:'pick'}),kinds=[['keep','Keep'],['remove','Remove'],['fix','Keep, fix the numbers']];
      const note=el('textarea',{rows:2,value:v.note,placeholder:'What is wrong here, and how it should be calculated',oninput(){v.note=note.value;keep()}});note.setAttribute('aria-label','Correction for '+p.title);
      const draw=()=>{[...pick.children].forEach((b,i)=>b.setAttribute('aria-pressed',v.choice===kinds[i][0]));note.hidden=v.choice!=='fix'};
      for(const [k,t] of kinds)pick.append(el('button',{textContent:t,onclick(){v.choice=v.choice===k?'':k;draw();keep()}}));
      draw();refresh.push(draw);const info=dl(p);
      $('m').append(el('article',{},el('div',{className:'top'},el('div',{},el('h3',{textContent:p.title}),el('code',{textContent:p.address+(p.examples>1?' ('+p.examples+' examples read)':'')})),pick),note,info.children.length?el('details',{},el('summary',{textContent:'What is on this page'}),info):null))}}
  const every=[...common.headings,...common.tabs,...common.cards,...common.buttons,...common.fields];
  if(every.length)$('x').append(el('h2',{textContent:'On most pages'}),el('p',{textContent:every.join(', ')}));
  if(d.notOpened.length)$('x').append(el('h2',{textContent:'Links not opened'}),el('ul',{},...d.notOpened.map(s=>el('li',{textContent:(s.name||'Link')+' '+s.address+': '+s.reason}))));
  if(d.stoppedRequests.length)$('x').append(el('h2',{textContent:'Requests stopped because they might change something'}),el('ul',{},...d.stoppedRequests.map(s=>el('li',{textContent:s.method+' '+s.address}))));
  $('s').onclick=()=>{const of=new Map(pages.flatMap(p=>p.ns.map(n=>[n,{title:p.title,section:p.section,...c[p.ns[0]]}])));
    const out={...d,pages:d.pages.map(p=>({...p,...of.get(p.n)}))};
    el('a',{href:URL.createObjectURL(new Blob([JSON.stringify(out,null,1)],{type:'application/json'})),download:'my-choices.json'}).click()};
  document.querySelector('footer').hidden=false;$('open').hidden=true;keep();
}
const data=JSON.parse($('d').textContent);
if(data)show(data);else{$('open').hidden=false;$('f').onchange=async e=>{const file=e.target.files[0];if(!file)return;
  try{const d=JSON.parse(await file.text());if(!Array.isArray(d.pages)||!Array.isArray(d.dataSources))throw 0;show(d)}
  catch{$('err').textContent='That is not the right file. Choose site-map.json from the SHARE-structure-only folder.'}}}
</script></html>`;
