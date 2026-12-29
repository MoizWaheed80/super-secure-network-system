# The story of this project

What we made, version by version, and the problems we met on the way. Times are Pakistan time.

Good to know:

- The files of three early steps were replaced by newer ones and were not kept: the first demo, the first server, and server version 1. They are described here, but we did not make them again.
- The commits were uploaded together, after version 5. The date on each older commit is the real date of its files.
- Real network addresses are replaced with example addresses. No passwords and no customer details are in this repository.

## Step 1: a tool that lists the pages of our current panel (25 December 2026, 20:22)

**Why:** we run an internet service with a ready-made panel (Daddy SAS). It has many things we don't need, and some of its numbers don't fit how we work. Before making our own, we needed a list of what we use.

**What we made:** a small program for Windows and Mac. It opens its own browser, we sign in ourselves, and it reads the pages and makes a report. It avoids links that could change something.

**Problems**
- The report gave many pages the same name, "Profile". We made a page that shows the report again with better names.
- The first version could miss pages that open from buttons instead of normal links.

Folder: `website-reader/`

## Step 2: a better reader (25 December 2026, 21:07)

**What changed:** it also opens menu buttons that are not normal links, blocks more requests that could change something, and hides usernames better.

**Problem it fixed:** a few usernames were left in the first report. They were not used anywhere, and we closed the gap.

**Result:** the first reader had already read 94 pages, so this one was not needed for a second run.

## Step 3: a demo panel with made-up customers (25 December 2026, 21:08 to 23:51)

**What we made:** a panel that runs in the browser, for computer and phone, with 186 made-up customers. It is not connected to anything.

**How it changed that evening**
1. The first demo covered the same work as our current panel.
2. We took out Cards System and Groups, because we don't need them.
3. We gave it its own look, like an app on the phone.
4. We changed the look again to match our Super Secure app: one blue, easier words, our logo.

**Problems**
- Some pages could not be read, so they were made from their names only.
- The first Home screen had too many red, yellow and green numbers and an empty header. Both were fixed before the other screens were done.

Only the last demo is saved here. Folder: `demo/`

## Step 4: the first server (25 December 2026, 23:28, to 26 December, 02:03)

**Why:** a demo cannot let customers online. The MikroTik router asks a RADIUS server "may this person connect?", so we needed our own.

**What we made:** a server with FreeRADIUS and PostgreSQL. It checks the login, sets the speed, stops the internet when the plan ends, saves the usage, and can disconnect someone. Then came a real panel with a sign-in, bills, payments and managers.

**Our main rule:** the running system must not be touched while we build. All tests ran on a practice MikroTik in a closed network.

**Problem:** on a slower PC the practice stopped at step 4 of 5. Our script typed commands faster than the practice router could take them. We fixed it and tested it on a slowed-down machine.

**Result:** all 8 practice checks passed at 02:03. The files were replaced later, so they are not in this repository.

## Version 1: a server that is always on (26 December 2026, 02:47)

**What we made:** our server in its own small virtual machine on a Windows PC, which starts by itself with Windows. It can also bring in customers from an Excel file.

**Problems**
- The PC went to sleep after 15 minutes, which would stop the server. We turned sleep off.
- While checking the scripts again we found a fault that would probably have stopped the setup on Windows. So version 1 was never used, and version 2 replaced it.

The files of version 1 were not kept.

## Version 2: the way from the router to our server (26 December 2026, 16:41)

**What changed:** the setup fault is fixed. A small helper on the PC now passes messages between the router and our server, and there is a check that only looks and changes nothing.

**Result:** the first run on the real PC ended with READY at 22:05.

**Problems found that night**
- Our server used an address range that another part of the network already used. Version 3 fixes this.
- After a restart the router could not reach the PC. The network cable was not in the right port.
- Some commands failed because the window was not opened as Administrator.

<details><summary>Every file that changed in this version (37)</summary>

