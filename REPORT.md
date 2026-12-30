# Unborrow dealer economics on Stellar Mainnet

**29 Dec 08:50 to 30 Dec 09:31 UTC, 2026**

We compared XLM sales for six USDC debt sizes across 10 market snapshots.

**A dealer matching the borrower’s staged cost on direct Classic liquidity would lose money in 60/60 cases.** By size, the median premium for breaking even was 1.50 to 2.46 basis points (bp) of debt. A 5 bp dealer margin required a borrower premium of 6.51 to 7.47 bp. Atomic settlement clears the loan. The dealer still has to sell the XLM.

## Who pays and who earns

**Borrower premium** measures the extra all-in XLM cost relative to staged self-repayment. It includes share rounding and the borrower’s Guard charge. We value the difference at the Classic midpoint and express it in bp of the debt. **Dealer profit** measures USDC proceeds from selling the payout after deducting the debt, funding, incremental rebalancing and hedge fees. The dealer receives no Guard fee.

On a **1,000 USDC** debt a hypothetical 5 bp premium costs the borrower **0.50 USDC** in extra collateral value. With unchanged prices the dealer’s median [modeled profit](data/scenarios.csv) is **0.345 USDC** (3.45 bp). Matching staged cost gives a median loss of 0.154 USDC.

## Can both sides benefit?

