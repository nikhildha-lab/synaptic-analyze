# Synaptic · Analyze Tab — Handover

| | |
|---|---|
| **Date** | 7 December 2026 |
| **Owner** | Nikhil |
| **App** | Backtrader_App (Synaptic / Kairos dashboard) |
| **Status** | Live on the Mac app; checked in to GitHub as a separate folder (`analyze_tab/`) on its own branch (`analyze-tab-2026-12-07`), not merged into main |
| **Scope** | Paper and research only. Nothing on these pages places an order. Not investment advice. |

---

## 1. What the Analyze tab is

One menu under **Markets** that holds every analysis page in a fixed order:

| # | Page | What it answers |
|---|------|-----------------|
| 1 | **Fundamentals** | How good is this company, how is it valued, which companies had strong results and which beat the market since their results |
| 2 | **Technicals** | Trend, levels, momentum, expected move and seasonality for any Indian index / stock, commodity or top-50 coin |
| 3 | **Build Up** | Futures open-interest build-up across all F&O stocks (long / short build-up, covering, unwinding) |
| 4 | **OrderFlow** | Today's read of the order flow: summary, levels near price, footprint chart, auction (AMT) chart, learning videos |
| 5 | **Options Pulse** | Gamma, volatility and option flow for Nifty / Bank Nifty, with the tested playbook first |
| 6 | **Order Book** | Where big resting orders sit and whether they hold, per market; crypto flow streams |

Menu after the re-arrangement (6–7 Dec):

- **Markets:** Regime · Analyze ▾ (1–6 above)
- **Strategies:** 0 · Live Research, 1 · Ideas … 9 · Leak Audit
- **Research Lab:** OF Trades (trades, trade log, strategy performance, order-flow research, AMT + order-flow combinations) · VC01 Scan

---

## 2. Pages in detail

### 2.1 Fundamentals  (`app/fundview.py`)
- **Company page:** price, market cap, P/E vs sector, P/B, 12-month sales and profit; A–E grades for Growth, Profitability, Balance Sheet, Valuation (each against the ~510 stocks with prices); latest result vs the company's own last 4 quarters; last 8 quarters chart and table (banks: income and NPA); year by year; 5-year P/E band; peers by NSE industry; search.
- **Below the peers — sector drop-down + two screens (new 7 Dec):**
  - **Strong Fundamentals · Latest Results** (Jul–Sep 2026 quarter): sales +10% and profit +15% YoY, positive 12-month profit; non-banks ROE ≥ 15%, operating margin ≥ 10%, debt/equity ≤ 1; banks ROE ≥ 12%, net NPA ≤ 1.5%; ranked by a quality score. 84 of 507 pass.
  - **Alpha Since Results:** return from the close before the filing to the last close, minus the equal-weight average of the ~500 stocks over the same days (≥ 3 sessions). 226 of 490 beat the market.
  - Sector filter applies to both lists and shows a one-line sector read.
- **Data:** `MASTER_BACKTESTER/data/nse_fundamentals/fundamentals_quarterly.csv` (NSE XBRL filings; units normalised to ₹ crore, rows without a unit scaled to the company's earlier filings) and `MASTER_BACKTESTER/data/nse_nifty500` split-adjusted daily closes.
- **Route:** `/api/livedesk/regimeboard_detail?group=_fundam&sym=<SYM>` · search `&name=q:<text>` · screens `&sym=__SCREENS&name=s2`.
- **Limits:** P/E band uses today's share count (off before mergers); some newer bank filings show NPA as 0 (shown "—"); debt shows 0.0 when a filing has no borrowings line; no analyst estimates (results compared with the company's own past). Screens are descriptive, not tested signals.

