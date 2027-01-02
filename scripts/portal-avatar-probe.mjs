// Portal probe: serves public/ with mocked /api endpoints and drives the
// NEW avatar upload system in real Chromium — file-dialog path (setInputFiles)
// AND a real drag-and-drop DataTransfer drop, plus the mobile layout.
// Usage: node scripts/portal-avatar-probe.mjs
import { chromium } from 'playwright';
import http from 'node:http';
import { readFile } from 'node:fs/promises';
import path from 'node:path';

const ROOT = process.argv[2] ?? 'services/aegis-id-portal/public';
const MIME = { '.html': 'text/html', '.js': 'text/javascript', '.css': 'text/css', '.svg': 'image/svg+xml', '.png': 'image/png', '.mjs': 'text/javascript' };

let avatarStore = { data_b64: null, calls: 0 };

const server = http.createServer(async (req, res) => {
  const url = new URL(req.url, 'http://x');
  const p = url.pathname;
  if (p === '/api/auth/me') {
    res.setHeader('Content-Type', 'application/json');
    res.end(JSON.stringify({ email: 'probe@example.com', username: 'probe', display_name: 'Probe', avatar_url: avatarStore.url ?? null, has_password: true, sync_linked: true }));
    return;
  }
  if (p === '/api/account/profile') {
    res.setHeader('Content-Type', 'application/json');
    res.end(JSON.stringify({ identity: { username: 'probe', display_name: 'Probe', avatar_url: avatarStore.url ?? null }, public_profile: { username: 'probe', avatar_url: avatarStore.url ?? null, source: 'os' } }));
    return;
  }
  if (p === '/api/account/avatar' && req.method === 'PUT') {
    let body = '';
    req.on('data', (c) => (body += c));
    req.on('end', () => {
      avatarStore.calls += 1;
      const json = JSON.parse(body);
      avatarStore = { ...json, calls: avatarStore.calls, url: `/api/avatar/probe?v=${avatarStore.calls}` };
      res.setHeader('Content-Type', 'application/json');
      res.end(JSON.stringify({ ok: true, avatar_url: avatarStore.url, identity: { username: 'probe', avatar_url: avatarStore.url, display_name: 'Probe' } }));
    });
    return;
  }
  if (p === '/api/account/avatar' && req.method === 'DELETE') {
    avatarStore.url = null;
    res.setHeader('Content-Type', 'application/json');
    res.end(JSON.stringify({ ok: true }));
    return;
  }
  if (p.startsWith('/api/avatar/') && avatarStore.data_b64) {
    res.setHeader('Content-Type', 'image/jpeg');
    res.setHeader('Connection', 'close');
    res.end(Buffer.from(avatarStore.data_b64, 'base64'));
    return;
  }
  if (p === '/api/passkeys' || p === '/api/account/connections') {
    res.setHeader('Content-Type', 'application/json');
    res.end(JSON.stringify(p === '/api/passkeys' ? { passkeys: [] } : { browser: [], os: [], portal: [{ id: 1, current: true, created_at: Math.floor(Date.now() / 1000), last_seen_at: Math.floor(Date.now() / 1000), user_agent: 'probe' }] }));
    return;
  }
  if (p.startsWith('/api/')) { res.writeHead(404); res.end('{}'); return; }
  try {
    const file = p === '/' ? '/index.html' : p;
    const data = await readFile(path.join(ROOT, file));
    res.setHeader('Content-Type', MIME[path.extname(file)] ?? 'application/octet-stream');
    res.setHeader('Connection', 'close');
    res.end(data);
  } catch { res.writeHead(404); res.end('nope'); }
});

await new Promise((r) => server.listen(8977, r));
console.log('mock portal on :8977');

const browser = await chromium.launch();
const results = [];
const check = (name, ok) => { results.push([name, ok]); console.log(`${ok ? 'PASS' : 'FAIL'} — ${name}`); };
async function goto(page, url) {
  for (let i = 0; ; i++) {
    try { await page.goto(url, { waitUntil: 'domcontentloaded', timeout: 20000 }); return; }
    catch (e) { if (i >= 2) throw e; console.log('goto retry', i + 1); }
  }
}

