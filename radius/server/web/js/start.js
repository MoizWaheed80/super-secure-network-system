// Signing in, and keeping the figures fresh.
(function (g) {
  const { h, node, form } = g.UI, S = g.Store;
  async function open() {
    await S.load(); document.body.classList.toggle('viewer', !S.canWork()); g.startApp();
    // Reads new figures every 30 seconds, but never while someone is typing, choosing rows or has a dialog open.
    setInterval(async () => { if (document.hidden) return; try { await S.load(); } catch { return; }
      const r = location.hash.slice(1) || 'home', busy = document.querySelector('dialog[open],details.drop[open],main :checked[data-row]') || document.activeElement?.closest('main input,main select,main textarea');
      if (!busy && /^(home|nas|subscribers--\d+--general)$/.test(r)) g.App.refresh(); else if (!busy && /^subscribers(-\w+)?$/.test(r)) document.querySelector('main .table')?.redrawRows(); }, 30000);
  }
  function gate() {
    const f = form([{ k: 'username', label: 'Username', req: true }, { k: 'password', label: 'Password', type: 'password', req: true }], {}, async (v, el) => {
      const b = el.querySelector('.btn.main'), p = el.querySelector('.error'); if (b.disabled) return; b.disabled = true;
      try { await S.call('login', { username: v.username, password: el.elements.password.value }); await open(); box.remove(); } catch (e) { p.textContent = e.message; p.hidden = false; el.elements.password.value = ''; el.elements.password.focus(); } finally { b.disabled = false; }
    }, { button: 'Sign in', cancel: false });
    f.elements.username.autocomplete = 'username'; f.elements.password.autocomplete = 'current-password'; f.elements.username.autocapitalize = 'none';
    const box = node(h`<div class="gate"><div><img src="logo.png" alt=""><h1>Super Secure Network</h1><p class="note">Sign in to see your users.</p></div></div>`); box.firstElementChild.append(f); document.body.prepend(box); f.elements.username.focus();
  }
  fetch('/api/data').then((r) => (r.ok ? open() : gate()), gate);
})(window);