### 2.2 Technicals  (`app/techview.py`)
- Markets: **India** (7 indices + Nifty 500 stocks), **Commodities** (Gold, Silver, Copper, Crude, Natural Gas, Aluminium — global futures in $), **Crypto** (top 50, Binance 1h / 4h / 1d).
- Sections: market read (3 plain lines), global cues, price chart with 50 / 200-day averages and nearest levels, signals by timeframe (MA 20/50/100/200, RSI, MACD, ADX, Supertrend, Bollinger — **labelled Untested**), support / resistance (classic and Camarilla pivots, previous day / week / month, 52-week, 60-day Fibonacci, round numbers), returns, momentum and volatility, ATR expected move, weekday and monthly seasonality, gaps and big-move counts.
- **Route:** `regimeboard_detail?group=_tech&sym=<market>:<SYM>` (symbols: `india:NIFTY`, `commodity:GOLD|SILVER|COPPER|CRUDE|NATGAS|ALUMINUM`, `crypto:BTC` …).
- **Limits:** GIFT Nifty not in our data; intraday for Indian stocks not yet (planned from Dhan).

### 2.3 Build Up  (F&O board, `app/livedesk.py` fnoflow)
- Strongest readings, bullish / bearish lists, every name; futures move vs OI change → build-up type, conviction, support / resistance / OI zone.
- No trade log here: All Paper Trades and Strategy Performance live only on Research Lab → OF Trades (removed from Build Up on 7 Dec).
- **Routes:** `/api/livedesk/fnoflow?u=all`, `fnoflow?lab=ob2`, `fnoshort`, `fnoflow?extras=1`, `fnoflow?detail=<SYM>`.

### 2.4 OrderFlow  (desk view, `app/livedesk.py`, `ofpatterns.py`, `amt.py`, `levelboard*.py`, `obzones.py`)
- **Today's Summary** (renamed 7 Dec): tiles — Session Open (open type, first-hour range vs usual), Day Type, Where Price Is (vs yesterday's value + value direction + order flow at the value edge), Who Is in Control, Active Setup, Nearest Big Order, Bigger Picture; **Levels Near Price** (nearest 3 levels each side + nearest swing and naked POC, grade A/B/C, distance, big resting order at the level, what to watch for); What's Happening today (latest 6 at marked levels, "Show all"); Big Orders Near Price.
- **Footprint chart** (15m / 30m / 4h) with the paper-trade overlay selector.
- **Auction Market Theory chart** (revamped 7 Dec): session candles with yesterday's value, today's developing value, POCs, initial balance, naked POCs, single prints, poor / excess extremes, delta strip; Market Profile letters (one per 30 min) and bought | sold volume profile on the same scale; pills for open, day type, value, bigger picture, shapes.
- **Learn Order Flow:** 16 tiles (7 patterns with live counts today, 9 concepts with a live line); each opens a short video with voice-over.
- Removed from this page on 6–7 Dec: trades (moved to Research Lab → OF Trades), Kairos Setup Hints, OI-by-strike strip, Level Board (its useful part lives in Levels Near Price), Crypto Flow (moved to Order Book), AMT evidence / combinations tables.
- **Routes:** `livedesk/view?desk=<nifty|crypto|metals>&tf=15&keys=<SYM>` (chart), `regimeboard_detail?group=_ofp&sym=<SYM>&name=<tf>` (patterns / levels), `amt?m=<SYM>&d=<desk>`, `regimeboard_detail?group=_obz&sym=<market>:<SYM>`, `levelboard?key=` / `levelboard2?key=` (swings), `regimeboard_detail?group=_ofvid&sym=<key>` (videos).