// the sandbox cannot reach fonts.googleapis.com — abort external requests so
// the page 'load' event never waits on them
browser.on('context', (ctx) => ctx.route(/^(?!http:\/\/localhost)/, (route) => route.abort()));

// ── desktop: file-dialog upload path ─────────────────────────────────────
{
  const page = await browser.newPage({ viewport: { width: 1280, height: 900 } });
  await goto(page, 'http://localhost:8977/');
  await page.waitForSelector('#view-dash:not(.hidden)');
  check('dashboard renders with avatar picker', await page.isVisible('#avatar-picker'));
  check('old Avatar URL field is gone', (await page.$('#pf-avatar')) === null);
  check('remove button hidden while no avatar', await page.isHidden('#avatar-remove'));
  // no picture yet → the header falls back to the display-name initial
  const noPic = await page.evaluate(() => document.querySelector('#avatar').textContent.trim());
  check('no-picture header shows the initial fallback', noPic === 'P');
  // build a REAL picture in-page (800x600, distinct left/right halves) and
  // feed it through the file input like a user-picked file
  await page.evaluate(() => {
    window.b64fromBlob = async (blob) => {
      const buf = new Uint8Array(await blob.arrayBuffer());
      let bin = '';
      for (const b of buf) bin += String.fromCharCode(b);
      return btoa(bin);
    };
  });
  const pngB642 = await page.evaluate(async () => {
    const c = document.createElement('canvas');
    c.width = 800; c.height = 600;
    const g = c.getContext('2d');
    g.fillStyle = '#ff5f57'; g.fillRect(0, 0, 400, 600);
    g.fillStyle = '#28c840'; g.fillRect(400, 0, 400, 600);
    const blob = await new Promise((r) => c.toBlob(r, 'image/png'));
    return window.b64fromBlob(blob);
  });
  await page.setInputFiles('#avatar-file', { name: 'photo.png', mimeType: 'image/png', buffer: Buffer.from(pngB642, 'base64') });
  await page.waitForFunction(() => document.querySelector('#avatar-note').textContent.includes('Uploaded'), null, { timeout: 8000 });
  check('file-dialog upload → stored + linked', avatarStore.data_b64?.length > 100 && avatarStore.data_b64.length <= 80000);
  const b64 = avatarStore.data_b64;
  const bin = Buffer.from(b64, 'base64');
  check('uploaded payload is a JPEG under budget', bin[0] === 0xff && bin[1] === 0xd8 && bin.length < 60000);
  check('header avatar mirrors the upload', await page.waitForFunction(() => document.querySelector('#avatar').style.backgroundImage.includes('/api/avatar/'), null, { timeout: 4000 }).then(() => true).catch(() => false));
  // THE "A in avatar" BUG: the initial must NOT render on top of the picture
  const letterOnPic = await page.evaluate(() => document.querySelector('#avatar').textContent.trim());
  check('no letter drawn over the uploaded picture', letterOnPic === '');
  check('preview shows the picture', await page.waitForFunction(() => document.querySelector('#avatar-preview').classList.contains('filled'), null, { timeout: 4000 }).then(() => true).catch(() => false));
  check('remove button appears with an avatar', await page.isVisible('#avatar-remove'));

  // remove path
  await page.click('#avatar-remove');
  await page.waitForFunction(() => !document.querySelector('#avatar-preview').classList.contains('filled'), null, { timeout: 4000 });
  check('remove clears preview', avatarStore.url === null);
  await page.waitForFunction(() => !document.querySelector('#avatar').style.backgroundImage.includes('/api/avatar/'), null, { timeout: 4000 }).catch(() => {});
  const letterAfterRemove = await page.evaluate(() => document.querySelector('#avatar').textContent.trim());
  check('initial fallback returns after remove', letterAfterRemove === 'P');
  await page.close();
}

