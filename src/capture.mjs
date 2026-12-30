// Local research form. Only the displayed public Soroswap quotes are entered in it.
// No wallet, account, private API, credential, simulation, signing or submission.
import http from 'node:http';
import { setTimeout as pause } from 'node:timers/promises';
import fs from 'node:fs';
import { gzipSync, gunzipSync } from 'node:zlib';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import assert from 'node:assert/strict';
import { issuer, readPool, stringify } from './pool.mjs';

const root = path.dirname(path.dirname(fileURLToPath(import.meta.url)));
const raw = path.join(root, 'raw');
const now = () => new Date().toISOString();
const read = (f) => JSON.parse(fs.readFileSync(f, 'utf8'));
const write = (f, v) => fs.writeFileSync(f, stringify(v) + '\n', { flag: 'wx', mode: 0o600 });
const fmt = (q) => q / 10000000n + '.' + String(q % 10000000n).padStart(7, '0');
const units = (str) => {
  assert(/^\d+(?:\.\d{1,7})?$/.test(str));
  const [a, b = ''] = str.split('.');
  return BigInt(a) * 10000000n + BigInt(b.padEnd(7, '0'));
};
const up = (n, d) => (n + d - 1n) / d;
const S = 10000000n;
const sizes = [50, 100, 500, 1000, 5000, 10000];
const feeSample = read(path.join(raw, 'fee_inputs.json'));
const median = (a) => {
  const x = a.map(Number).sort((a, b) => a - b);
  return BigInt((x[(x.length - 1) >> 1] + x[x.length >> 1]) / 2);
};
const g = median(feeSample.guard_v21_testnet_ledger_and_net_xlm.map((q) => units(q[1])));
const cycle = Object.values(feeSample.mainnet_historical_stroops)
  .map(median)
  .reduce((a, b) => a + b);

function rate({ config: c, data: d }) {
  // Instantaneous rate on stored balances. No accrual transaction or call.
  const borrow = up(BigInt(d.d_supply) * BigInt(d.d_rate), 10n ** 12n);
  const deposits = (BigInt(d.b_supply) * BigInt(d.b_rate)) / 10n ** 12n;
  const u = borrow >= deposits ? S : up(borrow * S, deposits),
    target = BigInt(c.util);
  const mod = BigInt(d.ir_mod),
    a = BigInt(c.r_base),
    b = BigInt(c.r_one),
    t = BigInt(c.r_two);
  const part = (n, d, k) => up(up(n * S, d) * k, S);
  let apr;
  if (u <= target) apr = up((a + part(u, target, b)) * mod, S);
  else if (u <= 9500000n) apr = up((a + b + part(u - target, 9500000n - target, t)) * mod, S);
  else apr = up((a + b + t) * mod, S) + part(u - 9500000n, 500000n, BigInt(c.r_three));
  return { apr: fmt(apr), utilization: fmt(u) };
}
const asset = (k) =>
  k + '_asset_type=credit_alphanum4&' + k + '_asset_code=USDC&' + k + '_asset_issuer=' + issuer;
const book = '/order_book?selling_asset_type=native&' + asset('buying') + '&limit=100';
const classicPool = '/liquidity_pools?reserves=native,USDC:' + issuer;
const route = (mode, amount) =>
  mode === 'out'
    ? '/paths/strict-receive?source_assets=native&' + asset('destination') + '&destination_amount=' + amount
    : '/paths/strict-send?source_asset_type=native&source_amount=' +
      amount +
      '&destination_assets=USDC:' +
      issuer;
