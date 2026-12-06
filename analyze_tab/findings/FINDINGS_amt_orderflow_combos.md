# FINDINGS - AMT x Order-Flow combinations on crypto majors (2026-11-21)

**Verdict: 0 of 66 combinations pass on BTC / ETH / SOL (UTC-day sessions, 15 / 30 / 60 min). Research only.**

## Setup
- Data: Binance USD-M aggTrades as 5-min footprint (Backtrader_App app/ofhistory.py), 2025-11-12 to 2026-11-19 (374 sessions a coin). Footprint is not in data/clean.
- Footprint bars (Binance aggTrades) at 15, 30 and 60 min, UTC-day sessions; entry next bar open (trapped: one bar later); stop beyond the signal bar by one row, at least half the median bar range; fades target yesterday's POC (else 2R), 80 % rule targets the other value edge, continuation 2R; time stop 8 bars, flat at session end; stop wins ties; 14 bp round trip (variant wm: maker / taker fees, 1 x ATR stop, limit entry); one open trade per combination; 70/30 split, 2x cost, best 3 out, quarters, Benjamini-Hochberg q < 0.10 over all 66 tests.
- Split date 2026-07-31. Code: Backtrader_App/app/amtflow.py. Patterns: app/ofpatterns.py detect() (the live chart's detector). Rules fixed before results.

## Results

Gross PF = before costs. Without AMT = the same patterns and exits with no auction filter (gross PF / trades).

| Combo | TF | Trades | Win % | PF | Gross PF | Cost per trade (R) | First 70 % | Last 30 % | 2x Cost | Best 3 Out | Qtrs + | q | Without AMT gross PF / trades | Verdict |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| C1 Responsive Fade At The Value Edge | 15m | 1913 | 31 | 0.41 | 0.99 | 0.52 | 0.43 (1292) | 0.38 (621) | 0.2 | 0.4 | 0/5 | 1.0 | 0.98 / 18830 | DOES NOT PASS |
| C2 Failed Acceptance Back Into Value | 15m | 443 | 31 | 0.5 | 1.17 | 0.53 | 0.51 (347) | 0.46 (96) | 0.25 | 0.41 | 0/5 | 1.0 | 0.98 / 18830 | DOES NOT PASS |
| C3 Initiative Break Of Value With Stacked Imbalances | 15m | 435 | 34 | 0.48 | 1.03 | 0.34 | 0.55 (306) | 0.36 (129) | 0.25 | 0.46 | 0/5 | 1.0 | 1.02 / 3146 | DOES NOT PASS |
| C4 IB Range Extension With Stacked Imbalances | 15m | 672 | 34 | 0.47 | 1.06 | 0.37 | 0.55 (473) | 0.34 (199) | 0.23 | 0.46 | 0/5 | 1.0 | 1.02 / 3146 | DOES NOT PASS |
| C5 Absorption At The IB Edge | 15m | 204 | 37 | 0.56 | 1.19 | 0.44 | 0.63 (137) | 0.43 (67) | 0.27 | 0.48 | 0/5 | 1.0 | 1.06 / 1034 | DOES NOT PASS |
| C6 Trapped Traders At The Value Edge | 15m | 2876 | 30 | 0.42 | 0.98 | 0.51 | 0.43 (1968) | 0.38 (908) | 0.2 | 0.41 | 0/5 | 1.0 | 0.96 / 14340 | DOES NOT PASS |
| C7 Delta Divergence At The Value Edge | 15m | 386 | 30 | 0.47 | 1.26 | 0.7 | 0.57 (252) | 0.3 (134) | 0.22 | 0.41 | 0/5 | 1.0 | 1.04 / 2977 | DOES NOT PASS |
| C8 Fade The Bracket Edge In Multi-Day Balance | 15m | 989 | 28 | 0.38 | 0.89 | 0.59 | 0.43 (660) | 0.29 (329) | 0.19 | 0.36 | 0/5 | 1.0 | 1.0 / 12298 | DOES NOT PASS |
| C9 Stacked Imbalances With The Multi-Day Value Trend | 15m | 459 | 33 | 0.45 | 0.98 | 0.4 | 0.46 (337) | 0.42 (122) | 0.22 | 0.43 | 0/5 | 1.0 | 1.02 / 3146 | DOES NOT PASS |
| C10 80 % Rule With Order-Flow Confirmation | 15m | 792 | 27 | 0.44 | 1.03 | 0.58 | 0.47 (592) | 0.34 (200) | 0.22 | 0.39 | 0/5 | 1.0 | 0.97 / 19796 | DOES NOT PASS |
| C11 Trend-Day Stacked Imbalance | 15m | 84 | 39 | 0.59 | 1.25 | 0.4 | 0.79 (63) | 0.25 (21) | 0.3 | 0.49 | 0/5 | 1.0 | 1.02 / 3146 | DOES NOT PASS |
| C1 Responsive Fade At The Value Edge | 30m | 1306 | 32 | 0.42 | 0.84 | 0.41 | 0.42 (874) | 0.41 (432) | 0.22 | 0.4 | 0/5 | 1.0 | 0.97 / 10418 | DOES NOT PASS |
| C2 Failed Acceptance Back Into Value | 30m | 251 | 35 | 0.51 | 1.0 | 0.39 | 0.51 (188) | 0.53 (63) | 0.28 | 0.43 | 0/5 | 1.0 | 0.97 / 10418 | DOES NOT PASS |
| C3 Initiative Break Of Value With Stacked Imbalances | 30m | 237 | 32 | 0.5 | 0.85 | 0.23 | 0.59 (164) | 0.36 (73) | 0.3 | 0.46 | 0/5 | 1.0 | 0.93 / 1270 | DOES NOT PASS |
| C4 IB Range Extension With Stacked Imbalances | 30m | 358 | 35 | 0.56 | 1.02 | 0.27 | 0.6 (254) | 0.48 (104) | 0.32 | 0.53 | 0/5 | 1.0 | 0.93 / 1270 | DOES NOT PASS |
| C5 Absorption At The IB Edge | 30m | 120 | 42 | 0.63 | 1.17 | 0.34 | 0.54 (85) | 0.92 (35) | 0.35 | 0.56 | 2/5 | 1.0 | 1.19 / 467 | DOES NOT PASS |
| C6 Trapped Traders At The Value Edge | 30m | 1580 | 31 | 0.42 | 0.85 | 0.42 | 0.43 (1035) | 0.39 (545) | 0.22 | 0.4 | 0/5 | 1.0 | 0.94 / 6573 | DOES NOT PASS |
| C7 Delta Divergence At The Value Edge | 30m | 209 | 31 | 0.46 | 0.99 | 0.52 | 0.43 (145) | 0.56 (64) | 0.24 | 0.39 | 1/5 | 1.0 | 0.97 / 1386 | DOES NOT PASS |
| C8 Fade The Bracket Edge In Multi-Day Balance | 30m | 837 | 28 | 0.41 | 0.79 | 0.44 | 0.45 (549) | 0.35 (288) | 0.23 | 0.39 | 0/5 | 1.0 | 0.99 / 7808 | DOES NOT PASS |
| C9 Stacked Imbalances With The Multi-Day Value Trend | 30m | 180 | 31 | 0.44 | 0.79 | 0.28 | 0.35 (127) | 0.65 (53) | 0.26 | 0.39 | 0/5 | 1.0 | 0.93 / 1270 | DOES NOT PASS |
| C10 80 % Rule With Order-Flow Confirmation | 30m | 339 | 29 | 0.43 | 0.86 | 0.42 | 0.43 (250) | 0.43 (89) | 0.23 | 0.37 | 0/5 | 1.0 | 0.97 / 10924 | DOES NOT PASS |
| C11 Trend-Day Stacked Imbalance | 30m | 25 | 36 | 0.8 | 1.3 | 0.22 | 0.96 (22) | 0.0 (3) | 0.5 | 0.39 | 2/5 | 1.0 | 0.93 / 1270 | TOO FEW TRADES |
| C1 Responsive Fade At The Value Edge | 60m | 835 | 35 | 0.56 | 0.93 | 0.3 | 0.56 (558) | 0.57 (277) | 0.35 | 0.54 | 0/5 | 1.0 | 1.0 / 5669 | DOES NOT PASS |
| C2 Failed Acceptance Back Into Value | 60m | 153 | 32 | 0.47 | 0.8 | 0.28 | 0.4 (112) | 0.71 (41) | 0.29 | 0.4 | 1/5 | 1.0 | 1.0 / 5669 | DOES NOT PASS |
| C3 Initiative Break Of Value With Stacked Imbalances | 60m | 124 | 35 | 0.65 | 0.97 | 0.18 | 0.73 (88) | 0.48 (36) | 0.44 | 0.56 | 0/5 | 1.0 | 0.87 / 488 | DOES NOT PASS |
| C4 IB Range Extension With Stacked Imbalances | 60m | 172 | 37 | 0.63 | 0.95 | 0.18 | 0.63 (117) | 0.64 (55) | 0.43 | 0.57 | 0/5 | 1.0 | 0.87 / 488 | DOES NOT PASS |
| C5 Absorption At The IB Edge | 60m | 49 | 33 | 0.56 | 0.89 | 0.26 | 0.52 (35) | 0.67 (14) | 0.35 | 0.29 | 0/5 | 1.0 | 1.33 / 192 | TOO FEW TRADES |
| C6 Trapped Traders At The Value Edge | 60m | 785 | 32 | 0.6 | 1.02 | 0.33 | 0.62 (508) | 0.56 (277) | 0.37 | 0.56 | 0/5 | 1.0 | 1.03 / 2720 | DOES NOT PASS |
| C7 Delta Divergence At The Value Edge | 60m | 92 | 29 | 0.41 | 0.75 | 0.34 | 0.41 (64) | 0.4 (28) | 0.24 | 0.3 | 0/5 | 1.0 | 0.88 / 536 | DOES NOT PASS |
| C8 Fade The Bracket Edge In Multi-Day Balance | 60m | 724 | 28 | 0.43 | 0.72 | 0.33 | 0.47 (469) | 0.35 (255) | 0.26 | 0.4 | 0/5 | 1.0 | 0.98 / 4770 | DOES NOT PASS |
| C9 Stacked Imbalances With The Multi-Day Value Trend | 60m | 76 | 38 | 0.85 | 1.23 | 0.21 | 0.72 (56) | 1.26 (20) | 0.59 | 0.72 | 3/5 | 1.0 | 0.87 / 488 | DOES NOT PASS |
| C10 80 % Rule With Order-Flow Confirmation | 60m | 155 | 34 | 0.51 | 0.91 | 0.32 | 0.58 (109) | 0.33 (46) | 0.32 | 0.43 | 0/5 | 1.0 | 0.96 / 5968 | DOES NOT PASS |
| C11 Trend-Day Stacked Imbalance | 60m | 14 | 43 | 0.87 | 1.28 | 0.17 | 1.15 (12) | 0.0 (2) | 0.6 | 0.17 | 1/5 | 1.0 | 0.87 / 488 | TOO FEW TRADES |
| C1 Responsive Fade At The Value Edge | 15m · wide stop + maker | 1817 | 39 | 0.67 | 0.96 | 0.18 | 0.68 (1216) | 0.64 (601) | 0.48 | 0.65 | 0/5 | 1.0 | 1.0 / 16391 | DOES NOT PASS |
| C2 Failed Acceptance Back Into Value | 15m · wide stop + maker | 422 | 38 | 0.71 | 1.03 | 0.18 | 0.71 (330) | 0.7 (92) | 0.51 | 0.66 | 1/5 | 1.0 | 1.0 / 16391 | DOES NOT PASS |
| C3 Initiative Break Of Value With Stacked Imbalances | 15m · wide stop + maker | 431 | 39 | 0.76 | 1.06 | 0.14 | 0.85 (304) | 0.58 (127) | 0.56 | 0.73 | 1/5 | 1.0 | 1.02 / 3066 | DOES NOT PASS |
| C4 IB Range Extension With Stacked Imbalances | 15m · wide stop + maker | 664 | 38 | 0.74 | 1.06 | 0.16 | 0.84 (468) | 0.55 (196) | 0.53 | 0.72 | 0/5 | 1.0 | 1.02 / 3066 | DOES NOT PASS |
| C5 Absorption At The IB Edge | 15m · wide stop + maker | 200 | 40 | 0.87 | 1.22 | 0.19 | 0.93 (134) | 0.76 (66) | 0.64 | 0.76 | 1/5 | 1.0 | 1.1 / 1015 | DOES NOT PASS |
| C6 Trapped Traders At The Value Edge | 15m · wide stop + maker | 2755 | 37 | 0.66 | 0.96 | 0.18 | 0.67 (1874) | 0.64 (881) | 0.47 | 0.65 | 0/5 | 1.0 | 0.97 / 13039 | DOES NOT PASS |
| C7 Delta Divergence At The Value Edge | 15m · wide stop + maker | 378 | 38 | 0.83 | 1.26 | 0.23 | 0.94 (246) | 0.65 (132) | 0.58 | 0.77 | 1/5 | 1.0 | 1.05 / 2849 | DOES NOT PASS |
| C8 Fade The Bracket Edge In Multi-Day Balance | 15m · wide stop + maker | 930 | 36 | 0.64 | 0.9 | 0.19 | 0.71 (615) | 0.51 (315) | 0.47 | 0.61 | 0/5 | 1.0 | 0.99 / 10727 | DOES NOT PASS |
| C9 Stacked Imbalances With The Multi-Day Value Trend | 15m · wide stop + maker | 454 | 37 | 0.68 | 0.96 | 0.16 | 0.65 (334) | 0.76 (120) | 0.49 | 0.65 | 0/5 | 1.0 | 1.02 / 3066 | DOES NOT PASS |
| C10 80 % Rule With Order-Flow Confirmation | 15m · wide stop + maker | 713 | 38 | 0.65 | 0.96 | 0.19 | 0.67 (531) | 0.59 (182) | 0.46 | 0.62 | 0/5 | 1.0 | 0.99 / 16811 | DOES NOT PASS |
| C11 Trend-Day Stacked Imbalance | 15m · wide stop + maker | 82 | 43 | 0.85 | 1.16 | 0.15 | 1.19 (61) | 0.31 (21) | 0.64 | 0.72 | 2/5 | 1.0 | 1.02 / 3066 | DOES NOT PASS |
| C1 Responsive Fade At The Value Edge | 30m · wide stop + maker | 1199 | 38 | 0.66 | 0.86 | 0.14 | 0.65 (794) | 0.67 (405) | 0.51 | 0.64 | 0/5 | 1.0 | 0.98 / 8749 | DOES NOT PASS |
| C2 Failed Acceptance Back Into Value | 30m · wide stop + maker | 240 | 40 | 0.67 | 0.88 | 0.13 | 0.63 (178) | 0.84 (62) | 0.52 | 0.6 | 1/5 | 1.0 | 0.98 / 8749 | DOES NOT PASS |
| C3 Initiative Break Of Value With Stacked Imbalances | 30m · wide stop + maker | 234 | 37 | 0.67 | 0.84 | 0.09 | 0.74 (162) | 0.54 (72) | 0.53 | 0.61 | 0/5 | 1.0 | 0.96 / 1241 | DOES NOT PASS |
| C4 IB Range Extension With Stacked Imbalances | 30m · wide stop + maker | 352 | 39 | 0.78 | 1.03 | 0.11 | 0.77 (250) | 0.82 (102) | 0.61 | 0.75 | 1/5 | 1.0 | 0.96 / 1241 | DOES NOT PASS |
| C5 Absorption At The IB Edge | 30m · wide stop + maker | 117 | 44 | 0.98 | 1.3 | 0.14 | 0.82 (82) | 1.54 (35) | 0.76 | 0.89 | 3/5 | 1.0 | 1.28 / 461 | DOES NOT PASS |
| C6 Trapped Traders At The Value Edge | 30m · wide stop + maker | 1502 | 37 | 0.63 | 0.84 | 0.14 | 0.62 (984) | 0.64 (518) | 0.48 | 0.61 | 0/5 | 1.0 | 0.93 / 5876 | DOES NOT PASS |
| C7 Delta Divergence At The Value Edge | 30m · wide stop + maker | 208 | 37 | 0.76 | 1.0 | 0.15 | 0.69 (144) | 0.96 (64) | 0.6 | 0.69 | 1/5 | 1.0 | 1.0 / 1338 | DOES NOT PASS |
| C8 Fade The Bracket Edge In Multi-Day Balance | 30m · wide stop + maker | 772 | 35 | 0.6 | 0.77 | 0.14 | 0.59 (504) | 0.62 (268) | 0.48 | 0.58 | 0/5 | 1.0 | 0.99 / 6655 | DOES NOT PASS |
| C9 Stacked Imbalances With The Multi-Day Value Trend | 30m · wide stop + maker | 173 | 36 | 0.64 | 0.83 | 0.11 | 0.47 (123) | 1.16 (50) | 0.5 | 0.57 | 1/5 | 1.0 | 0.96 / 1241 | DOES NOT PASS |
| C10 80 % Rule With Order-Flow Confirmation | 30m · wide stop + maker | 314 | 35 | 0.57 | 0.76 | 0.13 | 0.56 (230) | 0.62 (84) | 0.44 | 0.52 | 0/5 | 1.0 | 0.99 / 8965 | DOES NOT PASS |
| C11 Trend-Day Stacked Imbalance | 30m · wide stop + maker | 25 | 32 | 0.81 | 1.02 | 0.09 | 0.95 (22) | 0.0 (3) | 0.66 | 0.29 | 1/5 | 1.0 | 0.96 / 1241 | TOO FEW TRADES |
| C1 Responsive Fade At The Value Edge | 60m · wide stop + maker | 745 | 40 | 0.83 | 0.99 | 0.09 | 0.85 (494) | 0.79 (251) | 0.7 | 0.81 | 1/5 | 1.0 | 0.96 / 4540 | DOES NOT PASS |
| C2 Failed Acceptance Back Into Value | 60m · wide stop + maker | 145 | 39 | 0.67 | 0.82 | 0.09 | 0.62 (105) | 0.89 (40) | 0.56 | 0.59 | 1/5 | 1.0 | 0.96 / 4540 | DOES NOT PASS |
| C3 Initiative Break Of Value With Stacked Imbalances | 60m · wide stop + maker | 120 | 38 | 0.83 | 0.99 | 0.07 | 0.94 (86) | 0.59 (34) | 0.71 | 0.72 | 1/5 | 1.0 | 0.9 / 480 | DOES NOT PASS |
| C4 IB Range Extension With Stacked Imbalances | 60m · wide stop + maker | 169 | 38 | 0.79 | 0.94 | 0.08 | 0.79 (116) | 0.78 (53) | 0.66 | 0.71 | 2/5 | 1.0 | 0.9 / 480 | DOES NOT PASS |
| C5 Absorption At The IB Edge | 60m · wide stop + maker | 47 | 30 | 0.66 | 0.8 | 0.1 | 0.58 (34) | 0.86 (13) | 0.55 | 0.36 | 0/5 | 1.0 | 1.22 / 189 | TOO FEW TRADES |
| C6 Trapped Traders At The Value Edge | 60m · wide stop + maker | 757 | 39 | 0.77 | 0.94 | 0.1 | 0.77 (486) | 0.76 (271) | 0.64 | 0.75 | 1/5 | 1.0 | 1.02 / 2427 | DOES NOT PASS |
| C7 Delta Divergence At The Value Edge | 60m · wide stop + maker | 90 | 42 | 0.8 | 1.0 | 0.09 | 0.8 (62) | 0.81 (28) | 0.66 | 0.65 | 2/5 | 1.0 | 0.95 / 519 | DOES NOT PASS |
| C8 Fade The Bracket Edge In Multi-Day Balance | 60m · wide stop + maker | 644 | 37 | 0.66 | 0.78 | 0.1 | 0.71 (421) | 0.56 (223) | 0.55 | 0.63 | 1/5 | 1.0 | 0.98 / 3858 | DOES NOT PASS |
| C9 Stacked Imbalances With The Multi-Day Value Trend | 60m · wide stop + maker | 74 | 45 | 1.34 | 1.54 | 0.07 | 1.0 (54) | 2.96 (20) | 1.17 | 1.16 | 3/5 | 1.0 | 0.9 / 480 | DOES NOT PASS |
| C10 80 % Rule With Order-Flow Confirmation | 60m · wide stop + maker | 141 | 47 | 0.83 | 1.03 | 0.09 | 0.97 (98) | 0.51 (43) | 0.68 | 0.7 | 2/5 | 1.0 | 0.95 / 4641 | DOES NOT PASS |
| C11 Trend-Day Stacked Imbalance | 60m · wide stop + maker | 14 | 43 | 1.1 | 1.28 | 0.07 | 1.41 (12) | 0.0 (2) | 0.95 | 0.23 | 1/5 | 1.0 | 0.9 / 480 | TOO FEW TRADES |

## Rules

- **C1 Responsive Fade At The Value Edge**: Opened inside yesterday's value; a sell signal (absorption, exhaustion, finished high, trapped buyers, bear divergence) at yesterday's VAH closing at or below it -> short; mirror at VAL -> long. Target yesterday's POC.
- **C2 Failed Acceptance Back Into Value**: Opened above (below) yesterday's value; a sell (buy) signal at VAH (VAL) closing back inside value -> short (long) toward the POC.
- **C3 Initiative Break Of Value With Stacked Imbalances**: Stacked buy (sell) imbalances on the bar that closes above VAH (below VAL) -> long (short), 2R target.
- **C4 IB Range Extension With Stacked Imbalances**: After the first hour, stacked buy (sell) imbalances on the bar that closes above the IB high (below the IB low) -> long (short), 2R.
- **C5 Absorption At The IB Edge**: After the first hour, selling (buying) absorbed at the IB low (high) -> long (short) toward yesterday's POC.
- **C6 Trapped Traders At The Value Edge**: Trapped sellers at VAL -> long; trapped buyers at VAH -> short; toward the POC.
- **C7 Delta Divergence At The Value Edge**: Bull divergence at VAL -> long; bear divergence at VAH -> short; toward the POC.
- **C8 Fade The Bracket Edge In Multi-Day Balance**: Value overlapped 3+ sessions (balance); absorption / exhaustion / finished auction at yesterday's VAH -> short, at VAL -> long; toward the POC.
- **C9 Stacked Imbalances With The Multi-Day Value Trend**: Value (POC) rising 2+ sessions -> stacked buy imbalances -> long; falling -> stacked sell imbalances -> short; 2R.
- **C10 80 % Rule With Order-Flow Confirmation**: 80 % rule active (opened outside value, two 30-min closes back inside) and a signal in the rule's direction inside value -> trade to the other edge of value.
- **C11 Trend-Day Stacked Imbalance**: Opened above (below) value, first hour broken up (down) only, stacked buy (sell) imbalances -> long (short), 2R.

## Exit / cost variants

- **base**: Market entry at the next bar open; stop one row beyond the signal bar (at least half the median bar range); 14 bp round trip.
- **wm**: Limit (maker) entry at the signal bar's close, filled only if the next bar trades there; stop = the wider of the signal-bar stop and 1 x ATR(20) from entry; costs maker 2 bp in, maker 2 bp out at the target, taker 5 bp out at the stop or time exit (crypto); India keeps its point costs.

## Limitations
- One year, three related coins; UTC day has no real open (open-location combos are weaker here).
- 15-min bars; pattern thresholds are the live detector's, not tuned here.
- India / metals / alts: only the forward log (data_store/research/amt/combos/) - not enough sessions yet to judge.
