// Builds the version that is safe to pass on: words that only appear as data are hidden.
import { words } from './safety.js';

const tokens = (s) => String(s).toLowerCase().match(/\p{L}{3,}/gu) || [];

export function makeRedactor(pages, extraWords = []) {
  const structural = new Set();
  const data = new Set();
  for (const p of pages) {
    for (const s of [...p.menu, ...p.labels, ...p.tabs]) tokens(s).forEach((t) => structural.add(t));
    for (const v of p.values) tokens(v).forEach((t) => data.add(t));
  }
  const always = new Set(extraWords.flatMap(tokens));
  const isHidden = (t) => always.has(t) || (data.has(t) && !structural.has(t));

  const text = (s) => String(s || '')
    .replace(/[^\s@<>]+@[^\s@<>]+/g, '[email]')
    .replace(/(?:[0-9a-f]{2}[:-]){5}[0-9a-f]{2}/gi, '[device]')
    .replace(/\p{L}{3,}/gu, (w) => (isHidden(w.toLowerCase()) ? '[hidden]' : w))
    .replace(/(\[hidden\]\s*)+/g, '[hidden] ')
    .replace(/\d[\d,.:/-]*/g, '#').trim();

  /** Address without the host, ids or data words. */
  const address = (url) => {
    const u = new URL(url, 'http://x');
    const part = (seg) => {
      let s = seg; try { s = decodeURIComponent(seg); } catch { /* keep */ }
      if (/[\d@]/.test(s) || s.length > 40 || words(s).some(isHidden)) return '{item}';
      return s;
    };
    const path = u.pathname.split('/').map((s) => (s ? part(s) : s)).join('/');
    const query = [...u.searchParams].map(([k, v]) => `${part(k)}=${v ? v.split('/').map(part).join('/') : ''}`).join('&');
    const hash = /^#!?\//.test(u.hash) ? '#' + u.hash.slice(1).split('?')[0].split('/').map((s) => (s ? part(s) : s)).join('/') : '';
    return path + (query ? '?' + query : '') + hash;
  };
  return { text, address };
}

/** Field names and types of a JSON answer, with no values. */
export function shape(v, depth = 0) {
  if (v === null) return 'empty';
  if (Array.isArray(v)) return depth > 5 ? 'list' : v.length ? [shape(v[0], depth + 1)] : [];
  if (typeof v !== 'object') return typeof v;
  if (depth > 5) return 'object';
  const entries = Object.entries(v);
  const byId = entries.length > 60 || entries.some(([k]) => /\d{2,}|@|\s/.test(k));
  if (byId) return { '{item}': entries.length ? shape(entries[0][1], depth + 1) : 'empty' };
  return Object.fromEntries(entries.map(([k, x]) => [k, shape(x, depth + 1)]));
}

export function redactShape(s, r) {
  if (Array.isArray(s)) return s.map((x) => redactShape(x, r));
  if (s && typeof s === 'object') return Object.fromEntries(Object.entries(s).map(([k, v]) => [k === '{item}' ? k : r.text(k), redactShape(v, r)]));
  return s;
}