### 2.5 Options Pulse  (`app/optview.py`, `gexpro.py`, `optlab.py`)
- **Options Pulse card:** the tested playbook ("What To Do": state, rules that apply, avoid, evidence), then **Readings** — a "Together" line and five tiles: Gamma Regime (**Tested** on Nifty only), Option Prices (Rich / Cheap / Fair / Mixed from IV vs 20-day realised and IV percentile), Term Structure (+ put skew), Money Flow Today (net premium tide + writers' hedge), Expected Range (ATM straddle + put / call wall + flip).
- **Through the Day:** live spot / gamma / flip / walls / expected move, gamma-through-the-day chart, changes today.
- **Gamma · Volatility · Flow:** key charts side by side at the same size; detail folded ("More … detail").
- **Evidence:** Nifty negative evening GEX → next day ~1.22× range (2014–26) but flat since 2023 (0.99×); OG01 ORB passed (paper); Bank Nifty evening reading not predictive (0.89×); wall fades failed (PF 0.4) — never suggested. Wording is playbook, not buy / sell calls.
- **Routes:** `fnoflow?lab=optv|gexpro|vol|flow|ivmap&sym=<NIFTY|BANKNIFTY>`.

### 2.6 Order Book  (`app/obzones.py`, `xbooks.py`, `bookwalls.py`, `bigwalls.py`, `cryptoflow.py`)
- Market tabs **India · Crypto · Top 50 · Metals · Energy**; section tabs per market: Order Book (tiles, heatmap, balance chart, key zones, what happened at zones) · Pulled vs Executed / More Readings · and on Crypto also **Crypto Flow** · Whales vs Crowd · All 50 Coins.
- **Crypto Flow:** a "Last 15m" strip on one shared window (5m · 15m · 30m · 1h · 4h, default = the OrderFlow chart's timeframe) across open interest, taker flow, liquidations, big prints and the order book's pulled vs executed, with a count of how many sources lean each way; then Open Interest · Positioning, Venues, Liquidations and Big Prints as sections.
- Zone engine: 0.1 % buckets merged across venues, ≥ 4× normal on 2+ venues within ±2 %; market-maker grids and broken feeds dropped; statuses Holding / Absorbing / Thinning → Pulled / Filled / Broken. Pulled vs executed lean is **Untested**.
- Crypto venues: Binance, Bybit, Coinbase, Kraken, Bitget, KuCoin, Gate, HTX, MEXC, Crypto.com (spot) and Binance, Bybit, Bitget, Gate (perp). Crypto Flow streams 10 coins (BTC, ETH, SOL, BNB, XRP, UNI, ZEC, LINK, DASH, AVAX).
- **Routes:** `regimeboard_detail?group=_obz&sym=<crypto|commodity|india>:<SYM>`, `cryptoflow?key=<COIN>`.

---

## 3. How it fits together

- **One page template:** `dashboard/market_pulse_template.html` (~1.46 MB: HTML, CSS and JS) served by `app/server.py` at `http://127.0.0.1:8050/`.
- **API:** `/api/livedesk/...` handled in `app/livedesk.py` and `app/regimeboard.py` (`regimeboard_detail?group=...` routes to the page modules).
- **Hot reload:** page modules are loaded through `_mod(name)` (regimeboard) / `_hot` (livedesk) / mtime reload (optlab) — editing a module needs no server restart. `server.py` itself does need a restart.
- **Response cache:** `app/respcache.py` caches by exact URL, 10 s fresh, serves a stale copy up to 600 s while it rebuilds. When an API's answer changes shape, change the page's URL (e.g. `&name=s2`) so the old cached copy is not served.
- **Pages that share the desk:** OF Trades and OrderFlow are the same desk view with a body class — `of-tr` (trades only) or `of-v2` (no trades); CSS shows / hides cards per class. Analyze drop-down and Ctrl K both use `hasV()` in the workspace menu code.
- **Background requests:** timers check that their card is on screen (`onScr`, `deskOn`) before fetching; the India desk chart refreshes every 30 s instead of 2 s while the Indian market is shut (`ldIndiaOpen`).

## 4. Files in this folder

| Path | Role |
|------|------|
| `Backtrader_App/dashboard/market_pulse_template.html` | The whole dashboard UI (all pages, styles, scripts) |
| `Backtrader_App/app/fundview.py` | Fundamentals page engine + Strong Fundamentals / Alpha screens (new) |
| `Backtrader_App/app/techview.py` | Technicals page engine (new) |
| `Backtrader_App/app/optview.py` | Options overview / playbook (new) |
| `Backtrader_App/app/obzones.py` | Order book zone engine (new) |
| `Backtrader_App/app/xbooks.py` | Multi-exchange order book collector (feeds obzones) |
| `Backtrader_App/app/regimeboard.py` | Route hub for the page modules (`_fundam`, `_tech`, `_obz`, `_ofp`, `_ofvid` …) |
| `Backtrader_App/app/optlab.py` | F&O lab routes (`fnoflow?lab=...`) |
| `Backtrader_App/app/*.py` (rest) | The rest of the app the pages depend on (server, livedesk, gexpro, amt, cryptoflow, levelboards, ofpatterns, respcache …) |
| `Backtrader_App/data_store/research/ofvideos/` | 16 learning videos (7 patterns, 9 concepts) + `_src/` (scene HTML, render script, narration script, voice script) |
| `Backtrader_App/docs/FEATURE_LOG.md` | Change log, newest first |
| `findings/` | MASTER_BACKTESTER FINDINGS files the page wording relies on |

Not included on purpose: `.env` and any keys, live data folders (`data_store/` except the videos), `__pycache__`, `.bak` files, the crypto engine and agent folders.

## 5. Running and checking

1. Start the app as usual (Synaptic launcher / `python3 app/server.py`), open `http://127.0.0.1:8050/`.
2. **JS syntax check after every template edit:**
   `python3 -c "import re;s=open('dashboard/market_pulse_template.html').read();open('/tmp/a.js','w').write('\n;\n'.join(re.findall(r'<script[^>]*>(.*?)</script>',s,re.S)))" && node --check /tmp/a.js`
3. **Python:** `python3 -m pyflakes app/fundview.py app/techview.py app/optview.py app/obzones.py` and `python3 -m py_compile <file>`.
4. **Smoke test:** open Markets → Analyze → 1–6 and Research Lab → OF Trades / VC01 Scan; no console errors.
5. **House rules:** back up to `_archive/2026-11-03/backups/<date>_<topic>/` before a change; log it in `docs/FEATURE_LOG.md`; never delete files (move to `_to_delete/`); MASTER_BACKTESTER rules for any test; paper only.

## 6. Audit done before check-in (7 Dec)

- All 23 script blocks parse; no duplicate top-level functions or constants (a name clash between the Technicals page and the paper-trade charts' `tcLoad / tcRender / tcChart` was found and fixed during this work).
- 16 functions with no callers removed; stale CSS removed; Pattern Library code reduced to a stub.
- New Python modules pass pyflakes with no warnings; all app modules compile; one unused import removed from `optlab.py` (its other three notices are intentional reload patterns).
- Every Analyze API called for India, commodities and crypto symbols: all answer; the only notices are expected (an unknown symbol, and the gamma page noting that the latest NSE bhavcopy was not downloadable, while still serving the last evening reading).
- Secret scan of the code and template: no keys, tokens or passwords.
- Background requests for cards that are on no page stopped (DOM setups, overnight prep / OI blocks, big walls, narrative, score).

## 7. Known limits and next steps

- Crypto Flow covers 10 coins; extending to 50 needs a change in `cryptoflow.py` and an app restart.
- Taker flow is streamed for up to 15 minutes; big prints keep the last 40 trades — the shared-window strip labels both.
- India order book uses the last session's book when the market is shut.
- Pulled vs executed lean, the Option Prices / Money Flow / Term Structure tiles, AMT and the screens are **descriptive / untested**. Only the Nifty gamma regime and OG01 carry a backtest.
- Still on the plan: 15-setup detector and backtests; intraday Technicals for Indian stocks (Dhan); Fundamentals templates for indices / commodities / coins; liquidation levels; India F&O order books.

## 8. Change summary, 6–7 December 2026

- New pages: Technicals, Fundamentals, Options Overview → merged into Options Pulse; Order Book revamp; Order Flow summary and Learn section (16 voiced videos).
- Re-arranged: Analyze drop-down; OF Trades and VC01 Scan in Research Lab; Live Research as Strategies step 0; Intraday split into Options Pulse and Build Up; Order Flow Wide, Institutions, Rollover, Pattern Library, Research Lab Studies removed.
- OrderFlow: Today's Summary with Session Open, value direction, edges, Levels Near Price (swings, naked POCs, single prints, poor / excess); AMT chart and profile; trades, hints, OI strip, Level Board removed.
- Order Book: market tabs (India, Crypto, Metals, Energy), section tabs, Crypto Flow moved in with a shared time window and stacked sections.
- Fundamentals: Strong Fundamentals and Alpha Since Results with a sector filter, below Peers.
- VC01 Scan: paper P&L at ₹1,000 per trade (realized, unrealized, return %).
- Clean-up: dead code, stale settings, background requests; India chart throttled while the market is shut.

Full detail, with backups for every step: `docs/FEATURE_LOG.md`.
