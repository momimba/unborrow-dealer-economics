// Read-only AXIS Mainnet API. No order, account or transaction endpoints.
import { usdc } from './pool.mjs';
import assert from 'node:assert/strict';
import { setTimeout as pause } from 'node:timers/promises';

const iso = () => new Date().toISOString();
const origin = 'https://api.axis.markets';
const depth = '/depth?market=XLM/' + usdc + '&depth=100&limit=500&step=0.00000001';

function quote(side, amount, direct = false) {
  assert(['in', 'out'].includes(side) && /^\d{1,6}\.\d{7}$/.test(amount));
  const units = BigInt(amount.replace('.', ''));
  assert(units > 0n);
  return (
    '/quote?sellingAsset=XLM&buyingAsset=' +
    usdc +
    '&amount=' +
    units +
    '&direction=' +
    (side === 'out' ? 'strict_receive' : 'strict_send') +
    (direct ? '&direct=true' : '')
  );
}

async function once(endpoint) {
  assert(
    endpoint === depth || endpoint.startsWith('/quote?sellingAsset=XLM&buyingAsset=' + usdc + '&amount='),
  );
  const started = iso(),
    url = origin + endpoint;
  try {
    const res = await fetch(url, {
      headers: { Accept: 'application/json', 'Cache-Control': 'no-cache' },
      method: 'GET',
      redirect: 'error',
      signal: AbortSignal.timeout(6000),
    });
    const status = res.status;
    const data = await res.json().catch(() => ({ error: 'Non-JSON response' }));
    return { url, started, ended: iso(), serverDate: res.headers.get('date'), http: status, data };
  } catch (e) {
    return {
      url,
      started,
      ended: iso(),
      http: null,
      serverDate: null,
      data: { error: e.name === 'TimeoutError' ? 'Timeout' : 'Network error' },
    };
  }
}
async function get(endpoint) {
  const first = await once(endpoint);
  // An economic rejection is final. Retry only transient service failures.
  if (first.http === null || first.http === 409 || first.http >= 500) {
    await pause(1250);
    const second = await once(endpoint);
    return { ...second, prior: first };
  }
  return first;
}

export async function readAxis(plan) {
  const calls = { routed: get(quote(plan.mode, plan.amount)) };
  if (plan.kind === 'OUT') {
    calls.direct = get(quote('out', plan.amount, true));
    calls.depth = get(depth);
    if (plan.index === 1) calls.control = get(quote('out', '10.0000000', true));
  }
  return Object.fromEntries(
    await Promise.all(Object.entries(calls).map(async ([name, resp]) => [name, await resp])),
  );
}
