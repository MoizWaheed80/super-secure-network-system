// Signing in, and keeping the figures fresh.
(function (g) {
  const { h, node, form } = g.UI, S = g.Store;
  async function open() {
    await S.load(); if (S.db.managers[0].must_change) { fresh(); return; } document.body.classList.toggle('viewer', !g.App.adds().length); g.startApp();
    // Reads new figures every 30 seconds, but never while someone is typing, choosing rows or has a dialog open.
    setInterval(async () => { if (document.hidden) return; try { await S.load(); } catch { return; }
      const r = location.hash.slice(1) || 'home', busy = document.querySelector('dialog[open],details.drop[open],main :checked[data-row]') || document.activeElement?.closest('main input,main select,main textarea');
      if (!busy && /^(home|nas|subscribers--\d+--general)$/.test(r)) g.App.refresh(); else if (!busy && /^subscribers(-\w+)?$/.test(r)) document.querySelector('main .table')?.redrawRows(); }, 30000);
  }
  /** A new person first chooses their own password. */
  function fresh() {
    const f = form([{ k: 'old', label: 'The password you were given', type: 'password', req: true }, { k: 'new', label: 'Your new password', type: 'password', req: true, hint: 'At least 10 characters' }, { k: 'again', label: 'New password again', type: 'password', req: true }], {}, async (v, el) => {
      const p = el.querySelector('.error'), b = el.querySelector('.btn.main'), w = (k) => el.elements[k].value; if (b.disabled) return;
      if (w('new') !== w('again')) { p.textContent = 'The two new passwords are different.'; p.hidden = false; return; } b.disabled = true;
      try { await S.call('password', { old: w('old'), new: w('new') }); location.reload(); } catch (e) { p.textContent = e.message; p.hidden = false; b.disabled = false; }
    }, { button: 'Save and open', cancel: false });
    const box = node(h`<div class="gate"><div><img src="logo.png" alt=""><h1>Welcome, ${S.db.managers[0].full_name || S.db.managers[0].username}</h1><p class="note">Choose your own password. Only you will know it.</p></div></div>`); box.firstElementChild.append(f); document.body.prepend(box);
  }
  function gate() {
    const f = form([{ k: 'username', label: 'Username or email', req: true }, { k: 'password', label: 'Password', type: 'password', req: true }], {}, async (v, el) => {
      const b = el.querySelector('.btn.main'), p = el.querySelector('.error'); if (b.disabled) return; b.disabled = true;
      try { await S.call('login', { username: v.username, password: el.elements.password.value }); await open(); box.remove(); } catch (e) { p.textContent = e.message; p.hidden = false; el.elements.password.value = ''; el.elements.password.focus(); } finally { b.disabled = false; }
    }, { button: 'Sign in', cancel: false });
    f.elements.username.autocomplete = 'username'; f.elements.password.autocomplete = 'current-password'; f.elements.username.autocapitalize = 'none';
    const box = node(h`<div class="gate"><div><img src="logo.png" alt=""><h1>Super Secure Network</h1><p class="note">Sign in to see your users.</p></div></div>`); box.firstElementChild.append(f); document.body.prepend(box); f.elements.username.focus();
  }
  fetch('/api/data').then((r) => (r.ok ? open() : gate()), gate);
})(window);