| File | What | Lines added | Lines removed |
|---|---|---|---|
| `README.md` | new | 18 | 0 |
| `freeradius/site` | new | 78 | 0 |
| `freeradius/sql` | new | 30 | 0 |
| `install.sh` | new | 82 | 0 |
| `lib/billing.py` | new | 119 | 0 |
| `lib/panel.py` | new | 594 | 0 |
| `lib/superradius.py` | new | 540 | 0 |
| `nginx.conf` | new | 24 | 0 |
| `panel.service` | new | 16 | 0 |
| `practice.py` | new | 219 | 0 |
| `schema.sql` | new | 218 | 0 |
| `tests/billing_check.py` | new | 89 | 0 |
| `tests/panel_check.mjs` | new | 43 | 0 |
| `tests/pretend_router.py` | new | 165 | 0 |
| `tests/start_here.sh` | new | 6 | 0 |
| `web/css/app.css` | new | 101 | 0 |
| `web/css/live.css` | new | 9 | 0 |
| `web/fonts/LICENSE` | new | 93 | 0 |
| `web/fonts/red-hat-display-latin-wght-normal.woff2` | new | picture or font |  |
| `web/fonts/red-hat-text-latin-wght-normal.woff2` | new | picture or font |  |
| `web/index.html` | new | 46 | 0 |
| `web/js/app.js` | new | 73 | 0 |
| `web/js/calc.js` | new | 76 | 0 |
| `web/js/icons.js` | new | 53 | 0 |
| `web/js/pages.js` | new | 195 | 0 |
| `web/js/start.js` | new | 20 | 0 |
| `web/js/store.js` | new | 22 | 0 |
| `web/js/ui.js` | new | 196 | 0 |
| `web/js/words.js` | new | 45 | 0 |
| `web/logo.png` | new | picture or font |  |
| `web/tab.png` | new | picture or font |  |
| `windows/check-server.ps1` | new | 4 | 0 |
| `windows/connect-router.ps1` | new | 57 | 0 |
| `windows/import-customers.ps1` | new | 11 | 0 |
| `windows/make-disk.sh` | new | 76 | 0 |
| `windows/make-server.ps1` | new | 96 | 0 |
| `windows/relay.ps1` | new | 49 | 0 |

</details>

## Version 3: a free address range, and the first real user (26 December 2026, 23:58)

**What changed:** one command moves our server to a free address range and keeps the users and plans.

**Problem:** on the real PC the move stopped at its last part. Running only that part again finished it.

**Result:** after a router backup we added one line to the live router, for one test user only. That user got online through our server on 27 December. Everyone else stayed on the old system.

**What we learned:** the test needed a small change in the user's home Wi-Fi device. Doing that in every home would take far too long.

<details><summary>Every file that changed in this version (10)</summary>

| File | What | Lines added | Lines removed |
|---|---|---|---|
| `README.md` | changed | 1 | 1 |
| `windows/check-server.ps1` | changed | 2 | 2 |
| `windows/common.ps1` | new | 24 | 0 |
| `windows/connect-router.ps1` | changed | 14 | 8 |
| `windows/import-customers.ps1` | changed | 2 | 1 |
| `windows/make-disk.sh` | changed | 5 | 5 |
| `windows/make-server.ps1` | changed | 8 | 8 |
| `windows/move-server.ps1` | new | 60 | 0 |
| `windows/readdress.sh` | new | 34 | 0 |
| `windows/relay.ps1` | changed | 1 | 1 |

</details>

## Version 4: full profiles and staff logins (27 December 2026, 01:26)

**What changed**
- Profiles (internet plans) with speed, boost, data limits, daily limits, night speeds, prices and points.
- End dates that work: the internet stops, or changes to a slower profile, and comes back after renewing.
- Staff logins with roles (Manager, Cashier, Support, Can look only), and ticks for what each person may do.

**Result:** all checks passed on a practice server and a practice MikroTik. It was not installed on the real PC, because version 5 came about one hour later with everything in it.

<details><summary>Every file that changed in this version (18)</summary>

