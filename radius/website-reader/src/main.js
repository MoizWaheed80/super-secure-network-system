import fs from 'node:fs';
import path from 'node:path';
import readline from 'node:readline/promises';
import { fileURLToPath } from 'node:url';
import { chromium } from 'playwright-core';
import { Crawler } from './crawler.js';
import { writeReport } from './report.js';

const root = path.join(path.dirname(fileURLToPath(import.meta.url)), '..');
const profile = path.join(root, 'browser-profile');
const rl = readline.createInterface({ input: process.stdin, output: process.stdout });
const ask = async (q) => (await rl.question(q)).trim();

async function openBrowser() {
  const options = { headless: false, viewport: null, acceptDownloads: false, serviceWorkers: 'block', chromiumSandbox: true };
  if (process.env.BROWSER_PATH) return chromium.launchPersistentContext(profile, { ...options, executablePath: process.env.BROWSER_PATH });
  for (const channel of ['chrome', 'msedge']) {
    try { return await chromium.launchPersistentContext(profile, { ...options, channel }); } catch (e) {
      if (!/not found|is not found|ENOENT|install/i.test(e.message)) throw e;
    }
  }
  throw new Error('Google Chrome or Microsoft Edge is needed. Install one and start again.');
}

let context;
try {
  console.log('\nThis opens a separate browser on your computer. You sign in there yourself.');
  console.log('Your password is not recorded, and nothing is uploaded by this program.\n');
  let start;
  while (!start) {
    const a = await ask('Web address of the site: ');
    try { start = new URL(/^https?:\/\//i.test(a) ? a : `https://${a}`).href; } catch { console.log('That address is not valid. Example: https://panel.example.com'); }
  }
  const hide = (await ask('Names to hide in the shareable report, such as yours and your company (separate with commas, or leave empty): ')).split(',');

  context = await openBrowser();
  const page = context.pages()[0] || await context.newPage();
  await page.goto(start).catch(() => console.log('The page did not open cleanly. Check it in the browser window.'));
  await ask('\nSign in in the browser window. When you can see the main page, come back here and press Enter. ');

  const current = context.pages().filter((p) => /^https?:/.test(p.url())).at(-1) || page;
  const stamp = new Date().toISOString().slice(0, 19).replace(/[:T]/g, '-');
  const out = path.join(root, 'results', stamp);
  const crawler = new Crawler({
    context, page: current, outDir: path.join(out, 'PRIVATE-keep-on-this-computer'),
    maxPages: Number(process.env.MAX_PAGES) || 400,
    askLogin: () => ask('\nThe site signed you out. Sign in again in the browser window, then press Enter here. '),
  });
  crawler.recording = true;
  const share = path.join(out, 'SHARE-structure-only');

  console.log('\nReading. Leave the browser window alone until this finishes.\n');
  try { await crawler.run(); } finally { await crawler.finish(); if (crawler.pages.length) writeReport(crawler, share, hide); }

  const missed = [...crawler.skipped.values()].filter((s) => !/same layout|another website/.test(s.reason));
  console.log(`\nRead ${crawler.pages.length} pages. ${missed.length} links were left alone because opening them might change something or download a file.`);
  console.log('\nIf a page was missed, open it now in the browser window and it is recorded too.');
  console.log('You are in control in this step, so anything you save or delete there is real.');
  await crawler.follow(ask('Press Enter here when you are done. '));
  await crawler.finish();
  writeReport(crawler, share, hide);

  if (/^y/i.test(await ask('\nForget the sign-in on this computer? (y/n) '))) {
    await context.close(); context = null;
    fs.rmSync(profile, { recursive: true, force: true });
    console.log('Sign-in removed.');
  }
  console.log(`\nDone. Open this file to see what is on the site and choose what to keep:\n${path.join(share, 'report.html')}\n`);
} catch (e) {
  console.error(`\nStopped: ${e.message}`);
  process.exitCode = 1;
} finally {
  await context?.close().catch(() => {});
  rl.close();
}
