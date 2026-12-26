# Super Radius server
Answers a MikroTik router's PPPoE logins (RADIUS), saves usage, and disconnects customers. FreeRADIUS 3.2 and PostgreSQL on Ubuntu 24.04.

- Install or update: `sudo bash install.sh ROUTER_IP`. Then `sudo superradius --help`.
- `schema.sql`: tables and every rule (who may connect, speed, expiry, usage). The web panel should use these tables.
- `freeradius/`: the RADIUS service settings. `lib/superradius.py`: the command-line tool.
- `tests/pretend_router.py`: full check against a fresh test install made with router 127.0.0.2. It erases customers, so never run it on the live server.
- If the database is down the server stays silent, so the router moves on to its next RADIUS entry.
- Passwords are stored readable because CHAP and MS-CHAP need them. Keep the machine and /var/backups/superradius private.
- RADIUS must stay on the private network. Never open ports 1812 and 1813 to the internet.
- `lib/panel.py`, `web/`: the web panel on https, with its own sign-in (`sudo superradius panel-user add NAME`). Server calls are in `web/js/store.js` and `web/js/start.js`; the look is in `web/css/app.css` and `web/js/ui.js`, copied from the demo panel, so a new design can replace those.
- `tests/panel_check.mjs`: browser check of the panel. Needs Playwright and the test users named at its top.
- `lib/billing.py`: every money rule. A renewal charges the manager's balance (price less their discount), adds the time and makes an invoice, all together or not at all. The journal of balance changes can only be added to.
- `tests/billing_check.py`: checks the money rules and who may see what. It erases customers, so test install only. `tests/start_here.sh` starts the services on a machine without systemd.
- `practice.py`: one command for a clean Ubuntu 24.04 (also inside Windows with WSL). It installs our server, starts a practice MikroTik and a practice customer on this machine, and checks login, speed, usage, disconnect and turning off. It refuses to run on a server in real use.
- `windows/`: the always-on server on a Windows Pro PC. `make-server.ps1` makes a Hyper-V virtual machine (10.213.77.2, only this PC can reach it; `network.txt` in `C:\ProgramData\SuperRadius` holds the range, and `move-server.ps1 -To RANGE` changes it and keeps everything) that starts with Windows; run it again to update. `import-customers.ps1` brings in the newest Excel or CSV export and asks before saving. `connect-router.ps1` opens the way from the router (192.0.2.1) through this PC with `relay.ps1`, `-CopyLine` copies the one line for the router, `-Close` closes the way. `check-server.ps1` shows how things are, without customer names. A home router that logs in as NAME@sr is the customer NAME.
- Not included yet: data limits, messages to customers, and IP pools (pools stay on the router).
- Never install this on the Daddy SAS server. The installer stops if the machine already runs a web, database or RADIUS service.
