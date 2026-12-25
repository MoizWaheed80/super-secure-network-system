# Super Secure Network look: how to use it in the real app

Approved by Moiz on 2026-12-25. Plain HTML, CSS and JS. No build step, no framework.

**Easiest way:** use this whole folder as the front end. Keep every look file as it is and replace only the data functions in `js/store.js` with calls to your server. All made-up data is in `js/seed.js`; leave that file out of the real app.

| File | What it holds |
|---|---|
| `css/app.css` | Every color (at the top, light and dark), size and component |
| `js/words.js` | The easy words people read. `W` = labels, `V` = values in lists. Saved data and code names never change |
| `js/icons.js` | Phosphor icons, regular weight (MIT) |
| `js/ui.js` | `UI.page`, `form`, `ask` (form in a pop-up), `confirm`, `table`, `chart`, `ranks`, `facts`, `tabs`, `tag`, `toast` |
| `js/app.js` | Navy header, side menu, phone bar, search, light and dark |
| `js/pages-main.js`, `js/pages-more.js` | All screens. `R.home` is the approved Home |
| `js/calc.js` | Every calculation |
| `logo.png`, `tab.png` | Logo and browser tab icon. All other sizes: `/mnt/project-files/super-secure-style/logo/` |
| `index.html` | Page frame |

## Building a new screen
- `UI.h` escapes everything put into it, and swaps fixed text for the easy word. Never build HTML from customer data without it.
- Buttons: `.btn`, and one `.btn.main` in a group. Round buttons: `.round`. Card: `.panel`. Row: `.li`. Empty list: `<p class="empty">`.
- Table columns: `lead` = name on the left, `spot: 'mid'` = small line under it, `spot: 'end'` = number on the right. That is what a phone row shows.
- Numbers stay plain. Orange (`.tag.warn`) and red (`.tag.bad`) are only for real trouble. No other colors.
- Every error says what to do next: `S.bad('Ali has only PKR 200. Write a smaller amount.')`.

## Before real customer data
The demo has no login. Add a login, permission checks on the server and https first. Passwords and router secrets must stay on the server and never be sent to the page.
