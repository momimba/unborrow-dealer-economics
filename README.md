# Unborrow Dealer Economics

XLM collateral and USDC repayment on Stellar Mainnet, 29-30 December 2026

**Can a borrower pay less than the cost of staged repayment while a dealer earns a profit?**

Matching the cost of staged repayment would have left the dealer with a loss in all 60 direct Classic comparisons. With an opening premium of 5 basis points, the [timing test](REPORT.md#can-both-sides-benefit) found simultaneous borrower savings and net dealer profit in **0/234 synchronized scenarios**.

The study covers six debt sizes across ten irregular market snapshots. AXIS covers the last five snapshots. The scenarios reuse these observations. We collected public quotes without connecting a wallet or submitting a transaction. Indicative quotes establish neither execution nor borrower demand.

[Read the six-page PDF](output/pdf/unborrow-dealer-economics.pdf), [compare the results](REPORT.md) or [review the method](METHOD.md). Page 3 of the PDF separates the borrower’s premium from the dealer’s profit. Page 5 covers AXIS.

![Soroswap quotes required more XLM than Classic at the median for all six USDC debt sizes.](charts/route_cost.png)

## Verify the extracted archive offline

From the directory containing [verify.py](verify.py), run this command with Python 3.10 or later.

```sh
python3 -B verify.py
```

The check needs only the Python standard library. It verifies the [frozen inventory](checks/frozen.json), checks the package manifest, runs both test suites, rebuilds all 23 CSVs in a temporary directory, compares them byte for byte and checks the [saved replay log](checks/replay.json). It leaves the packaged files intact. The verifier checks internal consistency. It cannot certify a price, future liquidity or document provenance.

For a separate working copy of the results, use `python3 -B src/build.py --output /tmp/unborrow-replay`. To inspect specific windows, add `--windows w01 w02` together with a separate output directory. The frozen inventory covers 428 raw files, all 23 CSVs, 15 source files, the model assumptions and two existing check records. [The manifest](SHA256SUMS) also covers the report, figures, documentation and verification wrapper. The standalone command `python3 -B src/check.py` reproduces the check log.

The original w01 to w05 collection is frozen. [Original hashes](checks/original.json) cover 144 source files and the original 14 CSVs. The check verifies every source and replays those five windows independently. Use `python3 -B src/build.py --windows w01 w02 w03 w04 w05 --output /tmp/original-dealer-study` to recreate the pre-AXIS tables. The current [check log](checks/replay.json) also separates the number of times Curve was enabled from its actual appearances on selected paths.

## Optional document rendering

The PDF and charts are ready to read. Recreating the design locally requires [rendering dependencies](requirements.txt) and Poppler’s `pdftoppm`. The two published design references were Unborrow Guard Research and Unborrow RWA Exit Feasibility. The PDF embeds document subsets of Overused Grotesk Regular and Medium by Bao Nguyen (RandomMaerks) and LT Superior Mono Regular by LyonsType under the SIL Open Font License 1.1. LT Superior Mono is a Reserved Font Name. The ZIP contains no standalone fonts.

In a working copy, supply a local font directory containing the three original WOFF2 files named in [the font helper](src/prepare_fonts.py). The helper prepares local TrueType outlines in `tmp/`. The report generator reads the packaged CSVs. The data verifier needs none of these rendering tools.

```sh
python3 -B src/prepare_fonts.py /path/to/local/fonts
python3 -B src/report.py
python3 -B src/notes.py
python3 -B src/package.py
```

The package script checks the PDF, charts, links and frozen evidence, then updates the manifest in the working copy and writes a sibling ZIP. Keep the original ZIP when rebuilding. Different rendering dependencies can change the document bytes.

To re-decode the frozen public pool entries, use Node.js 22.18+ and `@stellar/stellar-sdk` 17.5.0, installed here or in a sibling `unborrow-release` directory. This check also runs offline when passed filenames.

```sh
node src/pool.mjs raw/w*/context.json
```

## File map

| File | One row per | Use |
|---|---|---|
| [Summary](data/summary.csv) | Debt size | Medians of paired observations. Columns ending in n are counts. |
| [Same debt](data/exact_out.csv) | Window and size | XLM for the same nominal USDC debt by scope, path overlap and common price benchmarks. |
| [Fixed XLM sales](data/exact_in.csv) | Window, size, input policy and scope | Identical payouts across venues. FIXED also holds across dates. PLUS5 locks a new payout each window. Blank initial-book comparisons do not apply to Soroswap or FIXED. |
| [Dealer thresholds](data/dealer.csv) | Window, size and scope | Separately quoted gross targets, funding, rebalancing, minimum XLM payout and the Classic staging ceiling on the same book. |
| [Classic pool control](data/classic_control.csv) | Window and size | Same depth for both sides. Compare bids only with the verified pool plus bids, including an optional two-operation dealer hedge. |
| [Best and direct Classic paths](data/classic_routes.csv) | Exact amount and direction | Separate the actual best Horizon quote from the direct alternative in the same response. Includes a sensitivity for indirect GROSS winners. |
| [Inventory](data/inventory.csv) | Window and size | Spread and depth costs, required price improvement and an illustrative matching scenario. A blank threshold means the assumed opposing flow would be insufficient even at 100%. |
| [Timing checks](data/robustness.csv) | Size and sample | All windows and a second pass keeping starts at least 90 minutes apart. Blank stable medians have no qualifying pairs. |
| [Delayed hedge](data/delay.csv) | Window, size and time lag | Independent stress calculation using archived Classic bids. Both the dealer hedge and the staged second sale move to the same later book. These rows are modeled prices. |
| [Staged repayments](data/staging.csv) | Window, size and sample | Two withdrawals on one book, health checks, total burden and share rounding. OUT is the debt-only observation. GROSS is the comparison used for dealer break-even. |
| [Same-ledger first leg](data/first_leg.csv) | Window and size from w10 | Check the model against a direct half-size quote and allow one separate indirect leg for either party if present. |
| [Sensitivity](data/scenarios.csv) | Window, size and scenario | Frozen Classic medians are built from these full-precision cases. The dealer margin target and the borrower premium are separate measures. |
| [Split strategy](data/split.csv) | Window and size | Matched half-size observation. Both sides can choose Classic alone or use separate Classic and Soroban markets. |
| [Quote details](data/quotes.csv) | Observation and scope | Full prices, user-facing route labels, quote times, source links and evidence files. |
| [Alignment](data/audit.csv) | Quote triplet | Horizon before / middle / after values, chosen book, timing, ledger, pathway and discrepancies. |
| [Market windows](data/windows.csv) | Window | UTC bounds, ledgers, utilization, fee data and rate proxies. |
| [AXIS summary](data/axis_summary.csv) | Size | Matched medians, usable and missing routes by scope, and coverage of the target. |
| [AXIS windows](data/axis_windows.csv) | Joint window | Actual time spacing, same-ledger checks, low and high backed bids, medians, service problems and overlap between small controls. |
| [AXIS comparison](data/axis_comparison.csv) | Window and size | Side-by-side fixed-output quotes, direct and routed status, reference venues, times and ledgers. Unsampled windows have no AXIS values. |
| [AXIS requests](data/axis_quotes.csv) | Quote request | Strict-receive, fixed XLM, gross, half-size and control quotes with exact units, status, two fee cases and raw links. |
| [AXIS book](data/axis_depth.csv) | Depth request | Best prices, spreads, backed XLM and USDC by side, book limits and time checks. |
| [AXIS levels](data/axis_levels.csv) | Returned price level | XLM quantities, values and cumulative USDC for each side. Levels may recur across observations. |
| [AXIS controls](data/axis_controls.csv) | Small request | The 10 and 25 USDC controls with overlap of the order IDs in the selected single-hop paths, including possible spares. |

CSV uses UTF-8, comma separators, decimal points and UTC timestamps. The unqualified ledger column describes Horizon. Soroswap does not display a ledger. The window table identifies RPC ledgers separately. Original source files are under `raw/wNN`. Each `.json.gz` holds one plan, three public Horizon path/book reads and two UI observations. From w06 the matching `raw/axis/wNN` files store the identical plan plus AXIS responses and their own ledgers. Use `gzip -dc raw/axis/w06/500-OUT.json.gz | python3 -m json.tool` to inspect one. `raw/fixed_payouts.json` holds the reference amounts. `assumptions.json` defines expense cases. The base settings are tied to captured GROSS amounts and should remain fixed for this replay.

## Collection boundary

The study ends at w10 on 30 December 2026 at 09:31:55.044 UTC. No prices were added after the cutoff. The original acquisition programs and form under `src/` document how the evidence was collected. They are separate from the offline verifier. The direct Soroswap API required a key. The saved observations came from two unauthenticated public form settings. The public AXIS REST requests and Horizon reads used no wallet or signature.

## License and attribution

The [Apache License, Version 2.0](LICENSE) covers the original research, figures, code and arrangement of data. See [NOTICE](NOTICE) for the scope of the license and attribution of market data, project materials and embedded fonts. Third-party materials retain their own terms.