**Borrower savings and dealer profit coincided in 0/234 synchronized scenarios.** At a fixed payout with a 5 bp opening premium, the model showed savings over staged repayment in 9 cases and net dealer profit in 212. The [timing test](data/delay.csv) priced the dealer’s hedge and the borrower’s second sale on the same Classic order book. Of 240 scenarios across the same 10 snapshots, 6 fell outside the [15-second timing tolerance](METHOD.md#a-common-clock-for-two-hypothetical-strategies).

## Buying a fixed USDC amount

[Horizon strict-receive](https://developers.stellar.org/docs/data/apis/horizon/api-reference/list-strict-receive-payment-paths) required less XLM than [Soroswap Buy](https://app.soroswap.finance/) (EXACT_OUT, Soroban-only) in 59/60 cases. Classic stayed cheaper at all three [surrounding reads](data/robustness.csv) in 59/60 cases. Soroswap selected [SDEX](https://docs.soroswap.finance/api/sdex) in 47/60 all-routes quotes. These share Classic liquidity.

| Debt (USDC) | Classic XLM | Soroban-only XLM | All-routes XLM | All via SDEX | Classic vs bid (bp) |
|---:|---:|---:|---:|---:|---:|
| 50 | 457.53 | 457.90 | 457.84 | 6/10 | 1.56 |
| 100 | 915.01 | 915.87 | 915.72 | 5/10 | 0.94 |
| 500 | 4,580.60 | 4,584.76 | 4,584.75 | 7/10 | 4.56 |
| 1,000 | 9,161.28 | 9,174.72 | 9,170.40 | 9/10 | 4.39 |
| 5,000 | 45,829.11 | 46,009.38 | 45,874.94 | 10/10 | 8.36 |
| 10,000 | 91,724.65 | 92,328.57 | 91,815.79 | 10/10 | 18.41 |

[Medians by debt](data/exact_out.csv). Bid shortfall compares the effective rate to the best direct bid. Realized slippage is unknown. With stable Horizon quotes, Soroswap via SDEX cost a median 10.00 bp more XLM in 28 cases. We count the [fee](https://docs.soroswap.finance/api/fees) once, within the quote.

![Extra XLM cost relative to Classic](charts/route_cost.png)

## Dealer payout versus two equal repayments

Both sides use the same direct [Classic depth](data/classic_control.csv) without replenishment. We verified pool reserves in 42/60 cases and used bids alone elsewhere. This comparison prices debt plus dealer costs on a separate observation, so its XLM amounts can differ from the debt-only table. The cap preserves the borrower’s staged cost after Guard fees. The minimum covers debt, funding, rebalancing and network fees. Net amounts freeze that market at parity and at a 5 bp borrower premium.

| Debt (USDC) | Staged total XLM | Payout cap XLM | Minimum XLM | Premium (bp) | Net at cap (USDC) | Net at +5 bp (USDC) |
|---:|---:|---:|---:|---:|---:|---:|
| 50 | 457.531 | 457.481 | 457.593 | 2.46 | -0.012 | +0.013 |
| 100 | 915.018 | 914.968 | 915.149 | 1.98 | -0.020 | +0.030 |
| 500 | 4,580.158 | 4,580.108 | 4,580.835 | 1.60 | -0.080 | +0.170 |
| 1,000 | 9,157.701 | 9,157.651 | 9,159.054 | 1.54 | -0.154 | +0.345 |
| 5,000 | 45,829.115 | 45,829.064 | 45,835.912 | 1.50 | -0.751 | +1.745 |
| 10,000 | 91,724.402 | 91,724.352 | 91,738.157 | 1.50 | -1.497 | +3.477 |

At 1,000 USDC, median [funding and rebalancing costs](data/inventory.csv) were 0.0492 and 0.1000 USDC. A 10 bp adverse move raised the [break-even premium](data/scenarios.csv) from 1.54 to 11.57 bp.

The [gross-target quotes](data/dealer.csv) met the direct cap in 0/60 Soroban-only and 0/60 all-routes cases. [Indirect Classic paths](data/classic_routes.csv) met it in 1/60. Borrowers may also access those paths. Two successive indirect fills remain unverified.

The model reproduced 6/6 [first sales](data/first_leg.csv) on the same ledger within 0.000001 XLM. Horizon showed no separate indirect option in this subset.

## Selling a fixed XLM payout

[Horizon strict-send](https://developers.stellar.org/docs/data/apis/horizon/api-reference/list-strict-send-payment-paths) and Soroswap Sell (EXACT_IN) used identical inputs. [FIXED](data/exact_in.csv) holds the opening XLM payout. PLUS5 resets each window, targeting a 5 bp premium (median 5.01 bp, observed range 0.12 to 6.95 bp at pricing). After a median 6.6 seconds, 55/60 best Classic quotes and 54/60 direct alternatives showed a modeled profit. The corresponding counts were 0/60 for Soroban-only and 5/60 for all-routes. This interval measures quote collection. Settlement time and realized returns are unknown.

![Classic margins at pricing and at requote](charts/dealer_margin.png)

## AXIS as a separate benchmark

[AXIS strict-receive](https://axis.markets/docs/developers/api/rest/) began after the first 5 windows. In 5 [joint windows](data/axis_windows.csv), 30/30 [comparisons](data/axis_comparison.csv) passed timing checks. Maximum matched gap was 1.82 s. 18 shared the Horizon ledger. Both AXIS modes returned “unfeasible” for all 30 matched repayments. At 50 USDC, backed bids covered a median 91.5% of the target, leaving a 4.23 USDC gap.

Median [backed bids](data/axis_depth.csv) totaled 425.34 XLM or 45.77 USDC. Median spread was 100.00 bp versus 10.89 bp on Classic. AXIS quoted 5/5 direct requests for 10 USDC and 5/5 routed requests for 25 USDC. At 25 USDC the median XLM cost difference versus Classic was +92.1 bp. These smaller requests do not establish full-size capacity.

Consecutive 10 USDC [controls](data/axis_controls.csv) shared the same order IDs in 4/4 comparisons. These may include spares. Repeated quotes cannot establish replenishment.

[AXIS fees](https://axis.markets/docs/learn/fees/) are zero for trading and settlement. Published network examples of 0.003 XLM for one order or 0.014 for eight exclude transaction size. [Full-size routes](data/axis_quotes.csv) were also missing for the 30 gross targets, 30 fixed sales and 30 PLUS5 sales. Missing payout and profit values stay blank.

[Curve](https://docs.soroswap.finance/aggregator/supported-amms) was enabled in both Soroswap settings. It appeared in 0/540 displayed routes. We add no separate Curve liquidity.

## Assumptions

Six hours of funding at 7.01 to 7.54% APR from the [Blend curve](https://github.com/blend-capital/blend-contracts-v2/blob/c19abee5b9be4f49e0cda9057e87d343e5dcc095/pool/src/pool/interest.rs), 1 bp inventory cost, zero transfer and Unborrow fees. Guard uses a Testnet proxy of 0.0502973 XLM. Staging models five transactions at initial health 1.50 with a 0.0059646 XLM fee proxy plus two swap charges. The model uses 0.0000100 XLM per Classic operation, two operations for SDEX via Soroswap and 0.0100200 XLM per Soroban hedge including estimated resources. [Methods and fee inputs](METHOD.md).

## Limits

**The 60 comparisons share ten irregular snapshots.** Sizes within each snapshot depend on the same market. A 12.6-hour gap separates snapshots eight and nine. The largest timing gap for nominal Classic and Soroswap quotes was 2.51 seconds. AXIS covers only the last five windows. Treat all results as descriptive. They cannot establish a future win rate or how much borrowers would pay.

The [Soroswap API](https://docs.soroswap.finance/) requires a key. The public form worked without one, omitted Comet and displayed no ledger time. Quotes can be stale. Actual funding, overhead and live position health are unknown. **Indicative quotes establish neither execution nor demand.**

Run `python3 -B verify.py` from the extracted [study folder](README.md) to check the original evidence and reproduce the CSVs offline.
