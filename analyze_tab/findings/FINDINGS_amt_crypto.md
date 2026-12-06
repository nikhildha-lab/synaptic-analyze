# FINDINGS - Auction Market Theory ideas on crypto majors (2026-11-21)

**Verdict: 0 of 6 AMT ideas pass on BTC / ETH / SOL (UTC-day sessions). Research only.**

## Setup
- Data: Binance USD-M aggTrades rebuilt as 5-min footprint (Backtrader_App app/ofhistory.py), 2025-11-12 to 2026-11-19 (374 sessions a coin). Not from data/clean - footprint (volume at price) is not there.
- 15-min bars from Binance USD-M 5-min footprint (aggTrades); UTC day sessions; entries at the next bar open after a closed signal bar; stop wins when a bar touches stop and target; flat at session end; 14 bp round trip; 70/30 date split; 2x cost; best 3 removed; 60 % of quarters positive; 6 tests run (one by luck can look good).
- Split date: 2026-07-31. Code: Backtrader_App/app/amt.py (study()).
- Rules were written before any result (HYP list in the code).

## Results

| Test | Idea | Trades / Cases | PF All | PF First 70 % | PF Last 30 % | PF 2x Cost | PF Best 3 Out | Quarters + | Verdict |
|---|---|---|---|---|---|---|---|---|---|
| H1 | 80 % Rule | 255 | 0.53 | 0.52 (190) | 0.58 (65) | 0.36 | 0.48 | 0/5 | DOES NOT PASS |
| H2 | Open Drive Follow-Through | 243 | 0.66 | 0.66 (170) | 0.68 (73) | 0.49 | 0.51 | 0/5 | DOES NOT PASS |
| H3a | IB Break After A Narrow IB | 312 | 0.5 | 0.41 (212) | 0.67 (100) | 0.34 | 0.37 | 0/5 | DOES NOT PASS |
| H3b | IB Break After A Normal / Wide IB | 798 | 0.75 | 0.75 (562) | 0.75 (236) | 0.57 | 0.66 | 0/5 | DOES NOT PASS |
| H4 | Inside-Value Open, Fade The Edge | 584 | 0.66 | 0.71 (396) | 0.56 (188) | 0.4 | 0.64 | 1/5 | DOES NOT PASS |
| H5 | Poor Highs / Lows Get Repaired | poor 699 vs excess 695 | repaired 44.2 % vs 42.4 % | 41.0 % vs 44.6 % | 51.9 % vs 37.8 % | – | – | – | DOES NOT PASS |

## Rules tested

- **H1 80 % Rule**: Open outside yesterday's value, two 30-min closes back inside -> enter at the next bar open toward the other side of value; stop = the edge it came back through +/- 25 % of value width; target = the other edge; flat at session end.
- **H2 Open Drive Follow-Through**: Open Drive Up / Down -> enter at the first bar after 60 min in the drive direction; stop = the session's opposite extreme so far; no target; flat at session end.
- **H3a IB Break After A Narrow IB**: Narrow initial balance (< 0.7 x median of the last 10) -> first 15-min close beyond the IB, enter next bar open that way; stop = IB middle; flat at session end.
- **H3b IB Break After A Normal / Wide IB**: Same rule as H3a when the IB is not narrow (the comparison group).
- **H4 Inside-Value Open, Fade The Edge**: Open inside yesterday's value; after the IB, the first bar that trades through yesterday's VAH (VAL) and closes back inside -> short (long) next bar open; stop = edge +/- 50 % of value width; target = yesterday's POC; flat at session end.
- **H5 Poor Highs / Lows Get Repaired**: Probability that the next session trades beyond a POOR high / low, vs beyond an EXCESS high / low (tail of 2+ single prints). AMT says poor extremes are unfinished business and get revisited more often.

## Limitations
- 12 months, one market regime mix, three related coins (they move together).
- UTC day sessions: crypto has no real open; an NY-session (13:30 UTC) version is a separate, later test.
- 15-min bars: open type and intrabar order are rough; no slippage beyond the 14 bp cost.
- India and the other markets are not tested yet - the daily AMT log collects their sessions (data_store/research/amt/log/).
