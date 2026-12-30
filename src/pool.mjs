// Fixed V2.1 public pool data only. No account keys, transaction construction or simulation.
import { createRequire } from 'node:module';
import { readFileSync } from 'node:fs';
import { pathToFileURL } from 'node:url';
import assert from 'node:assert/strict';
const local = createRequire(import.meta.url);
const sibling = createRequire(new URL('../../unborrow-release/package.json', import.meta.url));
let sdk;
try {
  sdk = local('@stellar/stellar-sdk');
} catch {
  sdk = sibling('@stellar/stellar-sdk');
}
const { Address, Asset, Contract, Networks, xdr, scValToNative } = sdk;
export const issuer = 'GA5ZSEJYB37JRC5AVCIA5MOP4RHTM335X2KGX3IHOJAPP5RE34K4KZVN';
export const pool = 'CBAKAZUEJBAFA2DCGBRS2WKJT3FNIMJBHTFL76AY7XMAVEINQNNIQWAO';
export const xlm = Asset.native().contractId(Networks.PUBLIC);
export const usdc = new Asset('USDC', issuer).contractId(Networks.PUBLIC);
assert.equal(xlm, 'CAS3J7GYLGXMF6TDJBBYYSE3HQ6BBSMLNUQ34T6TZMYMW2EVH34XOWMA');
assert.equal(usdc, 'CCW67TSZV3SSS2HXMBQ5JFGCKJNXKZM7UQUWUZPUTHXSTZLEO7SJMI75');
export const stringify = (o, indent = 2) =>
  JSON.stringify(o, (_, v) => (typeof v === 'bigint' ? String(v) : v), indent);
const url = 'https://rpc.mainnet.stellar.gateway.fm';
const enc = (k) => k.toXDR('base64');
const sym = xdr.ScVal.scvSymbol;
const pair = (k, id) => xdr.ScVal.scvVec([sym(k), new Address(id).toScVal()]);
const key = (contract, k) =>
  enc(
    xdr.LedgerKey.contractData(
      new xdr.LedgerKeyContractData({
        contract: new Address(contract).toScAddress(),
        key: k,
        durability: xdr.ContractDataDurability.persistent,
      }),
    ),
  );
const fields = {
  instance: enc(new Contract(pool).getFootprint()),
  list: key(pool, sym('ResList')),
  xConfig: key(pool, pair('ResConfig', xlm)),
  xData: key(pool, pair('ResData', xlm)),
  uConfig: key(pool, pair('ResConfig', usdc)),
  uData: key(pool, pair('ResData', usdc)),
  xBalance: key(xlm, pair('Balance', pool)),
  uBalance: key(usdc, pair('Balance', pool)),
};
async function get(method, params = {}) {
  assert(['getNetwork', 'getLedgerEntries', 'getFeeStats'].includes(method));
  const body = { jsonrpc: '2.0', id: 1, method, params };
  const started = new Date().toISOString();
  const r = await fetch(url, {
    headers: { 'Content-Type': 'application/json' },
    method: 'POST',
    body: JSON.stringify(body),
    redirect: 'error',
    signal: AbortSignal.timeout(20000),
  });
  assert.equal(r.status, 200);
  const { result, error } = await r.json();
  assert(result, error?.message);
  return { url, started, ended: new Date().toISOString(), body, result };
}
export function unpack({ net, entries, stats }) {
  assert.equal(net.result.passphrase, Networks.PUBLIC);
  assert.deepEqual(entries.body.params.keys, Object.values(fields));
  const vals = new Map(
    entries.result.entries.map((e) => [e.key, xdr.LedgerEntryData.fromXDR(e.xdr, 'base64').value.val]),
  );
  const val = (k) => scValToNative(vals.get(fields[k]));
  const inst = vals.get(fields.instance).instance;
  const config = scValToNative(xdr.ScVal.scvMap(inst.storage)).Config;
  const list = val('list');
  const reserve = (k, asset) => {
    const data = val(k + 'Data'),
      config = val(k + 'Config'),
      cash = val(k + 'Balance');
    assert.equal(list[config.index], asset);
    assert.equal(config.decimals, 7);
    assert(cash.authorized && cash.amount > 0n);
    return { asset, config, data, cash: cash.amount };
  };
  return JSON.parse(
    stringify({
      pool,
      ledger: entries.result.latestLedger,
      wasm: inst.executable.wasmHash.toString(),
      config,
      X: reserve('x', xlm),
      U: reserve('u', usdc),
      fee_ledger: stats.result.latestLedger,
      fee_stroops: stats.result.inclusionFee.p50,
    }),
  );
}
export async function readPool() {
  const net = await get('getNetwork');
  assert.equal(net.result.passphrase, Networks.PUBLIC);
  const [entries, stats] = await Promise.all([
    get('getLedgerEntries', { keys: Object.values(fields) }),
    get('getFeeStats'),
  ]);
  const raw = { net, entries, stats };
  return { ...raw, decoded: unpack(raw) };
}
if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  if (process.argv.length === 2) console.log(stringify((await readPool()).decoded));
  for (const f of process.argv.slice(2)) {
    const { rpc } = JSON.parse(readFileSync(f, 'utf8'));
    assert.deepEqual(unpack(rpc), rpc.decoded);
    console.log('Reproduced public reserve and fee inputs at L' + rpc.decoded.ledger);
  }
}