async function horizon(p, tries = 0) {
  assert(
    p === classicPool ||
      /^\/(order_book\?|paths\/strict-(?:send|receive)\?|fee_stats$|ledgers\/\d+$)/.test(p),
  );
  const url = 'https://horizon.stellar.org' + p,
    started = now();
  const r = await fetch(url, {
    headers: { Accept: 'application/json', 'Cache-Control': 'no-cache' },
    signal: AbortSignal.timeout(10500),
    redirect: 'error',
  });
  const data = await r.json();
  if (r.status === 404 && p.startsWith('/ledgers/') && tries < 6) {
    // Public RPC can be a ledger ahead of Horizon ingestion.
    await pause(1250);
    return horizon(p, tries + 1);
  }
  if (!r.ok) throw Error('Horizon returned ' + r.status + ' for ' + p.split('?')[0]);
  const ledger = Number(r.headers.get('latest-ledger') || data.last_ledger || data.sequence);
  assert(ledger > 0);
  return { url, started, ended: now(), serverDate: r.headers.get('date'), ledger, data };
}
function best(h, mode) {
  const values = h.data._embedded.records.map((r) => {
    assert.equal(r.source_asset_type, 'native');
    assert.equal(r.destination_asset_issuer, issuer);
    assert.equal(r.destination_asset_code, 'USDC');
    return units(mode === 'out' ? r.source_amount : r.destination_amount);
  });
  assert(values.length > 0, 'Missing path');
  return fmt(values.reduce((a, b) => ((mode === 'out' ? a <= b : a >= b) ? a : b)));
}
const dirName = process.argv[2] || '';
if (!/^w[0-9]{2}$/.test(dirName))
  throw Error(
    'Use node src/capture.mjs w01 for the first window. Choose a new number for each fresh window.',
  );
const number = Number(dirName.slice(1)),
  dir = path.join(raw, dirName);
