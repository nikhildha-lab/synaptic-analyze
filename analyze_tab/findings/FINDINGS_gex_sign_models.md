# Classic vs Participant Gamma Sign: Which One Tells Big-Range Days? (6 Dec 2026)

**Verdict: NEITHER PASSES. Classic stays the headline sign on the Options page (it is the only one with a long tested record), but since 2023 its range effect on Nifty is flat.**

## Setup
- Data: daily end-of-day option chains (`data/options/chain_NIFTY.csv`, `chain_BANKNIFTY.csv`) and NSE participant OI (`nse_participant_oi_2023_2026.csv`), 3 Jan 2023 – 6 Nov 2026, 945 days per index.
- Same option filter and IV method as the tested evening GEX (`experiments/scout/2026-11-24/gex_india.py`). Call and put gamma kept apart, in rupees per 1 % move.
- Classic = call gamma − put gamma (dealers long calls, short puts). Participant = FII + Pro net share of index calls × call gamma + the same for puts (NSE gives all index options together).
- Test: day d's reading (known at the close) vs day d+1's high-low range. Negative vs positive, all days, inside trailing-10-day-range terciles, by year. No lookahead.
- Frozen pass rule: ratio (negative / positive) ≥ 1.10 on all days, > 1.0 in 2 of 3 terciles, 60+ days on each side, for both indices.
- Code: `experiments/gex_participant_2026_12_06/test.py`, result `result.json`.

## Results
| Index | Model | Range Ratio (Neg / Pos) | Negative Days | Terciles > 1 | Pass |
|---|---|---|---|---|---|
| Nifty | Classic | 0.99 | 204 of 945 | 2 of 3 (1.01, 1.02, 0.98) | No (ratio) |
| Nifty | Participant | 1.22 | 52 of 945 | 2 of 3 (1.11, 1.56, 0.96) | No (too few days) |
| Bank Nifty | Classic | 0.89 | 121 of 945 | 0 of 3 | No |
| Bank Nifty | Participant | 1.34 | 58 of 945 | 2 of 3 (0.99, 1.16, 1.32) | No (too few days) |

## What it means
- The classic sign's Nifty range effect (1.22x over 2014–2026) has faded since 2023: 0.99x on the last 945 days. OG01 (the ORB on negative days) is a separate tested trade and keeps its own record.
- The participant sign looks promising but calls negative gamma on only 5–6 % of days and on none in 2026, so there are too few cases to trust.
- Revisit when 60+ negative participant days exist, or test per-index participant data if NSE ever publishes it.

## Limits
Participant OI covers all index options together, not per index or strike. Ranges are spot high-low; slippage and costs are not involved (no trades).
Research only, not advice.
