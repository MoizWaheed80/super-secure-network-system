# Radius

Our own system for an internet service: a RADIUS server that tells a MikroTik router who may connect and at what speed, and a web panel for users, profiles, bills and staff.

![The panel's Home screen, with made-up data](panel.png)

_The picture shows made-up customers and numbers._

**Read [STORY.md](STORY.md)** for every version from the start: what we changed, what we added, the problems, and every file that changed.

| Folder | What is in it |
|---|---|
| [`versions/`](versions/) | One page for each version: what the version before had, what is new, and the problems |
| [`server/`](server/) | The newest server and panel. Not complete, on purpose: the money rules are left out. Version 5 is the last complete one. FreeRADIUS, PostgreSQL and Python on Ubuntu 24.04, with scripts to run it on a Windows PC |
| [`demo/`](demo/) | A panel with made-up customers. Open `demo/super-radius.html` in a browser |
| [`website-reader/`](website-reader/) | The tool that listed the pages of our old panel |

To see an older server version, open [the list of changes](https://github.com/MoizWaheed80/super-secure-network-system/commits/main) and choose one, for example "Radius version 2".

**Where it stands (27 December 2026):** one test user is online through our server. All other customers are still on the old system and will move in small groups.

**Before you use it:** the newest copy shows our work and is not meant to be installed, because parts are left out on purpose. The router and PC addresses in `server/windows/` are examples, so change them to your own. Passwords and router secrets are made during the setup and are never in this repository.
