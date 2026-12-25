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
