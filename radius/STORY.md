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

## Version 3: a free address range, and the first real user (26 December 2026, 23:58)

**What changed:** one command moves our server to a free address range and keeps the users and plans.

**Problem:** on the real PC the move stopped at its last part. Running only that part again finished it.

**Result:** after a router backup we added one line to the live router, for one test user only. That user got online through our server on 27 December. Everyone else stayed on the old system.

**What we learned:** the test needed a small change in the user's home Wi-Fi device. Doing that in every home would take far too long.

## Version 4: full profiles and staff logins (27 December 2026, 01:26)

**What changed**
- Profiles (internet plans) with speed, boost, data limits, daily limits, night speeds, prices and points.
- End dates that work: the internet stops, or changes to a slower profile, and comes back after renewing.
- Staff logins with roles (Manager, Cashier, Support, Can look only), and ticks for what each person may do.

**Result:** all checks passed on a practice server and a practice MikroTik. It was not installed on the real PC, because version 5 came about one hour later with everything in it.

## Version 5: moving customers without visiting homes (27 December 2026, 02:34)

**What changed:** a "Move to our server" button. The customer keeps the same username and password. Our server stays silent about everyone who is not moved, so the router asks the old system for them.

**Problems**
- Moving a whole area at once cut that area off for a moment in the practice, and one device could not come back. So we move customers one by one or in small groups.
- Our app showed the test user as offline when they were online. Fixed.

**Result:** all checks passed on the practice MikroTik. With 300 customers connecting at once it took 73 seconds, against 68 without our server. It has not been tried with the real old system yet.