| File | What | Lines added | Lines removed |
|---|---|---|---|
| `README.md` | changed | 4 | 1 |
| `install.sh` | changed | 1 | 0 |
| `lib/billing.py` | changed | 90 | 31 |
| `lib/panel.py` | changed | 401 | 102 |
| `lib/superradius.py` | changed | 43 | 1 |
| `schema.sql` | changed | 200 | 17 |
| `tests/billing_check.py` | changed | 6 | 20 |
| `tests/client.py` | new | 22 | 0 |
| `tests/panel_check.mjs` | changed | 24 | 10 |
| `tests/profile_check.py` | new | 150 | 0 |
| `tests/real_mikrotik.py` | new | 56 | 0 |
| `web/css/live.css` | changed | 5 | 0 |
| `web/js/app.js` | changed | 13 | 8 |
| `web/js/pages.js` | changed | 133 | 60 |
| `web/js/start.js` | changed | 11 | 2 |
| `web/js/store.js` | changed | 2 | 2 |
| `web/js/ui.js` | changed | 7 | 4 |
| `web/js/words.js` | changed | 15 | 15 |

</details>

## Version 5: moving customers without visiting homes (27 December 2026, 02:34)

**What changed:** a "Move to our server" button. The customer keeps the same username and password. Our server stays silent about everyone who is not moved, so the router asks the old system for them.

**Problems**
- Moving a whole area at once cut that area off for a moment in the practice, and one device could not come back. So we move customers one by one or in small groups.
- Our app showed the test user as offline when they were online. Fixed.

**Result:** all checks passed on the practice MikroTik. With 300 customers connecting at once it took 73 seconds, against 68 without our server. It has not been tried with the real old system yet.

<details><summary>Every file that changed in this version (11)</summary>

| File | What | Lines added | Lines removed |
|---|---|---|---|
| `README.md` | changed | 1 | 0 |
| `freeradius/site` | changed | 17 | 4 |
| `lib/panel.py` | changed | 34 | 7 |
| `lib/superradius.py` | changed | 13 | 2 |
| `practice.py` | changed | 1 | 0 |
| `schema.sql` | changed | 19 | 6 |
| `tests/moving_check.py` | new | 62 | 0 |
| `tests/panel_check.mjs` | changed | 1 | 0 |
| `tests/pretend_router.py` | changed | 1 | 0 |
| `web/js/pages.js` | changed | 9 | 7 |
| `windows/connect-router.ps1` | changed | 9 | 2 |

</details>

## Version 6: all profile options and the full manager page (27 December 2026, 20:55)

**What changed**
- Profiles: when the daily limit or the data is used up, a user can change to another profile. Profiles can have their own address groups, be private, or belong to an office.
- A price list for each manager.
- A full manager page: bills, receipts, money history, points, rename, delete, and "see as".
- Users can be deleted and brought back. New too: automatic renewal, extra time, help requests, earnings, online history, a list of users to check, and a backups page.

**Problems**
- The menu showed "Users in numbers" to staff who were not allowed to see reports. Fixed.
- On phones the price table was cut off, and the Change tab was hidden at the edge of the screen. Fixed.

**Result:** all checks passed on computer, phone and a practice MikroTik. Updates from versions 3 and 5 kept all data. Not tested yet: the update on the real PC, the real old system, and the Cisco options.

**About the files here:** from this version on, the public copy is not complete, on purpose. The code with the money rules is left out, so the panel does not start if you download it.

<details><summary>Every file that changed in this version (17)</summary>

| File | What | Lines added | Lines removed |
|---|---|---|---|
| `README.md` | changed | 10 | 1 |
| `lib/billing.py` | changed | 2 | 178 |
| `lib/panel.py` | changed | 469 | 48 |
| `lib/superradius.py` | changed | 33 | 2 |
| `schema.sql` | changed | 121 | 13 |
| `tests/client.py` | changed | 2 | 1 |
| `tests/office_check.py` | new | 115 | 0 |
| `tests/panel_check.mjs` | changed | 21 | 5 |
| `tests/profile_check.py` | changed | 2 | 2 |
| `tests/real_mikrotik.py` | changed | 4 | 0 |
| `web/css/live.css` | changed | 5 | 0 |
| `web/index.html` | changed | 1 | 0 |
| `web/js/app.js` | changed | 3 | 1 |
| `web/js/icons.js` | changed | 1 | 0 |
| `web/js/office.js` | new | 102 | 0 |
| `web/js/pages.js` | changed | 68 | 40 |
| `web/js/ui.js` | changed | 3 | 2 |

</details>

## Version 7: billing types, cashier balances and more money tools (28 December 2026, 19:26)