// ── desktop: real drag-and-drop path ─────────────────────────────────────
{
  const page = await browser.newPage({ viewport: { width: 1280, height: 900 } });
  await goto(page, 'http://localhost:8977/');
  await page.waitForSelector('#view-dash:not(.hidden)');
  const dataTransfer = await page.evaluateHandle(() => {
    const dt = new DataTransfer();
    // a 1600x900 PNG (bigger than the 256 cap — the resize must shrink it)
    const dt2 = dt;
    return dt2;
  });
  await page.evaluate(async (dt) => {
    // build a real File from canvas: 1600x900 gradient
    const c = document.createElement('canvas');
    c.width = 1600; c.height = 900;
    const g = c.getContext('2d');
    const grad = g.createLinearGradient(0, 0, 1600, 900);
    grad.addColorStop(0, '#ff5f57'); grad.addColorStop(1, '#28c840');
    g.fillStyle = grad; g.fillRect(0, 0, 1600, 900);
    const blob = await new Promise((r) => c.toBlob(r, 'image/png'));
    dt.items.add(new File([blob], 'drop.png', { type: 'image/png' }));
  }, dataTransfer);
  await page.dispatchEvent('#avatar-picker', 'drop', { dataTransfer });
  await page.waitForFunction(() => document.querySelector('#avatar-note').textContent.includes('Uploaded'), null, { timeout: 8000 });
  const bin = Buffer.from(avatarStore.data_b64, 'base64');
  check('drag-and-drop upload lands', bin[0] === 0xff && bin[1] === 0xd8);
  check('1600px drop resized into budget', bin.length < 60000 && avatarStore.data_b64.length <= 80000);
  await page.close();
}

// ── mobile 390x844: layout + the same drop path ──────────────────────────
{
  const page = await browser.newPage({ viewport: { width: 390, height: 844 }, isMobile: true, hasTouch: true });
  await goto(page, 'http://localhost:8977/');
  await page.waitForSelector('#view-dash:not(.hidden)');
  const tabs = await page.evaluate(() => {
    const tabsEl = document.querySelector('.dash-tabs');
    const rects = [...tabsEl.querySelectorAll('.tab')].map((t) => t.getBoundingClientRect());
    return { sameRow: new Set(rects.map((r) => Math.round(r.top))).size === 1, widths: rects.map((r) => Math.round(r.width)) };
  });
  check('three dashboard tabs share one row on phone', tabs.sameRow && tabs.widths.every((w) => w > 80));
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
  check('no horizontal overflow on phone', overflow <= 1);
  await page.screenshot({ path: '/tmp/render/portal-mobile-profile.png', fullPage: false });
  // drop on mobile (hasTouch — dispatch still works)
  const dt2 = await page.evaluateHandle(() => new DataTransfer());
  await page.evaluate(async (dt) => {
    const c = document.createElement('canvas');
    c.width = 500; c.height = 500;
    const g = c.getContext('2d');
    g.fillStyle = '#1d4fea'; g.beginPath(); g.arc(250, 250, 240, 0, Math.PI * 2); g.fill();
    const blob = await new Promise((r) => c.toBlob(r, 'image/png'));
    dt.items.add(new File([blob], 'm.png', { type: 'image/png' }));
  }, dt2);
  await page.dispatchEvent('#avatar-picker', 'drop', { dataTransfer: dt2 });
  await page.waitForFunction(() => document.querySelector('#avatar-note').textContent.includes('Uploaded'), null, { timeout: 8000 });
  check('mobile drop upload works', avatarStore.url !== null);
  await page.screenshot({ path: '/tmp/render/portal-mobile-uploaded.png' });
  await page.close();
}

await browser.close();
server.close();
const failed = results.filter(([, ok]) => !ok);
console.log(`\n${results.length - failed.length}/${results.length} checks pass`);
process.exit(failed.length ? 1 : 0);
