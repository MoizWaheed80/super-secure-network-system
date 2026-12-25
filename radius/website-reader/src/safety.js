// Decides what the agent may open or send while it reads by itself.
// It never clicks page buttons; these rules cover links and background requests.

const ACTION_WORDS = new Set(`delete del remove destroy erase drop purge truncate logout signout logoff
disable enable suspend unsuspend activate deactivate block unblock ban unban kick disconnect terminate
reset renew recharge topup approve reject accept decline pay refund withdraw transfer send resend cancel
void restore backup generate run execute sync reboot restart shutdown clear flush toggle switch impersonate
loginas import export download print lock unlock archive publish unpublish mark revoke regenerate`.split(/\s+/));

const READ_WORDS = new Set('list get search fetch data datatable datatables table load read view query stats count filter report reports find show index dashboard'.split(' '));
const WRITE_WORDS = new Set('add create new save update edit store insert set change submit upload post put register'.split(' '));

const FILES = /\.(pdf|xlsx?|csv|docx?|zip|rar|gz|7z|tar|sql|bak|exe|apk|msi|dmg|iso|png|jpe?g|gif|svg|webp|mp4|mp3)$/i;

export function words(text) {
  let s = String(text || '');
  try { s = decodeURIComponent(s); } catch { /* keep raw text */ }
  return s.replace(/([a-z])([A-Z])/g, '$1 $2').toLowerCase()
    .replace(/\b(log|sign)[\s_-]+(out|off)\b/g, 'logout').split(/[^a-z]+/).filter(Boolean);
}

/** True when a menu entry's text does not sound like an action. */
export const isPlainMenuText = (text) => {
  const w = words(text);
  return w.length > 0 && w.length <= 5 && !w.some((x) => ACTION_WORDS.has(x) || WRITE_WORDS.has(x));
};

/** Reason to leave a link alone, or null when it is fine to open. */
export function linkRisk(url, text = '') {
  const u = new URL(url);
  if (FILES.test(u.pathname)) return 'file download';
  const hit = words(u.pathname + ' ' + u.search + ' ' + u.hash).find((w) => ACTION_WORDS.has(w));
  if (hit) return `address contains "${hit}"`;
  const label = words(text);
  const labelHit = label.length <= 4 && label.find((w) => ACTION_WORDS.has(w));
  return labelHit ? `link says "${labelHit}"` : null;
}

/** True when a background request only reads data. Anything unclear is refused. */
export function isReadRequest({ method, url, body, type }) {
  if (['GET', 'HEAD', 'OPTIONS'].includes(method)) {
    if (!['xhr', 'fetch'].includes(type)) return true;
    const p = words(new URL(url).pathname);
    return !p.some((x) => ACTION_WORDS.has(x)) || p.some((x) => READ_WORDS.has(x));
  }
  if (method !== 'POST' || !['xhr', 'fetch'].includes(type)) return false;
  const u = new URL(url);
  const w = words(u.pathname + ' ' + u.search);
  if (w.some((x) => ACTION_WORDS.has(x) || WRITE_WORDS.has(x))) return false;
  if (/graphql/i.test(u.pathname)) return isGraphqlRead(body);
  const text = body || '';
  const sent = words(text.slice(0, 5000));
  // "action=delete" and similar in the body
  if (/(^|[&{,"])(action|_method|op|cmd|do|task)"?\s*[=:]/i.test(text) &&
      sent.some((x) => ACTION_WORDS.has(x) || WRITE_WORDS.has(x))) return false;
  if (/(^|&)draw=\d+/.test(text) && /columns(\[|%5B)/i.test(text)) return true; // DataTables paging
  return w.some((x) => READ_WORDS.has(x));
}

function isGraphqlRead(body) {
  try {
    const parsed = JSON.parse(body);
    return [].concat(parsed).every((o) => typeof o.query === 'string' && !/\b(mutation|subscription)\b/.test(o.query));
  } catch { return false; }
}
