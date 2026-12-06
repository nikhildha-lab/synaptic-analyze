# FINDINGS — GEX (Gamma Exposure) Regime + Walls on Nifty / Bank Nifty — 24 Nov 2026

**Verdict: DOES NOT PASS — no tradable edge. Nifty negative-GEX days do have ~22 % bigger ranges (partly holds even inside volatility groups), but Bank Nifty shows the opposite, and both trade rules (breakout on negative days, wall fade on positive days) lose on both indices.**

## Setup
- Source: Jesse Rogers (Casper Trading), "Once You Understand GEX, Trading Becomes EASY" https://www.youtube.com/watch?v=-WAWVvlKbiI (full transcript read). Claims (NQ): negative-GEX days move ~40 % more high-to-low; on negative days breakouts work and walls break; on positive days walls hold, reversals work and fade within 30-60 min. Nikhil 24 Nov 2026: "yes please test if we have data". US chains only from 14 Nov 2026 -> India tested.
- GEX each evening from MASTER_BACKTESTER/data/options/chain_<SYM>.csv (daily end-of-day chains Nov 2007 -> Nov 2026): options 1-90 days, strikes +-15 %, OI > 0; Black-Scholes IV (r 6.5 %) and gamma; GEX = sum(sign x gamma x OI x S^2 x 1 %), calls +, puts - (public GEX-report convention). Gamma Flip = zero crossing nearest spot; Call / Put Wall = largest call / put gamma x OI strike. Used only the next day. Nifty 4,622 days of levels.
- Test A: next-day high-low range, negative vs positive GEX, Jul 2014 -> Nov 2026 daily, also within volatility terciles (trailing 10-day range).
- Test B (5-minute spot, Aug 2021 -> Nov 2026, costs 0.05 % per side): B1 opening-range breakout (09:15-09:30, stop other side, exit 15:25; alt 30-min range); B2 wall fade on positive days (rejection bar at the Call / Put Wall 09:30-14:30, stop beyond the day's extreme, target 1.5 R (alt 1 R / 2 R), 60-min time stop). Each rule also run on the opposite regime and on all days. Random-entry test 200 runs.
- Code: experiments/scout/2026-11-24/gex_india.py; out/gex_NIFTY.csv, gex_BANKNIFTY.csv, gex_testA.csv, gex_testB.csv, gex_testB_trades.csv.

## Test A - Does negative GEX mean a bigger day?
| Index | Group | Neg days | Pos days | Range neg % | Range pos % | Neg / Pos |
|---|---|---|---|---|---|---|
| Nifty | all | 793 | 2,224 | 1.25 | 1.03 | **1.22** |
| Nifty | calm tercile | 279 | 727 | 0.82 | 0.79 | 1.04 |
| Nifty | normal tercile | 223 | 782 | 1.07 | 1.01 | 1.07 |
| Nifty | volatile tercile | 291 | 715 | 1.80 | 1.29 | 1.40 |
| Nifty | years with ratio > 1 | | | | | 9 / 13 |
| Bank Nifty | all | 442 | 2,575 | 1.36 | 1.54 | **0.89** |
| Bank Nifty | calm / normal / volatile | | | | | 0.99 / 0.93 / 1.02 |
| Bank Nifty | years with ratio > 1 | | | | | 2 / 13 |
Nifty partly agrees with his claim (strongest when the market is already volatile, small when calm); Bank Nifty does not.

## Test B - Trades (MAIN settings)
| Index | Rule | Regime | Trades | PF | PF before costs | Win % | Random 95th |
|---|---|---|---|---|---|---|---|
| Nifty | ORB | Negative | 239 | 0.79 | 1.32 | 43 | 0.87 |
| Nifty | ORB | Positive | 1,032 | 0.67 | 1.10 | 39 | 0.82 |
| Nifty | Wall Fade | Positive | 476 | 0.25 | 0.85 | 26 | 0.41 |
| Nifty | Wall Fade | Negative | 116 | 0.22 | 0.74 | 28 | 0.42 |
| Bank Nifty | ORB | Negative | 135 | 0.50 | 0.79 | 38 | 0.71 |
| Bank Nifty | ORB | Positive | 1,124 | 0.72 | 1.08 | 40 | 0.90 |
| Bank Nifty | Wall Fade | Positive | 539 | 0.40 | 0.98 | 35 | 0.56 |
| Bank Nifty | Wall Fade | Negative | 75 | 0.41 | 1.09 | 36 | 0.63 |
Every cell FAILS (1/10 checks), none beats random entries, 0-1 positive years out of 6, neighbours the same.

## Why It Fails
- On Nifty the regime idea points the right way (breakouts do better on negative days: 1.32 vs 1.10 before costs) but the gain is far too small to pay costs; on Bank Nifty it points the wrong way.
- Walls rarely act as clean turning points: the fade loses even before costs on Nifty.
- India's option market differs from the US: much of the open interest is written by prop / FII sellers and bought by retail, so the "dealers long calls, short puts" sign may be wrong here; daily end-of-day OI also misses the intraday (0DTE) flow he watches.

## Limitations
- End-of-day chains only (no intraday GEX, no 0DTE); our sign convention; spot used for futures; his discretionary order-flow trigger (absorption, trapped traders) is not modelled - this tests GEX as a regime / level filter only.

## What Would Revisit It
- Intraday option OI (Dhan 1-minute chains exist for Oct 2024 -> Oct 2026 at 13 strikes) to build intraday GEX; or US SPX / NDX chains once 1+ year has been recorded (from Nov 2027).

---
## Add-On 24 Nov 2026 - Intraday GEX From The Dhan 1-Minute Option Data (Nikhil: "experiment this")
**Verdict: DOES NOT PASS as a trade rule (12 of 12 cells FAIL). One real descriptive finding: on Bank Nifty, a negative GEX reading at 09:30 comes before a ~31 % bigger rest-of-day range (all 3 years, all 3 volatility groups). Nifty: only ~5 %.**
- Data: Dhan 1-minute CE / PE at the 13 strikes around the money, nearest expiry (Nifty weekly, Bank Nifty monthly), OI + IV every minute, 15 Oct 2024 -> 14 Oct 2026 (Nifty 169k minutes kept). Cleaning per docs/kairos/dhan-1m-options-notes.md (duplicates, special sessions, minutes with missing strikes, 0 < IV < 100 %). Expiry days from Researcher B's straddle rule. GEX each minute = sum(sign x gamma x OI x S^2 x 1 %), calls +, puts -; live Call / Put Walls each minute. Nifty GEX was negative 32 % of minutes.
- Code: experiments/scout/2026-11-24/gex_intraday.py; out/gexi_*.csv.

### Range After 09:30 (negative vs positive GEX at 09:29)
| Index | Group | Neg days | Pos days | Range neg % | Range pos % | Neg / Pos |
|---|---|---|---|---|---|---|
| Nifty | all | 141 | 305 | 0.91 | 0.86 | 1.05 |
| Nifty | calm / normal / volatile prior range | | | | | 0.93 / 1.10 / 1.25 |
| Nifty | expiry / non-expiry days | | | | | 0.88 / 1.10 |
| Nifty | 2024 / 2025 / 2026 | | | | | 1.09 / 0.95 / 1.17 |
| Bank Nifty | all | 163 | 273 | 1.20 | 0.92 | **1.31** |
| Bank Nifty | calm / normal / volatile prior range | | | | | 1.21 / 1.10 / 1.32 |
| Bank Nifty | 2024 / 2025 / 2026 | | | | | 1.28 / 1.13 / 1.49 |
Bank Nifty agrees with the video's claim in every slice; with the end-of-day chains it did not (0.89) - the live, near-the-money reading is what carries the information.

### Trades (same rules as above; walls now live)
| Index | Rule | Regime | Trades | PF | Before costs | Random 95th |
|---|---|---|---|---|---|---|
| Nifty | ORB | Negative | 140 | 0.55 | 0.93 | 0.81 |
| Nifty | ORB | Positive | 305 | 0.61 | 1.01 | 0.72 |
| Nifty | Live Wall Fade | Positive | 271 | 0.31 | 0.97 | 0.33 |
| Bank Nifty | ORB | Negative | 160 | 0.52 | 0.76 | 0.83 |
| Bank Nifty | ORB | Positive | 266 | 0.70 | 1.17 | 0.87 |
| Bank Nifty | Live Wall Fade | Positive | 156 | 0.35 | 0.95 | 0.47 |
All cells 1/10 checks, 0/3 positive years. Breakouts do NOT do better on negative-GEX days here (the opposite on Bank Nifty), and fading the live walls loses before costs.

### What It Is Good For
- Not a direction signal. Possibly a VOLATILITY filter: Bank Nifty negative-GEX mornings are bigger days. Natural next test (Researcher B options lane): sell the 09:30 Bank Nifty straddle only on positive-GEX mornings vs every morning - frozen rule, 1-minute chains.
- Only 2 years and the nearest expiry at 13 strikes; Nifty's weekly 0DTE gamma dominates on expiry days, which may hide the effect there.

### US Part (SPX / NDX)
- Not testable before ~Nov 2027 (US chains recorded from 14 Nov 2026). Queued as "QUEUED (more data)" in the research queue with the same frozen rules.