**What changed**
- A profile can be billed in three ways: the full month until a chosen day (after it, only the days that are left), always only the days that are left, or the same date next month. A user can renew for 1 to 12 months.
- Cashiers pay from their own balance, and their manager gets a part. Staff can send balance to each other.
- Bank accounts with payments to check, unpaid bills with a promised day, bills as PDF or picture, and money back for unused days.
- Double or triple speed by the hour, one speed control for all profiles, a live graph, import and export, and a backup to download.
- Each person can be given only some profiles, and Home shows more numbers.
- MAC lock was removed.

**Problems**
- The bill settings form hid its new boxes from our own browser test. Fixed.
- Three screens were too wide on a phone. Fixed.

**Result:** all checks passed on computer, phone and a practice MikroTik, and with 1,500 test users. The update from version 6 kept all data. Not tested yet: the update on the real PC, and putting a downloaded backup on a new machine. Customers cannot pay online yet.

**About the files here:** the code with the money rules is left out of the public copy, on purpose, so the panel does not start if you download it.

<details><summary>Every file that changed in this version (18)</summary>

| File | What | Lines added | Lines removed |
|---|---|---|---|
| `README.md` | changed | 6 | 0 |
| `install.sh` | changed | 1 | 1 |
| `lib/panel.py` | changed | 366 | 83 |
| `lib/superradius.py` | changed | 59 | 28 |
| `nginx.conf` | changed | 1 | 1 |
| `schema.sql` | changed | 92 | 10 |
| `tests/demand_check.py` | new | 113 | 0 |
| `tests/office_check.py` | changed | 5 | 6 |
| `tests/panel_check.mjs` | changed | 6 | 6 |
| `tests/profile_check.py` | changed | 2 | 2 |
| `tests/real_mikrotik.py` | changed | 3 | 0 |
| `web/css/live.css` | changed | 16 | 0 |
| `web/index.html` | changed | 1 | 0 |
| `web/js/app.js` | changed | 3 | 3 |
| `web/js/more.js` | new | 128 | 0 |
| `web/js/office.js` | changed | 11 | 11 |
| `web/js/pages.js` | changed | 102 | 80 |
| `web/js/store.js` | changed | 1 | 1 |

</details>

## Version 8: WhatsApp reminders and renewing by message (29 December 2026, 23:14)

**What changed**
- Home shows the users whose profile ends in 5, 3 or 1 days, or has ended.
- WhatsApp reminders before a profile ends, and a message in Urdu when it is active again.
- Staff can renew a user by message, for example "amir active 3" for three months.
- Each manager can link their own number. There is a daily limit for each number, a page to change the texts, and a test mode that is on from the start.

**Problems**
- It was first built for WhatsApp's official way. We changed it to linked numbers, which work like WhatsApp Web. WhatsApp does not allow this kind of use and can block a number, so only spare numbers should be linked.
- Our tests found a missing part in the code and a mistake with quote marks. Both are fixed.

**Result:** all checks passed with a pretend WhatsApp, on computer and phone. The update from version 7 kept all 1,505 test users. Not tested yet: the real WhatsApp, and the update on the real PC.

**About the files here:** the public copy is not complete, on purpose. The code with the money rules is left out, so the panel does not start. Of WhatsApp it has the screens and two pieces of code, but not the part that links numbers, sends reminders and renews by message.

<details><summary>Every file that changed in this version (12)</summary>

| File | What | Lines added | Lines removed |
|---|---|---|---|
| `README.md` | changed | 2 | 2 |
| `install.sh` | changed | 3 | 1 |
| `lib/panel.py` | changed | 166 | 8 |
| `lib/whatsapp.py` | new | 44 | 0 |
| `schema.sql` | changed | 77 | 0 |
| `tests/demand_check.py` | changed | 1 | 1 |
| `web/css/live.css` | changed | 5 | 0 |
| `web/index.html` | changed | 1 | 0 |
| `web/js/app.js` | changed | 1 | 1 |
| `web/js/pages.js` | changed | 40 | 14 |
| `web/js/whatsapp.js` | new | 65 | 0 |
| `web/wa-logo.jpg` | new | picture or font |  |

</details>
