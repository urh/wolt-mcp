// Wolt login and the pay click. The password is read from a file. Never print it.
import fs from 'node:fs';
import { pathToFileURL } from 'node:url';

const camoufoxPath = process.env.CAMOUFOX_MODULE
  || '/opt/uri-assistant/finance/amex-camoufox/node_modules/@hieutran094/camoufox-js/dist/index.js';
const { Camoufox } = await import(pathToFileURL(camoufoxPath).href);

process.env.MOZ_DISABLE_CONTENT_SANDBOX = '1';
try { fs.writeFileSync('/proc/self/oom_score_adj', '900'); } catch {}

const command = process.argv[2] || '';
const statePath = process.env.WOLT_BROWSER_STATE || '';
const email = (process.env.WOLT_EMAIL || '').trim();
const method = (process.env.WOLT_LOGIN_METHOD || 'google').trim();

function emit(payload) {
  process.stdout.write(JSON.stringify(payload) + '\n');
}

function readPassword() {
  const path = process.env.WOLT_PASSWORD_FILE || '';
  if (!path || !fs.existsSync(path)) {
    throw new Error('password file is missing');
  }
  return fs.readFileSync(path, 'utf8').trim();
}

function unwrap(value) {
  let text = decodeURIComponent(value || '').trim();
  for (let i = 0; i < 3; i += 1) {
    if (text.length >= 2 && text.startsWith('"') && text.endsWith('"')) {
      text = text.slice(1, -1);
    }
  }
  if (text.startsWith('{')) {
    try {
      const data = JSON.parse(text);
      text = data.refreshToken || data.refresh_token || '';
    } catch {}
  }
  return String(text || '').trim();
}

async function openContext(browser) {
  const options = {};
  if (statePath && fs.existsSync(statePath)) options.storageState = statePath;
  return browser.newContext(options);
}

async function save(context) {
  if (!statePath) return;
  fs.mkdirSync(statePath.replace(/\/[^/]+$/, ''), { recursive: true });
  await context.storageState({ path: statePath });
}

async function refreshToken(context) {
  const cookies = await context.cookies('https://wolt.com');
  const cookie = cookies.find((item) => item.name === '__wrtoken');
  return cookie ? unwrap(cookie.value) : '';
}

async function googleLogin(page, password) {
  await page.goto('https://wolt.com/he/me', { waitUntil: 'domcontentloaded', timeout: 60000 });
  const google = page.getByRole('button', { name: /google/i }).first();
  await google.click({ timeout: 20000 });
  const mail = page.locator('input[type="email"]').first();
  await mail.waitFor({ timeout: 20000 });
  await mail.fill(email);
  await page.keyboard.press('Enter');
  const pass = page.locator('input[type="password"]').first();
  await pass.waitFor({ timeout: 20000 });
  await pass.fill(password);
  await page.keyboard.press('Enter');
}

async function emailLogin(page, password) {
  await page.goto('https://wolt.com/he/me', { waitUntil: 'domcontentloaded', timeout: 60000 });
  const box = page.locator('input[type="email"]').first();
  await box.waitFor({ timeout: 20000 });
  await box.fill(email);
  await page.keyboard.press('Enter');
  const pass = page.locator('input[type="password"]').first();
  const visible = await pass.waitFor({ timeout: 8000 }).then(() => true).catch(() => false);
  if (!visible) {
    throw new Error('Wolt did not ask for a password. Consumer login here is Google, or an email code.');
  }
  await pass.fill(password);
  await page.keyboard.press('Enter');
}

async function waitForSession(context) {
  const deadline = Date.now() + 90000;
  while (Date.now() < deadline) {
    const token = await refreshToken(context);
    if (token) return token;
    await new Promise((resolve) => setTimeout(resolve, 1000));
  }
  throw new Error('login did not reach a Wolt session');
}

async function doLogin(page, context) {
  const password = readPassword();
  if (method === 'email') await emailLogin(page, password);
  else await googleLogin(page, password);
  return waitForSession(context);
}

function amount(text) {
  const folded = text.replace(/,/g, '');
  const patterns = [
    /לתשלום\s*₪?\s*(\d+(?:\.\d{1,2})?)/,
    /סה"כ\s*₪?\s*(\d+(?:\.\d{1,2})?)/,
    /₪\s*(\d+(?:\.\d{1,2})?)\s*(?:לתשלום|סה"כ)/,
  ];
  let found = null;
  for (const pattern of patterns) {
    const matches = folded.match(new RegExp(pattern, 'g'));
    if (!matches) continue;
    const last = matches[matches.length - 1].match(pattern);
    if (last) found = Number(last[1]);
  }
  return found;
}

async function doPay(page) {
  const confirm = Number(process.env.WOLT_CONFIRM_TOTAL || '');
  if (!Number.isFinite(confirm)) throw new Error('confirm total is missing');
  const url = process.env.WOLT_CHECKOUT_URL || 'https://wolt.com/he/checkout';
  await page.goto(url, { waitUntil: 'domcontentloaded', timeout: 60000 });
  await page.waitForTimeout(3000);
  const text = await page.locator('body').innerText();
  const shown = amount(text);
  if (shown == null) throw new Error('the checkout total is not on the page, so nothing was ordered');
  if (Math.abs(shown - confirm) > 0.05) {
    throw new Error(`not ordering: the page says ${shown.toFixed(2)} and the confirmation was ${confirm.toFixed(2)}`);
  }
  const button = page.getByRole('button', { name: 'לביצוע ההזמנה' }).first();
  await button.click({ timeout: 15000 });
  await page.waitForTimeout(5000);
  return { ordered: true, total_ils: shown, url: page.url() };
}

const browser = await Camoufox({ headless: true });
try {
  const context = await openContext(browser);
  const page = await context.newPage();
  if (command === 'login') {
    const token = await doLogin(page, context);
    await save(context);
    emit({ ok: true, refresh_token: token });
  } else if (command === 'pay') {
    const result = await doPay(page);
    await save(context);
    emit({ ok: true, ...result });
  } else {
    throw new Error(`unknown command ${command}`);
  }
} catch (err) {
  emit({ ok: false, error: String(err && err.message || err) });
  process.exitCode = 1;
} finally {
  await browser.close();
}