fs.mkdirSync(dir, { recursive: true, mode: 0o700 });
const metaFile = path.join(dir, 'context.json');
const anchorFile = path.join(raw, 'fixed_payouts.json');
let meta;
if (!fs.existsSync(metaFile)) {
  const started = now();
  const rpc = await readPool();
  const { apr, utilization } = rate(rpc.decoded.U);
  const [fees, header, book0, ...qs] = await Promise.all([
    horizon('/fee_stats'),
    horizon('/ledgers/' + rpc.decoded.ledger),
    horizon(book),
    ...sizes.map((n) => horizon(route('out', fmt(BigInt(n) * S)))),
  ]);
  assert.equal(header.data.sequence, rpc.decoded.ledger);
  const initial = Object.fromEntries(sizes.map((n, i) => [n, best(qs[i], 'out')]));
  if (!fs.existsSync(anchorFile)) {
    assert.equal(number, 1, 'Missing w01 anchors');
    write(anchorFile, {
      source: 'w01/context.json initial strict-receive minima, held fixed in every window',
      xlm: initial,
    });
  }
  meta = {
    window: dirName,
    started,
    ended: now(),
    rpc,
    fees,
    header,
    book0,
    strictReceive: qs,
    initial,
    fixed: read(anchorFile).xlm,
    apr,
    utilization,
    app: 'https://app.soroswap.finance/',
    scope: {
      'soroban-only': ['Soroswap', 'Aqua', 'Sushi', 'Curve'],
      'all-routes': ['Soroswap', 'Aqua', 'Sushi', 'SDEX', 'Curve'],
    },
    fundingHours: 6,
    rebalanceBpsOnDebt: 1,
    guardXlm: fmt(g),
    classicCycleExSwapXlm: fmt(cycle),
  };
  write(metaFile, meta);
} else meta = read(metaFile);
const fee = BigInt(meta.rpc.decoded.fee_stroops);
const schedule = [];
for (const d of number % 2 ? sizes : [...sizes].reverse()) {
  for (const kind of ['OUT', 'GROSS', 'PLUS5', 'FIXED', 'HALF']) {
    if (kind === 'HALF' && sizes.includes(d / 2)) continue; // never repeat an identical UI amount in one window
    const first = (number + schedule.length) % 2 ? 'soroban-only' : 'all-routes';
    schedule.push({
      index: schedule.length + 1,
      d,
      kind,
      order: [first, first === 'soroban-only' ? 'all-routes' : 'soroban-only'],
    });
  }
}
function file(x) {
  return path.join(dir, x.d + '-' + x.kind + '.json.gz');
}
function readGz(x) {
  return JSON.parse(gunzipSync(fs.readFileSync(file(x))).toString());
}
function next() {
  const x = schedule.find((z) => !fs.existsSync(file(z)));
  if (!x) return { done: true, window: dirName };
  const D = BigInt(x.d) * S;
  let amount,
    mode = 'out';
  if (x.kind === 'OUT') amount = fmt(D);
  if (x.kind === 'HALF') amount = fmt(D / 2n);
  if (x.kind === 'GROSS') amount = fmt(D + up(D * units(meta.apr) * 6n, S * 8760n) + D / 10000n);
  if (x.kind === 'FIXED') {
    amount = meta.fixed[x.d];
    mode = 'in';
  }
  if (x.kind === 'PLUS5') {
    const { middle } = readGz({ ...x, kind: 'OUT' });
    const ref = units(best(middle.path, 'out'));
    // A real fixed sell input for this window. Approximate staging with Q(D) plus two cycles.
    amount = fmt(ref + 2n * (cycle + fee) - g + up(ref * 5n, 10000n));
    mode = 'in';
  }
  assert(units(amount) > 0n);
  return { window: dirName, ...x, mode, amount };
}
async function snap(plan) {
  const p = route(plan.mode, plan.amount);
  const [h, b, pool] = await Promise.all([horizon(p), horizon(book), horizon(classicPool)]);
  const result = { path: h, book: b, pool };
  // Keep the first response even at a ledger boundary. Try to align with one extra read.
  if (h.ledger !== b.ledger) {
    if (h.ledger < b.ledger) {
      const newer = await horizon(p);
      if (newer.ledger === b.ledger) {
        result.earlierPath = h;
        result.path = newer;
      } else result.unmatchedPath = newer;
    } else {
      const newer = await horizon(book);
      if (newer.ledger === h.ledger) {
        result.earlierBook = b;
        result.book = newer;
      } else result.unmatchedBook = newer;
    }
  }
  if (result.pool.ledger < result.book.ledger) {
    result.earlierPool = result.pool;
    result.pool = await horizon(classicPool);
  }
  result.best = best(result.path, plan.mode);
  return result;
}
const numeric = (x) => x.replaceAll(',', '');
function validate(q, plan, which) {
  const venue = plan.order[which];
  assert.equal(q.mode, plan.mode);
  assert.deepEqual(q.protocols, meta.scope[venue]);
  assert.equal(q.io.length, 2);
  assert.equal(units(numeric(q.io[plan.mode === 'out' ? 1 : 0])), units(plan.amount));
  assert(
    q.txt.length < 2500 &&
      /Sell\s+XLM/.test(q.txt) &&
      /Buy\s+USDC/.test(q.txt) &&
      q.txt.includes('Connect Wallet'),
  );
  assert(Date.parse(q.start) <= Date.parse(q.end) && Math.abs(Date.parse(q.end) - Date.now()) < 60000);
  const expected = q.txt.match(/Expected (input|output)\s+([0-9.,]+)/);
  if (!expected) throw Error('Wait for a complete quote and try again');
  assert.equal(expected[1], plan.mode === 'out' ? 'input' : 'output');
  assert.equal(units(numeric(expected[2])), units(numeric(q.io[plan.mode === 'out' ? 0 : 1])));
  assert(q.txt.includes('Platform') && q.txt.includes('Path'));
  if (venue === 'soroban-only') assert(!q.txt.includes('SDEX'));
  return { venue, mode: q.mode, protocols: q.protocols, start: q.start, end: q.end, io: q.io, txt: q.txt };
}
let draft = null;
function status() {
  return {
    next: next(),
    step: !draft ? 'ready' : !draft.first ? 'first' : 'second',
    total: schedule.length,
  };
}
let busy = false;
async function act(action, payload) {
  assert(!busy, 'Pending request');
  busy = true;
  try {
    if (action === 'retry') {
      draft = null;
      return status();
    }
    const plan = next();
    assert(!plan.done);
    if (action === 'begin') {
      assert(!draft);
      draft = { plan, before: await snap(plan) };
    } else if (action === 'log') {
      assert(draft);
      const n = draft.first ? 1 : 0;
      const parsed = validate(payload, plan, n);
      const h = await snap(plan);
      if (!n) {
        draft.first = parsed;
        draft.middle = h;
      } else {
        const row = { ...draft, second: parsed, after: h };
        fs.writeFileSync(file(plan), gzipSync(stringify(row, 0) + '\n'), { flag: 'wx', mode: 0o600 });
        console.log(
          plan.index,
          plan.d,
          plan.kind,
          plan.amount,
          row.middle.best,
          row.first.io,
          row.second.io,
        );
        draft = null;
      }
    } else throw Error('Unknown action');
    return status();
  } finally {
    busy = false;
  }
}
const port = 18764,
  host = '127.0.0.1',
  base = 'http://' + host + ':' + port;
