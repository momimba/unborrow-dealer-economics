// Collect only rendered, unsigned XLM/USDC estimates in two new, isolated contexts.
// There is no key handling, user profile, wallet or network request inspection.
import { createRequire } from 'node:module';
import { pathToFileURL } from 'node:url';
import assert from 'node:assert/strict';
import { usdc } from './pool.mjs';

const local = createRequire(import.meta.url);
const sibling = createRequire(new URL('../../unborrow-release/package.json', import.meta.url));
let lib;
try {
  lib = local('playwright');
} catch {
  lib = sibling('playwright');
}
const app = 'https://app.soroswap.finance/';
const iso = () => new Date().toISOString();
const role = (p, name, r = 'button') => p.getByRole(r, { name, exact: true });
const inputs = (p) => p.locator('main input:visible');
const platform = (p) => p.getByText('Platform', { exact: true });

async function select(p) {
  await p.goto(app, { waitUntil: 'domcontentloaded', timeout: 45000 });
  await role(p, 'StellarLumens logo XLM').waitFor({ state: 'visible', timeout: 30000 });
  if (await role(p, 'Select token').isVisible()) {
    await role(p, 'Select token').click();
    await role(p, 'Search name or paste address', 'textbox').fill(usdc);
    assert.equal(await role(p, 'Search name or paste address', 'textbox').inputValue(), usdc);
    const rows = role(p, 'USD Coin USDC');
    await rows.nth(1).waitFor({ state: 'visible', timeout: 12000 });
    assert.equal(await role(p, 'Search name or paste address', 'textbox').inputValue(), usdc);
    assert((await rows.count()) === 2, 'Check token search results before recording');
    await rows.last().click();
  }
  await role(p, 'USD Coin logo USDC').waitFor({ state: 'visible' });
  assert.equal(await inputs(p).count(), 2);
}
async function selected(p) {
  // The colored controls are the protocol switches displayed by the public form.
  return p
    .locator('main span:visible')
    .evaluateAll((elements) =>
      elements
        .filter(
          (e) =>
            ['Soroswap', 'Aqua', 'Sushi', 'SDEX', 'Curve', 'Comet'].includes(e.innerText) &&
            e.parentElement.parentElement.querySelector('button')?.className.includes('bg-brand'),
        )
        .map((e) => e.innerText),
    );
}
async function settings(p, expected, init) {
  await inputs(p).first().fill('');
  await platform(p).waitFor({ state: 'hidden' });
  await role(p, 'Settings').click();
  await p.getByText('SDEX', { exact: true }).waitFor({ state: 'visible' });
  if (init && (await selected(p)).includes('SDEX') !== expected.includes('SDEX')) {
    await p.getByText('SDEX', { exact: true }).locator('../..').getByRole('button').click();
  }
  const enabled = await selected(p);
  assert.deepEqual(enabled, expected);
  await role(p, 'Close modal').click();
  return enabled;
}

export async function startForms(scope) {
  const browser = await lib.chromium.launch({ headless: true });
  const pages = {},
    protocols = {};
  try {
    await Promise.all(
      Object.entries(scope).map(async ([v, expected]) => {
        const context = await browser.newContext({
          locale: 'en-US',
          timezoneId: 'UTC',
          acceptDownloads: false,
          viewport: { width: 1376, height: 1100 },
        });
        const p = (pages[v] = await context.newPage());
        p.setDefaultTimeout(15500);
        await select(p);
        protocols[v] = await settings(p, expected, true);
      }),
    );
  } catch (error) {
    await browser.close();
    throw error;
  }
  return {
    protocols,
    async quote(plan, index) {
      const v = plan.order[index],
        p = pages[v];
      assert.equal(p.url(), app);
      assert(/^\d{1,6}\.\d{7}$/.test(plan.amount));
      const k = Number(plan.mode === 'out'),
        f = inputs(p).nth(k);
      await f.fill('');
      await platform(p).waitFor({ state: 'hidden' });
      const start = iso();
      await f.fill(plan.amount);
      await platform(p).waitFor({ state: 'visible' });
      const panel = p.locator('main');
      const { txt, io } = await panel.evaluate((e) => ({
        txt: e.innerText,
        io: [...e.querySelectorAll('input')].map((t) => t.value),
      }));
      const q = { start, end: iso(), mode: plan.mode, protocols: protocols[v], io, txt };
      assert(
        /Sell\s+XLM\s+.*\s+0 XLM\s+Buy\s+USDC\s+.*\s+0 USDC/.test(txt) && txt.includes('Connect Wallet'),
      );
      assert.equal(io.length, 2);
      assert.equal(Number(io[k].replaceAll(',', '')), Number(plan.amount));
      return q;
    },
    async verify() {
      for (const [v, expected] of Object.entries(scope)) await settings(pages[v], expected, false);
    },
    async close() {
      await browser.close();
    },
  };
}

if (import.meta.url === pathToFileURL(process.argv[1]).href) {
  const scope = {
    'all-routes': ['Soroswap', 'Aqua', 'Sushi', 'SDEX', 'Curve'],
    'soroban-only': ['Soroswap', 'Aqua', 'Sushi', 'Curve'],
  };
  const forms = await startForms(scope);
  try {
    console.log('Verified public Mainnet pair and protocols', forms.protocols);
    await forms.verify();
  } finally {
    await forms.close();
  }
}