const page = fs.readFileSync(path.join(root, 'src/form.html'), 'utf8');
const server = http.createServer(async (req, res) => {
  res.setHeader('Cache-Control', 'no-store');
  res.setHeader('X-Frame-Options', 'DENY');
  res.setHeader(
    'Content-Security-Policy',
    "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; connect-src 'self'; base-uri 'none'; frame-ancestors 'none'",
  );
  try {
    assert.equal(req.headers.host, host + ':' + port);
    if (req.method === 'GET' && req.url === '/') {
      res.setHeader('Content-Type', 'text/html; charset=utf-8');
      res.end(page);
      return;
    }
    if (req.method === 'GET' && req.url === '/status') {
      res.setHeader('Content-Type', 'application/json');
      res.end(stringify(status(), 0));
      return;
    }
    if (
      req.url !== '/action' ||
      req.method !== 'POST' ||
      req.headers.origin !== base ||
      req.headers['content-type'] !== 'application/json'
    ) {
      res.writeHead(404);
      res.end();
      return;
    }
    let body = '';
    for await (const b of req) {
      body += b;
      assert(body.length < 5000);
    }
    const { action, payload } = JSON.parse(body);
    const result = await act(action, payload);
    res.setHeader('Content-Type', 'application/json');
    res.end(stringify(result, 0));
    if (result.next.done) server.close();
  } catch (e) {
    res.writeHead(400);
    res.end(stringify({ error: e.message }));
    console.error(e.message);
  }
});
// Optional joint collection leaves the original triplet schema and files unchanged.
// The AXIS requests run alongside the middle Horizon read for the same exact amount.
async function joint() {
  const { startForms } = await import('./public-form.mjs');
  const { readAxis } = await import('./axis.mjs');
  const axisDir = path.join(raw, 'axis', dirName);
  fs.mkdirSync(axisDir, { recursive: true, mode: 0o700 });
  const axisFile = (plan) => path.join(axisDir, path.basename(file(plan)));
  const halfCheck = process.argv.includes('--half-check');
  const halfDir = path.join(raw, 'staging', dirName);
  if (halfCheck) fs.mkdirSync(halfDir, { recursive: true, mode: 0o700 });
  const halfFile = (plan) => path.join(halfDir, path.basename(file(plan)));
  // A separate read-only control. Never block a reference read on a failed control.
  async function halfQuote(plan) {
    const endpoint = route('out', fmt((BigInt(plan.d) * S) / 2n));
    const started = now();
    try {
      return await horizon(endpoint);
    } catch (error) {
      return {
        started,
        ended: now(),
        url: 'https://horizon.stellar.org' + endpoint,
        error: /^Horizon returned \d+ /.test(error.message) ? error.message : 'Read failed',
      };
    }
  }
  const options = await startForms(meta.scope);
  console.log('Confirmed protocols', options.protocols);
  try {
    while (!next().done) {
      const plan = next();
      assert(!fs.existsSync(axisFile(plan)));
      const sample = halfCheck && plan.kind === 'GROSS';
      if (sample) assert(!fs.existsSync(halfFile(plan)));
      const halves = sample ? [halfQuote(plan)] : [];
      await act('begin');
      const q = await options.quote(plan, 0);
      validate(q, plan, 0);
      const pending = readAxis(plan);
      if (sample) halves.push(halfQuote(plan));
      await act('log', q);
      const second = await options.quote(plan, 1);
      if (sample) halves.push(halfQuote(plan));
      await act('log', second);
      const axis = await pending;
      const record = { plan, axis };
      fs.writeFileSync(axisFile(plan), gzipSync(stringify(record, 0) + '\n'), { flag: 'wx', mode: 0o600 });
      if (sample) {
        const [before, middle, after] = await Promise.all(halves);
        const check = { plan, before, middle, after };
        fs.writeFileSync(halfFile(plan), gzipSync(stringify(check, 0) + '\n'), { flag: 'wx', mode: 0o600 });
      }
      if (plan.kind === 'OUT')
        console.log(
          'AXIS',
          plan.d,
          axis.routed.data.status,
          axis.direct.data.status,
          axis.depth.data.ledger,
        );
    }
    await options.verify();
    console.log('Complete', dirName, options.protocols);
  } finally {
    await options.close();
  }
}
if (next().done) console.log('Already complete', dirName);
else if (process.argv[3] === '--joint') await joint();
else server.listen(port, host, () => console.log('Open ' + base + '/', stringify(status(), 0), meta.apr));
