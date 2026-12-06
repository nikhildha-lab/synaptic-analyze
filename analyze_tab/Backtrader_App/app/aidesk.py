"""AI Trading Desk - Agent v2 (13 Nov 2026).

History
  v1 (13 Nov, Nikhil: "add a new tab ... futuristic ... paper trades where agent identifies, human will not be involved, Indian market
  and crypto with leverage" -> "Tab + Agent v1 engine", "Futures, 2 lots").
  v2 (13 Nov, Nikhil: "take few hours and complete all phases ... need profitable trades ... keep improving"): the code side of
  phases 2-7 of claude/synaptic-agents-architecture-2026-11-13.md.

What it is
  A code agent that screens the tested / provisional rule books and keeps its OWN paper book. No human in the loop.
  PAPER ONLY - nothing in this module can place an order.

  L0 gate     data fresh · NSE trading day + session window · desk not paused · Forward Test graduated (24 Nov: every rule) · regime (no trend longs in a Down daily trend)
              · stress flags (volatility stress, global risk-off): crypto 1 flag = half size, 2 = skip (22 Nov: a short in a Down trend is taken at half size); India futures 2 = skip
              · F&O ban list (stocks) · rule not benched
  L2-L3       fresh signal · prices · lot size · stop not hit · reward:risk >= 1 after costs
  Limits      portfolio risk budget (each trade = 1R, half size = 0.5R): 8R in all, 3R per group · max 3 same direction per group
              · max 6 entries per desk a day · day stop -2R per desk
  Books       "futures" mode: agent's own fill and size (India futures 2 lots, crypto 100 USDT x 5).
              "mirror" mode (option and basket rules): the rule's own instrument, size and P&L (its premium pricing), gated by L0.
  Exits       always the source rule's exit (stop, target, time stop). Rules that book part early (EMA PB) are booked by their R.
  Learning    every skip is scored against what the trade then did; agent vs plain vs random-skip scorecard; a lesson per closed
              trade; a rule with 30+ closed agent trades and PF < 0.9 is benched (skipped) until its record recovers.
  Extras      morning / after-close briefs, alerts, market-state snapshots for replay, daily state backup, desk pause switch,
              optional Claude review of each taken trade (app/agents/llm.py - Record Only, off until a key and models are set).

State: data_store/livedesk/aidesk/{state.json, decisions.jsonl, snapshots/, backup/}. Served by regimeboard.detail("_aidesk").
"""
from __future__ import annotations

import csv
import json
import os
import random
import re
import shutil
import sys
import threading
import time
from datetime import datetime, timedelta

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
OUT = os.path.join(ROOT, "data_store", "livedesk", "aidesk")
STATE = os.path.join(OUT, "state.json")
DEC = os.path.join(OUT, "decisions.jsonl")
TLOG = os.path.join(ROOT, "data_store", "livedesk", "trade_log.csv")
REGIME = os.path.join(ROOT, "data_store", "livedesk", "regimeboard", "latest.json")
EVERY = 60
VERSION = "Kairos · Agent v3.10 · code agent (gate, one position per market, stress flags, risk budget, slippage, skip scoring, bench, order-flow read) · Claude agent graph: {llm}"

# source rule -> desk, family, group, mode. Only books with a test result or a provisional lead; losing / untested books are left out.
SOURCES = {
    "dom_ix_break": ("Intraday Index", "trend", "india_ix", "futures"),
    "svb": ("Intraday Stocks", "trend", "india_stk", "futures"),
    "svb_tr": ("Intraday Stocks", "trend", "india_stk", "futures"),
    "sorb": ("Intraday Stocks", "trend", "india_stk", "futures"),
    "fsb2": ("Futures", "trend", "india_stk", "futures"),
    "bkf": ("Futures", "fade", "india_stk", "futures"),
    "emapbv3_4h": ("Crypto", "trend", "crypto", "futures"),
    "emapb_cs": ("Crypto", "trend", "crypto", "futures"),
    "qph": ("Crypto", "trend", "crypto", "futures"),
    "b4h_v4": ("Crypto", "trend", "crypto", "futures"),
    "cbcsol": ("Crypto", "trend", "crypto", "futures"),
    # v3.2 (13 Nov, all-versions harness, FINDINGS_emapb_all_versions.md): Calm Shorts 1H passes on BTC / ETH / SOL 2017/20-26
    # (PF 1.32, train 1.29 / test 1.38, 3x costs 1.01) - joins the agent book, majors only (see TESTED_MKTS)
    "emapb_1h_cs": ("Crypto", "trend", "crypto", "futures"),
    # v3.7 (14 Nov, Nikhil: "look into synaptic dashboard which strategies are recording and in paper mode add those" + "crude, gold,
    # silver ... use perpetual futures"): the two dashboard books with a passed test that were not in the agent book.
    #   4H Break: ETH net +38 / +62 bps a trade both halves, every year 2023-26 (blocks_xmkt REPORT); SOL fails, BTC / Gold thin -> ETH only.
    #   Trend 55: gold, silver, copper, WTI, natgas 2012-26, 878 trades, PF 1.49 both halves, all markets positive, 11 / 15 years (longs only).
    "b4h": ("Crypto", "trend", "crypto", "futures"),
    "t55": ("Metals", "trend", "metals", "futures"),
    # v2: option and basket books, mirrored at the rule's own size and premium pricing
    "stfa": ("Option Buying", "trend", "india_opt", "mirror"),
    "istr_n": ("Option Spreads", "shortvol", "india_opt", "mirror"),
    "icon_s": ("Option Spreads", "shortvol", "india_opt", "mirror"),
    "vcy_day": ("Option Spreads", "shortvol", "india_opt", "mirror"),
    "vcy_night": ("Option Spreads", "longvol", "india_opt", "mirror"),
    "n5m": ("Swing Baskets", "trend", "india_swing", "mirror"),
    "n5i": ("Swing Baskets", "trend", "india_swing", "mirror"),
}
# v3.2: markets each rule was tested on. The EMA PB books pass on BTC / ETH / SOL (+ Gold longs) over 6-9 years but fail on the
# other top-20 coins over the last 2 years (PF 0.85-1.00), so signals on other coins are logged skips (and still scored).
TESTED_MKTS = {"emapbv3_4h": {"BTC", "ETH", "SOL", "GOLD", "PAXG"}, "emapb_cs": {"BTC", "ETH", "SOL"}, "emapb_1h_cs": {"BTC", "ETH", "SOL"},
               "b4h": {"ETH"}, "t55": {"GOLD", "SILVER", "COPPER", "CRUDE", "NATGAS"}}
# v3.2 Research Lane: every other dashboard rule is recorded and scored here, never in the agent's P&L. Verdicts from the
# 13 Nov harnesses (FINDINGS_emapb_all_versions.md, FINDINGS_orderflow_setups.md); "Queued" = waiting for its test.
RESEARCH_Q = {
    "emapb": ("Fails", "V1 4H both sides: PF 1.08 long-run (test 0.94); top-20 2y 1.00. Longs only 1.23 (provisional)."),
    "emapb_1h": ("Fails", "V1 1H: PF 0.94 long-run, 0.81 top-20 2y. Fees bigger than the edge."),
    "emapb_15m": ("Fails", "V1 15M: PF 0.87 long-run, 0.80 top-20 2y. Loses on every coin."),
    "emapbv3_1h": ("Fails", "v3 1H: PF 1.02 long-run (2x costs 0.93), 0.85 top-20 2y."),
    "emapbv3_15m": ("Fails", "v3 15M: PF 0.94 long-run, 0.86 top-20 2y."),
    "emapbv3_4h": ("Passes on majors", "v3 4H: BTC/ETH/SOL/Gold PF 1.42 (test 1.22, 9/10 yrs); alts 2y 1.00. In the agent book, majors only."),
    "emapb_cs": ("Passes on majors", "Calm Shorts 4H: majors PF 1.81 (test 1.52); alts 2y test 0.75. In the agent book, majors only."),
    "emapb_1h_cs": ("Passes on majors", "Calm Shorts 1H: majors PF 1.32 (test 1.38); alts 2y test 0.75. In the agent book from 13 Nov, majors only."),
}
# v3.7 (14 Nov): verdicts for every dashboard rule that had none (from each rule's own test note in app/papertrades.py)
RESEARCH_Q.update({
    "b4h_g2": ("Queued", "4H Break Gold v2 (targets): 32 trades in its history - too few to judge."),
    "b4h_h2": ("Queued", "4H Break BTC H2 (half at 1R + trail): +0.32 % vs +0.28 % a trade - same edge, not separately tested."),
    "dom_ix_hold": ("Fails", "DOM Index v4 HOLD: replay 14 sessions PF 0.65."),
    "dom_stocks": ("Fails", "DOM Stocks: -0.18R a trade on 312 trades - needs new logic."),
    "ovn_h30": ("Queued", "Overnight hold + 0.3-delta hedge: recent 12 nights -Rs 40,010; no long test."),
    "ovn_h30f": ("Queued", "Overnight hold h30 + order-flow filter: forward test only."),
    "touchv2": ("Queued", "Touch-minute v2: unproven - forward test only (idea came from one day)."),
    "us_desk": ("Queued", "US desk agent's calls on ES / NQ 5-min bars: judge after 30+."),
    "us_manual": ("Queued", "Your own US paper trades from the form."),
    "vcy_day_bw": ("Queued", "Vol cycle day broken-wing fly: replay 14 days only."),
    "vcy_day_dh": ("Queued", "Vol cycle day straddle delta-hedged: replay 14 days, band picked from 4."),
    "vcy_day_sk": ("Queued", "Vol cycle day skew spread: replay 14 days, gains from 3 down days."),
})
for _m, _v in {"ofp_vwap": "VWAP break / retest: net PF 0.64-0.95 on 5M-4H (gross 1.01-1.09).",
               "ofp_lvn": "LVN rejection: net PF 0.56-1.01 (4H 1.01, 5/7 yrs).",
               "ofp_fail": "Failed auction: net PF 0.64-0.97 (4H 0.97).",
               "ofp_div": "Delta divergence: net PF 0.62-0.90.",
               "ofp_stack": "Stacked zone: needs footprint rows (1 year BTC/ETH/SOL) - queued.",
               "ofp_or": "Opening range: India 1-min history too short - queued (60+ sessions).",
               "ofp_abturn": "Absorb and turn: net PF 0.71-1.00 (30M 1.00).",
               "ofp_trend": "Trend continuation: 1H PF 1.41 (train 1.22 / test 1.83, 176 trades) - provisional lead; other TFs fail.",
               "ofp_trapflip": "Trap flip: 4H PF 1.39 (127 trades, 5/7 yrs, 3/3 coins) - passes but 1 of 53 tries, could be luck.",
               "ofp_trapped": "Trapped traders: net PF 0.62-1.07 (4H 1.07, test 1.46, 169 trades).",
               "ofp_unfin": "Unfinished revisit: needs footprint rows - queued.",
               "ofp_nyor": "NY open range (crypto): 30M PF 1.02, 15M 0.92, 5M 0.75."}.items():
    RESEARCH_Q[_m] = ("Fails" if "queued" not in _v and "lead" not in _v and "passes" not in _v else "Lead" if ("lead" in _v or "passes" in _v) else "Queued",
                      "Bar-delta backtest, BTC/ETH/SOL perps 2020-26: " + _v)
DESKS = ["Intraday Index", "Intraday Stocks", "Futures", "Option Buying", "Option Spreads", "Swing Baskets", "Crypto", "Metals"]
# 2026-11-18 (Nikhil: "why are we running not qualified strategies in Kairos"): Kairos trades Qualified books only, so a desk can
# have no book at all - its group / mode then come from here instead of SOURCES.
DESK_GROUP = {"Intraday Index": ("india_ix", "futures"), "Intraday Stocks": ("india_stk", "futures"), "Futures": ("india_stk", "futures"),
              "Option Buying": ("india_opt", "mirror"), "Option Spreads": ("india_opt", "mirror"), "Swing Baskets": ("india_swing", "mirror"),
              "Crypto": ("crypto", "futures"), "Metals": ("metals", "futures")}
INDEX_KEYS = {"NIFTY", "BANKNIFTY", "FINNIFTY", "SENSEX", "MIDCPNIFTY"}
COST_PTS = {"NIFTY": 18.0, "BANKNIFTY": 45.0}
LOTS_FALLBACK = {"NIFTY": 65, "BANKNIFTY": 30}
LOTS_N = 2
STK_COST = 0.0006
CRYPTO_MARGIN, CRYPTO_LEV, CRYPTO_COST = 100.0, 5, 0.0014
# 2026-11-24 (Nikhil: "remove leverage factor from everywhere" -> "yes" for Kairos and Allocation): NO LEVERAGE.
# Crypto / metals: the same 500 USDT position, paid in full (1x). Shorts and India futures need margin -> skipped.
# Cash baskets and option buying are unchanged. Set NO_LEVERAGE = False to go back.
NO_LEVERAGE = False     # 24 Nov 11:13 (Nikhil: "keeping leverage is fine ... keep everywhere") - back to 100 USDT x 5
if NO_LEVERAGE:
    CRYPTO_MARGIN, CRYPTO_LEV = 500.0, 1
MARGIN_EST = {"india_ix": 0.12, "india_stk": 0.20}
# v3 (13 Nov, "realistic fills"): slippage per side on top of the tested costs - index futures in points, the rest as a share of price.
# Option books keep the rule's own bid / ask pricing (app/legs.py, stfisher: buys at the ask, sells at the bid).
SLIP_PTS = {"NIFTY": 1.0, "BANKNIFTY": 2.5}
SLIP_PCT = {"india_stk": 0.0002, "crypto": 0.0001, "metals": 0.0003}   # v3.7: metals perps (Hyperliquid xyz) are thin - 3 bp a side
MIRROR_MULT = {"india_opt": 2, "india_swing": 1}     # option books: 2 lots (Indian lots even, minimum 2); baskets: the rule's Rs 1,00,000
LIMITS = {"risk_total_r": 8.0, "risk_group_r": 3.0, "max_same_dir": 3, "max_entries_desk_day": 6, "day_stop_r": -2.0, "min_rr": 1.0,
          "fresh_min": {"india_ix": 20, "india_stk": 30, "crypto": 90, "metals": 180, "india_opt": 30, "india_swing": 1440},
          "bench_n": 30, "bench_pf": 0.9}
REGIME_ROW = {"NIFTY": "Nifty 50", "BANKNIFTY": "Bank Nifty"}
# v3.8 (14 Nov, Nikhil: "these decisions should be taken by agent only"): the Strategy Researcher adds and removes agent books through
# data_store/livedesk/aidesk/books.json - no code edit. {"add": {rule: {desk, family, group, mode, markets, why, at}}, "remove": {rule: {why, at}},
# "log": [...]}. Adds need a live paper rule already in the trade log; Kairos's own gate, limits and bench still apply to every book.
BOOKS = os.path.join(OUT, "books.json")
BOOK_GROUPS = {"crypto", "metals", "india_ix", "india_stk", "india_opt", "india_swing"}
_BASE = {"src": None, "tm": None, "mt": None}
NO_NEW: dict = {}
_FT = {"t": 0.0, "st": {}, "lab": None}


def _ft_graduated(rule: str):
    """2026-11-24 (Nikhil: "nothing goes in Kairos before forward test is cleared"): a core rule takes new entries only when its
    Forward Test (Kairos Lab row, deskview.LAB_SID) is Graduate = 30+ trades, PF 1.2+, both halves > 1, In Line with the Backtest.
    lab_ rules are judged per market by app/labrules.py (NO_NEW). -> (ok, note)"""
    if rule.startswith("lab_"):
        return True, "graduated market (app/labrules.py)"
    if time.time() - _FT["t"] > 300:
        try:
            tb = json.load(open(os.path.join(ROOT, "data_store", "livedesk", "fwdlab", "summary.json"))).get("table") or []
            _FT["st"] = {x.get("sid"): (x.get("status"), (x.get("metrics") or {}).get("n", 0), (x.get("metrics") or {}).get("pf")) for x in tb}
        except Exception:
            pass
        if _FT["lab"] is None:
            try:
                import importlib
                dv = sys.modules.get("deskview") or importlib.import_module("deskview")
                _FT["lab"] = dict(getattr(dv, "LAB_SID", {}) or {})
            except Exception:
                _FT["lab"] = {}
        _FT["t"] = time.time()
    sid = (_FT["lab"] or {}).get(rule) or ("dash:" + rule if ("dash:" + rule) in _FT["st"] else None)   # dashboard paper rules (e.g. emapb)
    if not sid:
        return False, "no Forward Test row for this rule - it must be forward-tested and graduate first"
    stt, n, pf = _FT["st"].get(sid, (None, 0, None))
    if stt == "Graduate":
        return True, f"Forward Test graduated ({sid}: {n} trades, PF {pf})"
    return False, f"Forward Test not cleared yet ({sid}: {n} trades, PF {pf}) - needs 30+ trades, PF 1.2+, both halves above 1, In Line with the Backtest"   # 2026-11-24 (Nikhil: strict funnel): rule -> markets not graduated in Forward Test - open trades finish, no new entries


def _apply_books():
    """Rebuild SOURCES / TESTED_MKTS from the code's base plus books.json (re-read when the file changes)."""
    if _BASE["src"] is None:
        _BASE["src"] = dict(SOURCES); _BASE["tm"] = {k: set(v) for k, v in TESTED_MKTS.items()}
    try:
        mt = os.path.getmtime(BOOKS)
    except OSError:
        mt = None
    if mt == _BASE["mt"]:
        return
    _BASE["mt"] = mt
    src, tm, errs, added, removed = dict(_BASE["src"]), {k: set(v) for k, v in _BASE["tm"].items()}, [], [], []
    nn = {}
    try:
        b = json.load(open(BOOKS)) if mt else {}
        for rule, x in (b.get("add") or {}).items():
            if x.get("desk") not in DESKS or x.get("group") not in BOOK_GROUPS or x.get("mode") not in ("futures", "mirror") \
                    or not isinstance(x.get("markets"), list) or not x["markets"]:
                errs.append(f"add {rule}: bad entry (desk / group / mode / markets)"); continue
            src[rule] = (x["desk"], x.get("family") or "trend", x["group"], x["mode"])
            tm[rule] = {str(m).upper() for m in x["markets"]}
            nn[rule] = {str(m).upper() for m in (x.get("no_new") or [])}
            added.append(rule)
        for rule in (b.get("remove") or {}):
            if rule in src:
                src.pop(rule); tm.pop(rule, None); removed.append(rule)
    except Exception as e:
        errs.append(f"books.json: {type(e).__name__}: {e}"[:160])
    SOURCES.clear(); SOURCES.update(src)
    NO_NEW.clear(); NO_NEW.update(nn)
    TESTED_MKTS.clear(); TESTED_MKTS.update(tm)
    S["books"] = {"added": added, "removed": removed, "errors": errs, "at": time.strftime("%Y-%m-%d %H:%M:%S")}
REGIME_KEY = {"GOLD": "metals|Gold", "PAXG": "metals|Gold", "SILVER": "metals|Silver", "COPPER": "metals|Copper",
              "CRUDE": "global|Crude (WTI)", "NATGAS": "global|Natural gas"}
PARTIAL_RULES = {"emapbv3_4h", "emapb_cs"}          # booked by the rule's own R (they close half at 1R)
RISK_OFF_ROWS = ["us|S&P 500", "us|Nasdaq 100", "crypto|BTC"]
MKT_ROWS = (("Nifty 50", "Nifty 50"), ("Bank Nifty", "Bank Nifty"), ("India VIX", "India VIX"), ("BTC", "crypto|BTC"), ("ETH", "crypto|ETH"),
            ("SOL", "crypto|SOL"), ("Gold", "metals|Gold"), ("S&P 500", "us|S&P 500"))

S: dict = {"t": 0.0, "busy": False, "err": None, "cycle_at": None, "snap_t": 0.0, "llm_err": None}
_LOCK = threading.Lock()
_LOTS: dict = {}
_BAN: dict = {"t": 0.0, "syms": [], "for": None, "err": None}


# ---------- helpers ----------
def _now_ist() -> datetime:
    return datetime.utcnow() + timedelta(hours=5, minutes=30)


def _f(x):
    try:
        if x in (None, ""):
            return None
        v = float(x)
        return v if v == v else None
    except Exception:
        return None


def _num(s):
    xs = re.findall(r"-?\d+(?:\.\d+)?", str(s or ""))
    return float(xs[-1]) if xs else None


def _load_state() -> dict:
    try:
        st = json.load(open(STATE))
    except Exception:
        st = {"start": _now_ist().strftime("%Y-%m-%d %H:%M")}
    for k, v in (("seen", {}), ("open", []), ("closed", []), ("funnel", {}), ("skips", []), ("skips_scored", []), ("alerts", []),
                 ("briefs", {}), ("paused", {})):
        st.setdefault(k, v)
    return st


def _save_state(st: dict):
    os.makedirs(OUT, exist_ok=True)
    tmp = STATE + ".tmp"
    with open(tmp, "w") as f:
        json.dump(st, f)
    os.replace(tmp, STATE)


def _log_decision(d: dict):
    os.makedirs(OUT, exist_ok=True)
    with open(DEC, "a") as f:
        f.write(json.dumps(d) + "\n")


def _read_log():
    if not os.path.exists(TLOG):
        return [], None
    rows = []
    with open(TLOG, newline="", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            if r.get("rule") in SOURCES:
                rows.append(r)
    return rows, (time.time() - os.path.getmtime(TLOG)) / 60.0


def _sid(r) -> str:
    return f"{r.get('rule')}|{r.get('key')}|{r.get('side')}|{r.get('opened_ist')}"


# v3.5: the board is moving to the official labels (Bullish / Sideways / Bearish, Very Volatile / Volatile / Normal / Calm).
# Kairos checks use the short words, so both sets are mapped here - otherwise the trend and stress checks go quiet on the switch.
TREND_WORD = {"Bullish": "Up", "Bearish": "Down", "Sideways": "Flat", "Up": "Up", "Down": "Down", "Flat": "Flat"}
VOL_WORD = {"Very Volatile": "Hot", "Volatile": "Busy", "Normal": "Normal", "Calm": "Calm", "Hot": "Hot", "Busy": "Busy"}


def _tw(row):
    return TREND_WORD.get((row or {}).get("trend_state"), (row or {}).get("trend_state"))


def _vw(row):
    return VOL_WORD.get((row or {}).get("vol_state"), (row or {}).get("vol_state"))


def _regimes():
    try:
        d = json.load(open(REGIME)) or {}
        return d.get("rows") or {}, (time.time() - os.path.getmtime(REGIME)) / 60.0
    except Exception:
        return {}, None


def _regime_of(rows, key, group):
    if group in ("crypto", "metals"):
        rid = REGIME_KEY.get(key, f"crypto|{key}")
    elif group == "india_ix":
        rid = REGIME_ROW.get(key, "Nifty 50")
    else:
        rid = "Nifty 50"
    r = rows.get(rid) or (rows.get("crypto|BTC") if group == "crypto" else None) or {}
    return {"trend": _tw(r), "vol": _vw(r), "row": rid if r else None, "as_of": r.get("as_of")}


NEWS = os.path.join(ROOT, "data_store", "agent", "out", "news.json")
NEWS_HOURS = 6


def _news_shock():
    """v3.9: the News Watcher's BIG NEWS flag (shock_mode) as a third stress flag - crash-news attention passed the 22 Oct
    weak-points study for trend rules. Counts only while the file is under 6 hours old."""
    try:
        d = json.load(open(NEWS))
        if not d.get("shock_mode"):
            return None
        at = datetime.strptime(str(d.get("as_of", ""))[:16], "%Y-%m-%d %H:%M")
        if (_now_ist().replace(tzinfo=None) - at).total_seconds() > NEWS_HOURS * 3600:
            return None
        return str(d.get("headline") or "BIG NEWS")[:90]
    except Exception:
        return None


def _flags(rows, group, rg) -> dict:
    """Stress flags from the weak-points study (22 Oct): volatility stress and global risk-off passed out of sample for trend rules.
    (Crash-news attention also passed but has no live feed here.)"""
    out = {"vol_stress": False, "risk_off": False, "notes": []}
    if group in ("crypto", "metals"):
        if rg.get("vol") == "Hot":
            out["vol_stress"] = True; out["notes"].append("own volatility Hot")
    else:
        v = _vw(rows.get("India VIX"))
        if rg.get("vol") == "Hot" or v == "Hot":
            out["vol_stress"] = True; out["notes"].append("Nifty volatility Hot" if rg.get("vol") == "Hot" else "India VIX Hot")
    down = [r.split("|")[1] for r in RISK_OFF_ROWS if _tw(rows.get(r)) == "Down"]
    if len(down) >= 2:
        out["risk_off"] = True; out["notes"].append("risk-off: " + ", ".join(down) + " in a Down trend")
    ns = _news_shock()
    out["news_shock"] = bool(ns)
    if ns:
        out["notes"].append("news shock: " + ns)
    out["n"] = int(out["vol_stress"]) + int(out["risk_off"]) + int(out["news_shock"])
    return out


def _trading_day(d) -> bool:
    try:
        import nsecal
        return bool(nsecal.is_trading_day(d))
    except Exception:
        return d.weekday() < 5


def _ban() -> list:
    if time.time() - _BAN["t"] < 1800:
        return _BAN["syms"]
    _BAN["t"] = time.time()
    try:
        import optlab
        b = optlab.ban() or {}
        _BAN["syms"] = list(b.get("syms") or []); _BAN["for"] = b.get("for"); _BAN["err"] = None
    except Exception as e:
        _BAN["err"] = f"{type(e).__name__}: {e}"[:120]
    return _BAN["syms"]


def _lot(key):
    if key in _LOTS:
        return _LOTS[key]
    lot = None
    try:
        if key in INDEX_KEYS:
            import dhan_live as DL
            for c in DL.futures_contracts():
                if c.get("underlying") == key and c.get("lot_size"):
                    lot = int(c["lot_size"]); break
            lot = lot or LOTS_FALLBACK.get(key)
        else:
            import fnoflow as FF
            fs = (FF.universe().get(key) or {}).get("futs") or []
            lot = int(fs[0][2]) if fs and fs[0][2] else None
    except Exception:
        lot = LOTS_FALLBACK.get(key)
    if lot:
        _LOTS[key] = lot
    return lot


def _size(group, key, entry, half=False):
    if group in ("crypto", "metals"):          # v3.7: metals on USDT perps, same 100 USDT x 5 paper size
        m = CRYPTO_MARGIN * (0.5 if half else 1.0)
        n = m * CRYPTO_LEV
        return {"qty": n / entry, "lots": None, "notional": n, "margin": m, "lev": CRYPTO_LEV, "ccy": "$",
                "cost_unit": (CRYPTO_COST + 2 * SLIP_PCT[group]) * entry,
                "size_text": (f"{n:.0f} USDT paid in full (no leverage)" if CRYPTO_LEV == 1 else f"{m:.0f} USDT x {CRYPTO_LEV} = {n:.0f} USDT")
                             + (" · perp (Hyperliquid xyz)" if group == "metals" else "")}
    lot = _lot(key)
    if not lot:
        return None
    q = lot * LOTS_N
    n = q * entry
    mp = MARGIN_EST[group]
    return {"qty": q, "lots": LOTS_N, "notional": n, "margin": n * mp, "lev": round(1 / mp, 1), "ccy": "₹",
            "cost_unit": (COST_PTS[key] + 2 * SLIP_PTS.get(key, 1.0)) if key in COST_PTS else (STK_COST + 2 * SLIP_PCT["india_stk"]) * entry,
            "size_text": f"{LOTS_N} lots x {lot} = {q} units · margin ≈ {mp*100:.0f} %"}


def _pnl(t, px):
    sd = 1 if t["side"] == "long" else -1
    return round((sd * (px - t["entry"]) - t["cost_unit"]) * t["qty"], 2)


def _r(t, pnl):
    rm = t.get("risk_money")
    return round(pnl / rm, 3) if rm else None


def _pf(xs):
    w = sum(x for x in xs if x > 0); l = -sum(x for x in xs if x <= 0)
    return round(w / l, 2) if l > 0 else None


def _alert(st, kind, text, now):
    st["alerts"].append({"id": f"{int(time.time()*1000)}-{len(st['alerts'])}", "t": now.strftime("%Y-%m-%d %H:%M:%S"), "kind": kind, "text": text})
    st["alerts"] = st["alerts"][-80:]


def _lesson(t) -> str:
    r = t.get("r"); rg = t.get("regime") or {}
    with_trend = (t["side"] == "long" and rg.get("trend") == "Up") or (t["side"] == "short" and rg.get("trend") == "Down")
    ctx = f"daily trend {rg.get('trend') or 'n/a'}, volatility {rg.get('vol') or 'n/a'}"
    try:
        mins = (datetime.strptime(str(t.get("closed"))[:16], "%Y-%m-%d %H:%M") - datetime.strptime(str(t.get("taken_at"))[:16], "%Y-%m-%d %H:%M")).total_seconds() / 60
        held = f"held {mins:.0f} min" if mins < 600 else f"held {mins/60:.0f} h"
    except Exception:
        held = "hold time unknown"
    if r is None:
        return f"Closed, {held}; {ctx}. No R available (rule's own pricing)."
    if r <= -0.9:
        return f"Full stop-out ({r:+.2f}R), {held}; taken {'with' if with_trend else 'not with'} the daily trend ({ctx})."
    if r >= 1.0:
        return f"Winner ({r:+.2f}R), {held}; taken {'with' if with_trend else 'not with'} the daily trend ({ctx})."
    return f"Small result ({r:+.2f}R), {held}; {ctx}."


def _rule_stats(closed):
    out = {}
    for t in closed:
        out.setdefault(t["rule"], []).append(t.get("r") if t.get("r") is not None else (1 if (t.get("pnl") or 0) > 0 else -1))
    return out


def _benched(closed) -> dict:
    b = {}
    for rule, rs in _rule_stats(closed).items():
        if len(rs) >= LIMITS["bench_n"]:
            pf = _pf(rs[-60:])
            if pf is not None and pf < LIMITS["bench_pf"]:
                b[rule] = f"{len(rs)} closed agent trades, PF {pf} < {LIMITS['bench_pf']}"
    return b


# v3.5: option / basket mirror trades had no risk_money, so their R was blank and their losses never reached the desk
# day stop. 1R for a mirror book = the rule's average losing trade (last 60 closed, at the agent's size); fallback below.
MIRROR_RM_FALLBACK = {"india_opt": 2500.0, "india_swing": 5000.0}   # per 1x of the rule's size, used until a rule has 5 losses


def _mirror_rm(rows, rule, group, mult):
    ls = [abs(_f(x.get("pnl"))) for x in rows if x.get("rule") == rule and x.get("status") == "closed"
          and _f(x.get("pnl")) is not None and _f(x.get("pnl")) < 0][-60:]
    base = sum(ls) / len(ls) if len(ls) >= 5 else MIRROR_RM_FALLBACK.get(group, 2500.0)
    return round(base * mult, 2), (f"avg of {len(ls)} losses" if len(ls) >= 5 else "fallback")


def _risk_used(open_):
    tot, by = 0.0, {}
    for t in open_:
        u = 0.5 if t.get("half") else 1.0
        tot += u; by[t["group"]] = by.get(t["group"], 0.0) + u
    return tot, by


def _brief(st, regs, now, title) -> dict:
    """A code-written brief in plain words: regime, stress, what the agent will and will not do, last session, open book."""
    L = []
    for n, rid in MKT_ROWS:
        r = regs.get(rid) or {}
        if r:
            L.append(f"{n}: trend {r.get('trend_state')}, volatility {r.get('vol_state')} (as of {r.get('as_of')})")
    notes = []
    fi = _flags(regs, "india_ix", _regime_of(regs, "NIFTY", "india_ix")); fc = _flags(regs, "crypto", _regime_of(regs, "BTC", "crypto"))
    notes.append(f"India stress flags: {fi['n']}" + (f" ({'; '.join(fi['notes'])})" if fi["notes"] else "") + (" - trend futures trades are skipped" if fi["n"] >= 2 else ""))
    notes.append(f"Crypto stress flags: {fc['n']}" + (f" ({'; '.join(fc['notes'])})" if fc["notes"] else "") + (" - trend longs skipped; shorts in a Down trend at half size" if fc["n"] >= 2 else " - half size" if fc["n"] == 1 else ""))
    for n, k, g in (("Nifty", "NIFTY", "india_ix"), ("BTC", "BTC", "crypto"), ("ETH", "ETH", "crypto"), ("SOL", "SOL", "crypto")):
        if _regime_of(regs, k, g)["trend"] == "Down":
            notes.append(f"{n} is in a Down trend: trend-following longs are blocked, shorts allowed")
    if not _trading_day(now.date()):
        notes.append("NSE is closed today: India desks take no new trades")
    if st.get("paused"):
        notes.append("Paused desks: " + ", ".join(st["paused"]))
    if st.get("bench"):
        notes.append("Benched rules: " + ", ".join(st["bench"]))
    upto = now.strftime("%Y-%m-%d")
    days = sorted({str(c.get("closed", ""))[:10] for c in st["closed"]
                   if (str(c.get("closed", ""))[:10] <= upto if title == "After-Close Brief" else str(c.get("closed", ""))[:10] < upto)})
    res = []
    if days:
        d = days[-1]
        for ccy in ("₹", "$"):
            xs = [c.get("pnl") or 0 for c in st["closed"] if str(c.get("closed", ""))[:10] == d and c.get("ccy") == ccy]
            if xs:
                res.append(f"{d}: {len(xs)} closed, net {sum(xs):+.0f} {ccy}")
    used, _ = _risk_used(st["open"])
    return {"title": title, "at": now.strftime("%Y-%m-%d %H:%M"), "markets": L, "notes": notes, "last_session": res,
            "book": f"{len(st['open'])} open trades, {used:.1f}R of {LIMITS['risk_total_r']:.0f}R risk budget in use"}


# ---------- one cycle ----------
def _cycle():
    _apply_books()
    rows, age = _read_log()
    st = _load_state()
    now = _now_ist()
    today = now.strftime("%Y-%m-%d")
    fun = st["funnel"].setdefault(today, {"seen": 0, "gate": 0, "limits": 0, "taken": 0, "skipped": 0})
    regs, reg_age = _regimes()
    by_sid = {_sid(r): r for r in rows}
    start = st["start"]
    tl = sys.modules.get("tradelog")           # phase 2: read signals faster - the single trade log is rewritten every 2 min, not 5
    if tl is not None and getattr(tl, "EVERY", 0) > 120:
        tl.EVERY = 120

    # 1) open agent trades: mark, close when the source rule closes
    keep = []
    for t in st["open"]:
        src = by_sid.get(t["sid"])
        mirror = t.get("mode") == "mirror"
        if src is None:
            miss = t.get("missing_since") or now.strftime("%Y-%m-%d %H:%M")
            t["missing_since"] = miss
            # 2026-11-19 fix: a hold-to-expiry mirror (index condor / strangle) is never closed on a "missing" source row before
            # its expiry settles (16:00 IST on the expiry date) - on 18 Nov the SENSEX 19 Nov condor vanished from trade_log.csv for
            # 30 min while the source stayed open, and Kairos booked a false -6,814 loss. Also: no "missing" close while the log is stale.
            exp = re.search(r"(\d{4}-\d{2}-\d{2})", str(t.get("key") or "")) if "held to expiry" in str(t.get("how") or "") else None
            hold = bool(exp) and now.strftime("%Y-%m-%d %H:%M") < exp.group(1) + " 16:00"
            if not hold and (age is not None and age <= 15) and (now - datetime.strptime(miss, "%Y-%m-%d %H:%M")).total_seconds() > 1800:
                px = t.get("now") or t.get("entry")
                t.update(status="closed", exit=px, exit_reason="source trade missing from the log for 30 min - closed at the last mark",
                         closed=now.strftime("%Y-%m-%d %H:%M"), pnl=(t.get("pnl_open") or 0.0) if mirror else _pnl(t, px))
                t["r"] = None if mirror else _r(t, t["pnl"])
                t["lesson"] = _lesson(t); st["closed"].append(t)
                _alert(st, "close", f"{t['market']} {t['side']} closed (source missing) {t['pnl']:+.2f} {t['ccy']}", now)
                continue
            keep.append(t); continue
        t.pop("missing_since", None)
        nw = _f(src.get("now"))
        if mirror:
            if _f(src.get("pnl_open")) is not None:
                t["pnl_open"] = round(t.get("mult", 1) * (_f(src.get("pnl_open")) - t.get("pnl0", 0.0)), 2)
            if nw:
                t["now"] = nw
        else:
            if nw:
                t["now"] = nw; t["pnl_open"] = _pnl(t, nw); t["r_open"] = _r(t, t["pnl_open"])
            if _f(src.get("stop")):
                t["stop"] = _f(src.get("stop"))
        if src.get("status") == "closed" and (mirror or _f(src.get("exit"))):
            px = _f(src.get("exit"))
            t.update(status="closed", exit=px, exit_reason=src.get("exit_reason") or "rule exit",
                     closed=src.get("closed_ist") or now.strftime("%Y-%m-%d %H:%M"))
            sr = _f(src.get("r"))
            if mirror:
                t["pnl"] = round(t.get("mult", 1) * ((_f(src.get("pnl")) or 0.0) - t.get("pnl0", 0.0)), 2)
                # v3.4: an option buy can win on the index (+0.81R) and still lose money (premium decay, spread) - keep the
                # index R as r_index and only use it as the trade's R when it has the same sign as the P&L
                t["r_index"] = sr
                if t.get("risk_money"):           # v3.5: money R from the book's own risk unit
                    t["r"] = round(t["pnl"] / t["risk_money"], 3)
                else:
                    t["r"] = sr if (sr is not None and (sr >= 0) == (t["pnl"] >= 0)) else None
            else:
                t["pnl"] = _pnl(t, px); t["r"] = _r(t, t["pnl"])
                if t["rule"] in PARTIAL_RULES and sr is not None and t.get("risk_money"):
                    t["pnl"] = round(sr * t["risk_money"], 2); t["r"] = round(sr, 3)
                    t["exit_reason"] = f"{t['exit_reason']} · booked by the rule's R ({sr:+.2f}R, includes its part exit at 1R)"
            t["lesson"] = _lesson(t)
            st["closed"].append(t)
            _alert(st, "close", f"{t['market']} {t['side']} closed {t['pnl']:+.2f} {t['ccy']}" + (f" ({t['r']:+.2f}R)" if t.get("r") is not None else ""), now)
        else:
            keep.append(t)
    st["open"] = keep

    # 2) score earlier skips against what the source trade then did
    keep_s = []
    for k in st["skips"]:
        src = by_sid.get(k["sid"])
        if src is not None and src.get("status") == "closed":
            sr, px = _f(src.get("r")), _f(src.get("exit"))
            if k.get("mode") == "mirror":
                sp = _f(src.get("pnl"))
                k["pnl"] = None if sp is None else round(k.get("mult", 1) * (sp - k.get("pnl0", 0.0)), 2)
                k["r"] = round(k["pnl"] / k["risk_money"], 3) if (k["pnl"] is not None and k.get("risk_money")) else sr
            elif k.get("qty") and px:
                k["pnl"] = _pnl(k, px); k["r"] = _r(k, k["pnl"])
                if k["rule"] in PARTIAL_RULES and sr is not None and k.get("risk_money"):
                    k["pnl"] = round(sr * k["risk_money"], 2); k["r"] = round(sr, 3)
            k["closed"] = src.get("closed_ist")
            st["skips_scored"].append(k)
        elif (now - datetime.strptime(k["t"][:16], "%Y-%m-%d %H:%M")).days > 45:
            continue
        else:
            keep_s.append(k)
    st["skips"] = keep_s
    st["skips_scored"] = st["skips_scored"][-1000:]

    # 3) new candidates
    def desk_today_r(desk):
        return sum((c.get("r") or 0) for c in st["closed"] if c["desk"] == desk and str(c.get("closed", ""))[:10] == today)

    def desk_entries_today(desk):
        return sum(1 for c in st["open"] + st["closed"] if c["desk"] == desk and str(c.get("taken_at", ""))[:10] == today)

    bench = _benched(st["closed"])
    st["bench"] = bench
    ban = None
    llm = None
    for r in rows:
        sid = _sid(r)
        if sid in st["seen"]:
            continue
        if r.get("status") == "closed":
            st["seen"][sid] = "closed-before-seen"; continue
        opened = str(r.get("opened_ist") or "")[:16]
        if opened < start:
            st["seen"][sid] = "before-start"; continue
        desk, fam, group, mode = SOURCES[r["rule"]]
        key, side = r.get("key"), r.get("side")
        entry_src, stop, now_px = _f(r.get("entry")), _f(r.get("stop")), _f(r.get("now"))
        fill = now_px or entry_src
        tgt = _num(r.get("target"))
        rg = _regime_of(regs, key, group)
        fl = _flags(regs, group, rg)
        fun["seen"] += 1
        checks, verdict, level, reason = [], "TAKE", "L5", ""

        def chk(name, ok, note, lvl):
            nonlocal verdict, level, reason
            checks.append({"name": name, "ok": bool(ok), "note": note, "level": lvl})
            if not ok and verdict == "TAKE":
                verdict, level, reason = "SKIP", lvl, f"{name}: {note}"

        def warn(name, note, lvl="L0"):
            checks.append({"name": name, "ok": False, "warn": True, "note": note + " (warning only)", "level": lvl})

        # ---- L0 gate
        chk("Data fresh", age is not None and age <= 15, f"trade log {age:.0f} min old" if age is not None else "no trade log", "L0")
        chk("Desk active", desk not in st["paused"], f"{desk} paused: {st['paused'].get(desk)}" if desk in st["paused"] else "desk running", "L0")
        _nn = str(r.get("market") or key or "").upper() in NO_NEW.get(r["rule"], set())   # 24 Nov: strict funnel
        _g, _gn = _ft_graduated(r["rule"])
        chk("Forward Test graduated", _g and not _nn, ("not graduated in Forward Test - open trades finish, no new entries" if _nn else _gn), "L0")
        hm = now.strftime("%H:%M")
        if group in ("india_ix", "india_stk"):
            chk("India session", _trading_day(now.date()) and "09:20" <= hm <= "15:00", f"{hm} IST (entries 09:20-15:00, NSE trading day)", "L0")
        elif group == "india_opt":
            # v3.4 (13 Nov review): judge the window on the rule's own open time - vcy_night opened 15:23, the agent saw it 15:27
            # and skipped it on "15:27 > 15:25". The rule's time must be 09:20-15:25 and the agent must act by 15:29.
            src_hm = opened[11:16] if len(opened) >= 16 else hm
            chk("India session", _trading_day(now.date()) and "09:20" <= src_hm <= "15:25" and hm <= "15:29",
                f"rule opened {src_hm}, now {hm} IST (option entries 09:20-15:25, taken by 15:29)", "L0")
        long_side = side == "long"
        if NO_LEVERAGE:                       # 2026-11-24 (Nikhil): no leverage - shorts and futures need margin
            nl_bad = (not long_side and mode != "mirror") or (mode == "futures" and group in ("india_ix", "india_stk"))
            chk("No leverage", not nl_bad, ("shorts need margin" if not long_side else "India futures need margin")
                + " - skipped (no leverage)" if nl_bad else "paid in full", "L0")
        bad_trend = fam == "trend" and long_side and rg["trend"] == "Down" and mode == "futures"
        chk("Regime", not bad_trend, f"daily trend {rg['trend'] or 'n/a'} · volatility {rg['vol'] or 'n/a'}"
            + (" - trend longs are skipped in a Down trend" if bad_trend else ""), "L0")
        try:
            lag = (now.date() - datetime.strptime(str(rg.get("as_of"))[:10], "%Y-%m-%d").date()).days
        except Exception:
            lag = None
        if lag is not None and lag > (2 if group == "crypto" else 4):
            warn("Regime fresh", f"regime read is {lag} days old")
        half = False
        fnote = f"{fl['n']} flag(s)" + (": " + "; ".join(fl["notes"]) if fl["notes"] else "")
        # 22 Nov 2026 (Nikhil, Kairos Desk review: "yes"): stress flags no longer block a SHORT when the market's daily trend is Down -
        # the flags (volatility Hot, risk-off) describe exactly the market a trend short is built for. Such a short is taken at
        # HALF size while 2+ flags are up. Longs and other trends: unchanged (2 flags = skip).
        short_ok = (not long_side) and rg["trend"] == "Down"
        if fam == "trend" and mode == "futures":
            chk("Stress flags", fl["n"] < 2 or short_ok, fnote + (" - short in a Down trend: allowed at half size" if fl["n"] >= 2 and short_ok
                                                                  else " - 2 flags = skip" if fl["n"] >= 2 else ""), "L0")
            if group in ("crypto", "metals"):
                half = fl["n"] == 1 or (fl["n"] >= 2 and short_ok)
            elif fl["n"] == 1:
                warn("Stress", "1 stress flag; India lots cannot be halved (min 2), full size kept")
        elif fl["n"]:
            checks.append({"name": "Stress flags", "ok": True, "note": fnote + " - recorded only for this rule family", "level": "L0"})
        if group == "india_stk":
            if ban is None:
                ban = _ban()
            chk("F&O ban list", key not in ban, f"{key} is in the F&O ban list" if key in ban else f"not banned ({len(ban)} names in the ban)", "L0")
        if r["rule"] in TESTED_MKTS:
            tm = TESTED_MKTS[r["rule"]]
            chk("Tested market", str(key).upper() in tm or "*" in tm, f"{key} {'is' if str(key).upper() in tm else 'is not'} in the tested markets ({', '.join(sorted(tm))})", "L0")
        chk("Rule record", r["rule"] not in bench, f"benched: {bench.get(r['rule'])}" if r["rule"] in bench else "rule not benched", "L0")
        # ---- L2-L3
        try:
            mins = (now - datetime.strptime(opened, "%Y-%m-%d %H:%M")).total_seconds() / 60
        except Exception:
            mins = 1e9
        chk("Fresh signal", mins <= LIMITS["fresh_min"][group], (f"rule opened {mins:.0f} min ago (max {LIMITS['fresh_min'][group]})" if mins < 1e8
            else "the signal has no open time, so its freshness cannot be checked"), "L2")   # 2026-11-23: wording only (was "1000000000 min ago")
        sz = None
        if mode == "futures":
            chk("Prices", bool(fill and stop), f"fill {fill} · stop {stop}", "L2")
            sz = _size(group, key, fill, half=half) if fill else None
            chk("Lot size", sz is not None, sz["size_text"] if sz else "no futures lot found for this name", "L2")
            if fill and stop:
                sd = 1 if long_side else -1
                alive = sd * (fill - stop) > 0
                chk("Stop not hit", alive, f"fill {fill} vs stop {stop}", "L3")
                if tgt and sz and alive:
                    rew = sd * (tgt - fill) - sz["cost_unit"]; rsk = sd * (fill - stop) + sz["cost_unit"]
                    rr = rew / rsk if rsk > 0 else 0
                    chk("Reward:risk", rr >= LIMITS["min_rr"], f"{rr:.2f} after costs (min {LIMITS['min_rr']})", "L3")
                elif not tgt:
                    checks.append({"name": "Reward:risk", "ok": True, "note": "rule exits by trail / time - no fixed target", "level": "L3"})
        else:
            checks.append({"name": "Mirror book", "ok": True, "note": f"rule's instrument and bid / ask pricing, {MIRROR_MULT.get(group, 1)}x its size, entered at the mark when seen: " + str(r.get("instrument") or "")[:110], "level": "L2"})
        # ---- v3.3 (13 Nov, Nikhil: "Give this input to our AI trading agent"): cross-exchange order books (app/xbooks.py) for crypto.
        # Context only - walls showed no edge alone - so it is a warning in the checks, recorded for later study, and fed to Claude.
        book = _book_ctx(key, side, fill, stop, tgt) if group == "crypto" else None
        if book:
            checks.append({"name": "Order book", "ok": not book["warn"], "warn": True, "note": book["note"] + " (context only)", "level": "L3"})
        # ---- v3.6 (13 Nov, Nikhil: "orderflow ... which events overlap and or sequentially fit in .. for kairos to make a decision to
        # trade or not"): the order-flow study's scenarios (singles, contexts, overlaps, sequences) that fired in the last 2 bars on this
        # market (app/kflow.py). Gate only on a scenario the study rates Strong for 2+ runs, against the trade; the rest is context.
        flow = _flow_ctx(key, side, now) if group != "india_swing" else None
        if flow:
            if flow.get("gate") and mode == "futures":
                chk("Order flow", False, flow["note"], "L3")
            else:
                checks.append({"name": "Order flow", "ok": not (flow.get("promising_against") or flow.get("strong_against")), "warn": True,
                               "note": flow["note"] + " (context only)", "level": "L3"})
        if verdict == "TAKE":
            fun["gate"] += 1
        # ---- hard limits
        used, byg = _risk_used(st["open"])
        unit = 0.5 if half else 1.0
        chk("Risk budget", used + unit <= LIMITS["risk_total_r"], f"{used:.1f}R open + {unit:.1f}R (cap {LIMITS['risk_total_r']:.0f}R)", "Limits")
        chk("Group budget", byg.get(group, 0.0) + unit <= LIMITS["risk_group_r"], f"{byg.get(group, 0.0):.1f}R open in {group} + {unit:.1f}R (cap {LIMITS['risk_group_r']:.0f}R)", "Limits")
        if mode == "futures":         # v3.10 (16 Nov, Nikhil: "same trade twice"): svb + svb_tr share one entry signal (only the exit differs),
            dup = [t for t in st["open"] if t.get("mode") == "futures" and str(t.get("key")) == str(key)]     # so TMPV was taken twice
            chk("One position per market", not dup, (f"already holding {key} {dup[0]['side']} via {dup[0]['rule']}" if dup
                else f"no open position in {key}"), "Limits")
        same = sum(1 for t in st["open"] if t["group"] == group and t["side"] == side)
        chk("Same direction", same < LIMITS["max_same_dir"], f"{same} {side} open in {group} (max {LIMITS['max_same_dir']})", "Limits")
        n_e = desk_entries_today(desk)
        chk("Entries today", n_e < LIMITS["max_entries_desk_day"], f"{n_e} of {LIMITS['max_entries_desk_day']} on {desk}", "Limits")
        dr = desk_today_r(desk)
        chk("Day stop", dr > LIMITS["day_stop_r"], f"{desk} today {dr:+.2f}R (stop {LIMITS['day_stop_r']}R)", "Limits")
        chk("Paper only", True, "no broker call exists in this module", "Limits")
        if verdict == "TAKE":
            fun["limits"] += 1

        dec = {"id": sid, "t": now.strftime("%Y-%m-%d %H:%M:%S"), "desk": desk, "rule": r["rule"], "rule_label": r.get("rule_label"),
               "key": key, "market": r.get("market") or key, "side": side, "verdict": verdict, "level": level, "mode": mode,
               "reason": reason or ("all checks passed" + (" · half size (stress flags)" if half else "")), "checks": checks,
               "state": rg, "flags": fl, "book": book, "flow": flow,
               "src": {"entry": entry_src, "stop": stop, "target": r.get("target"), "opened": opened, "why": (r.get("why_taken") or "")[:300],
                       "how": (r.get("how_it_exits") or "")[:300], "instrument": (r.get("instrument") or "")[:200]}}
        _log_decision(dec)
        if verdict == "TAKE":                     # optional Claude agent graph - Record Only, in the background, never changes the verdict
            try:
                if llm is None:
                    llm = _llm_mod()
                if llm.enabled():
                    les = [{"market": c.get("market"), "side": c.get("side"), "r": c.get("r"), "pnl": c.get("pnl"), "ccy": c.get("ccy"),
                            "closed": c.get("closed"), "lesson": c.get("lesson")}
                           for c in st["closed"] if c.get("rule") == r["rule"] and c.get("lesson")][-20:]
                    threading.Thread(target=_review_bg, args=(llm, dec, les), name="aidesk-llm", daemon=True).start()
            except Exception as e:
                S["llm_err"] = f"{type(e).__name__}: {e}"[:160]
        st["seen"][sid] = verdict
        base = {"sid": sid, "desk": desk, "group": group, "mode": mode, "rule": r["rule"], "rule_label": r.get("rule_label"), "key": key,
                "market": r.get("market") or key, "side": side, "regime": rg, "flags_n": fl["n"], "flow": (flow or {}).get("tag")}
        if verdict == "TAKE":
            fun["taken"] += 1
            if mode == "futures":
                t = {**base, "entry": fill, "entry_src": entry_src, "stop": stop, "stop0": stop, "target": r.get("target"), "qty": sz["qty"],
                     "lots": sz["lots"], "notional": round(sz["notional"], 2), "margin": round(sz["margin"], 2), "lev": sz["lev"], "ccy": sz["ccy"],
                     "cost_unit": sz["cost_unit"], "size_text": sz["size_text"], "half": half,
                     "risk_money": round(abs(fill - stop) * sz["qty"] + sz["cost_unit"] * sz["qty"], 2)}
            else:
                mult = MIRROR_MULT.get(group, 1)
                rm, rm_how = _mirror_rm(rows, r["rule"], group, mult)
                t = {**base, "entry": entry_src, "entry_src": entry_src, "stop": stop, "target": r.get("target"), "qty": None, "lots": None,
                     "notional": None, "margin": None, "lev": None, "ccy": r.get("ccy") or "₹", "cost_unit": 0.0, "mult": mult,
                     "pnl0": _f(r.get("pnl_open")) or 0.0,      # the rule's mark when the agent came in = the agent's own entry
                     "size_text": (f"{mult} lots · " if group == "india_opt" else "rule's size · ") + str(r.get("instrument") or "")[:90],
                     "half": False, "risk_money": rm, "risk_how": rm_how}
            t.update(taken_at=now.strftime("%Y-%m-%d %H:%M"), opened_src=opened, status="open", now=fill,
                     pnl_open=0.0, how=(r.get("how_it_exits") or "")[:200])
            st["open"].append(t)
            _alert(st, "take", f"TAKE {t['market']} {side} · {desk} · {_rule_name(r['rule'])}", now)
        else:
            fun["skipped"] += 1
            k = {**base, "t": now.strftime("%Y-%m-%d %H:%M"), "level": level, "reason": reason}
            szs = sz or (_size(group, key, fill) if (mode == "futures" and fill) else None)
            if mode == "futures" and szs and fill and stop:
                k.update(entry=fill, qty=szs["qty"], cost_unit=szs["cost_unit"], ccy=szs["ccy"],
                         risk_money=round(abs(fill - stop) * szs["qty"] + szs["cost_unit"] * szs["qty"], 2))
            else:
                k.update(ccy=r.get("ccy") or "₹", mult=MIRROR_MULT.get(group, 1), pnl0=_f(r.get("pnl_open")) or 0.0,
                         risk_money=_mirror_rm(rows, r["rule"], group, MIRROR_MULT.get(group, 1))[0] if mode == "mirror" else None)
            st["skips"].append(k)

    # 4) desk-level alerts, briefs, snapshot, backup
    for d in DESKS:
        if desk_today_r(d) <= LIMITS["day_stop_r"] and st.setdefault("daystop_alert", {}).get(d) != today:
            st["daystop_alert"][d] = today
            _alert(st, "daystop", f"{d}: day stop hit ({desk_today_r(d):+.2f}R) - no more entries today", now)
    stale = age is None or age > 15
    if stale and not st.get("stale_alert"):
        st["stale_alert"] = True; _alert(st, "stale", "Trade log is stale - the agent is not taking new trades", now)
    if not stale:
        st["stale_alert"] = False
    hm = now.strftime("%H:%M")
    bd = st["briefs"].setdefault(today, {})
    if "morning" not in bd and hm >= "08:30":
        bd["morning"] = _brief(st, regs, now, "Morning Brief")
    if "close" not in bd and hm >= "15:45":
        bd["close"] = _brief(st, regs, now, "After-Close Brief")
    if now.weekday() == 6 and hm >= "18:00" and st.get("weekly_done") != today:
        st["weekly_done"] = today
        try:
            wk = {"week": _week(st["closed"], st["skips_scored"], now), "drawdown": _drawdown(st["closed"]),
                  "claude": _claude_score(st["closed"], st["skips_scored"]), "at": now.strftime("%Y-%m-%d %H:%M")}
            os.makedirs(os.path.join(OUT, "weekly"), exist_ok=True)
            with open(os.path.join(OUT, "weekly", f"week_{today}.json"), "w") as f:
                json.dump(wk, f, indent=1, default=str)
            _alert(st, "week", f"Weekly summary ready: {wk['week']['n']} closed agent trades this week", now)
        except Exception as e:
            S["week_err"] = str(e)[:120]
    for k in sorted(st["briefs"])[:-5]:
        st["briefs"].pop(k, None)
    for k in sorted(st["funnel"])[:-30]:
        st["funnel"].pop(k, None)
    st["closed"] = st["closed"][-2000:]
    st["at"] = now.strftime("%Y-%m-%d %H:%M:%S"); st["feed_age_min"] = None if age is None else round(age, 1)
    st["regime_age_min"] = None if reg_age is None else round(reg_age, 1)
    _save_state(st)
    S["cycle_at"] = st["at"]
    if time.time() - S["snap_t"] >= 300:           # market-state snapshot for replay + state backup
        S["snap_t"] = time.time()
        try:
            os.makedirs(os.path.join(OUT, "snapshots"), exist_ok=True)
            snap = {"at": st["at"], "feed_age_min": st["feed_age_min"], "regime_age_min": st["regime_age_min"], "open": len(st["open"]),
                    "regime": {n: {k: (regs.get(rid) or {}).get(k) for k in ("trend_state", "vol_state", "as_of")} for n, rid in MKT_ROWS}}
            with open(os.path.join(OUT, "snapshots", f"{today}.jsonl"), "a") as f:
                f.write(json.dumps(snap) + "\n")
            bdir = os.path.join(OUT, "backup"); os.makedirs(bdir, exist_ok=True)
            bf = os.path.join(bdir, f"state_{today}.json")
            if not os.path.exists(bf) or time.time() - os.path.getmtime(bf) > 3600:
                shutil.copyfile(STATE, bf)
        except Exception as e:
            S["snap_err"] = str(e)[:120]


REV = os.path.join(OUT, "reviews.jsonl")
_LLM: dict = {"mt": None}


def _flow_ctx(key, side, now):
    """v3.6: order-flow read for one signal (app/kflow.py). Slim copy for the decision log; None if unavailable."""
    try:
        import kflow
        r = kflow.read(key, side, now.replace(tzinfo=None))
        keep = ("mkt", "scope", "tag", "gate", "stale", "note", "events_age_min", "study_at")
        out = {k: r.get(k) for k in keep}
        for k in ("strong_against", "strong_for", "promising_against", "promising_for"):
            out[k] = [{a: x[a] for a in ("tf", "label", "side", "verdict", "streak", "net_bp", "at")} for x in (r.get(k) or [])][:5]
        out["items"] = [{a: x[a] for a in ("tf", "sc", "side", "rel", "verdict", "at")} for x in r.get("items", [])][:12]
        out["n_items"] = len(r.get("items", []))
        return out
    except Exception as e:
        S["flow_err"] = f"{type(e).__name__}: {e}"[:160]
        return None


def _book_ctx(key, side, entry, stop, target):
    """Cross-exchange resting orders for this coin from the Exchange Order Books engine (11 spot + 6 perp venues, +/-3 %).
    Big walls between entry and target (in the way) and between stop and entry (behind the trade), plus the 1 % imbalance."""
    try:
        import importlib
        import sys as _s
        X = _s.modules.get("xbooks") or importlib.import_module("xbooks")
        d = (X.S.get("coins") or {}).get(str(key).upper())
        if not d or not entry:
            return None
        age = (_now_ist() - datetime.strptime(d["at"], "%Y-%m-%d %H:%M:%S")).total_seconds() / 60
        if age > 5:
            return {"warn": False, "note": f"book snapshot {age:.0f} min old - not used", "age_min": round(age, 1)}
        sd = 1 if side == "long" else -1
        tgt = target if target else entry * (1 + sd * 0.02)
        lab = {k: l for k, l, _, _ in X.VENUES}
        walls = lambda sideb: [w for typ in ("spot", "perp") for w in d.get(f"{typ}_{sideb}") or []]
        against = [w for w in walls("ask" if sd > 0 else "bid") if min(entry, tgt) < w["p"] < max(entry, tgt)]
        behind = [w for w in walls("bid" if sd > 0 else "ask") if stop and min(entry, stop) < w["p"] < max(entry, stop)]
        big_a = max(against, key=lambda w: w["usd"], default=None)
        big_b = max(behind, key=lambda w: w["usd"], default=None)
        imb = (d.get("sum") or {}).get("spot", {}).get("imb1")
        pimb = (d.get("sum") or {}).get("perp", {}).get("imb1")
        top = max([w["usd"] for w in walls("bid") + walls("ask")] or [1])
        warn = bool(big_a and big_a["usd"] >= 0.5 * top and (not big_b or big_a["usd"] > 2 * big_b["usd"]))
        f = lambda w: f"${w['usd'] / 1e6:.1f}M at {w['p']:g} ({lab.get(w['v'], w['v'])}{' perp' if w['v'].endswith('_p') else ''})"
        if imb is None:
            note = (f"in the way: {f(big_a)}" if big_a else "no big wall before the target") + " · " + (f"behind: {f(big_b)}" if big_b else "no big wall behind the trade")
        else:
            note = (f"in the way: {f(big_a)}" if big_a else "no big wall before the target") + " · " +                    (f"behind: {f(big_b)}" if big_b else "no big wall behind the trade") + f" · spot bids vs asks within 1 %: {imb:+d} %"
        return {"warn": warn, "note": note, "age_min": round(age, 1), "mid": d.get("mid"), "imb1_spot": imb, "imb1_perp": pimb,
                "in_the_way": {k: big_a[k] for k in ("p", "usd", "v", "d")} if big_a else None,
                "behind": {k: big_b[k] for k in ("p", "usd", "v", "d")} if big_b else None,
                "zones_bid": (d.get("spot_bid_clusters") or [])[:3], "zones_ask": (d.get("spot_ask_clusters") or [])[:3]}
    except Exception as e:
        return {"warn": False, "note": f"order book unavailable ({type(e).__name__})"}


def _llm_mod():
    """app/agents/llm.py, reloaded when its file changes (so a new version needs no dashboard restart)."""
    import importlib
    m = importlib.import_module("agents.llm")
    try:
        mt = os.path.getmtime(m.__file__)
        if getattr(m, "_MT", None) != mt:
            m = importlib.reload(m)
            m._MT = mt
    except Exception:
        pass
    return m


def _review_bg(llm, dec, lessons=None):
    try:
        try:
            out = llm.review(dec, lessons=lessons or [])
        except TypeError:                          # an older llm.py without the lessons argument
            out = llm.review(dec)
        with open(REV, "a") as f:
            f.write(json.dumps({"id": dec["id"], "llm": out}, default=str) + "\n")
    except Exception as e:
        S["llm_err"] = f"{type(e).__name__}: {e}"[:160]


def _reviews() -> dict:
    try:
        with open(REV) as f:
            return {x["id"]: x["llm"] for x in (json.loads(l) for l in f.readlines()[-300:])}
    except Exception:
        return {}


def tick(force=False) -> bool:
    if S["busy"] or (not force and time.time() - S["t"] < EVERY):
        return False
    S["t"] = time.time(); S["busy"] = True
    try:
        with _LOCK:
            _cycle()
        S["err"] = None
    except Exception as e:
        S["err"] = f"{type(e).__name__}: {e}"[:200]
    finally:
        S["busy"] = False
    return True


def command(cmd: str) -> dict:
    """pause:<desk>[:reason] / resume:<desk> - the only human control; it can stop a desk's new entries, never open a trade."""
    parts = (cmd or "").split(":")
    if len(parts) < 2 or parts[1] not in DESKS:
        return {"ok": False, "err": "unknown desk"}
    with _LOCK:
        st = _load_state(); now = _now_ist()
        if parts[0] == "pause":
            st["paused"][parts[1]] = (parts[2] if len(parts) > 2 and parts[2] else "paused from the AI Desk") + f" · {now.strftime('%d %b %H:%M')}"
            _alert(st, "pause", f"{parts[1]} paused - no new entries (open trades still follow their exits)", now)
        elif parts[0] == "resume":
            st["paused"].pop(parts[1], None); _alert(st, "pause", f"{parts[1]} resumed", now)
        else:
            return {"ok": False, "err": "unknown command"}
        _save_state(st)
    return {"ok": True, "paused": st["paused"]}


# ---------- read side ----------
def _research_lane() -> list:
    """Every rule in the trade log that the agent does not take: its own record, kept apart from the agent's P&L."""
    if not os.path.exists(TLOG):
        return []
    by = {}
    with open(TLOG, newline="", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            if r.get("rule") in SOURCES:
                continue
            by.setdefault(r.get("rule"), []).append(r)
    out = []
    for rule, rs in by.items():
        cl = [r for r in rs if r.get("status") == "closed" and _f(r.get("pnl")) is not None]
        rr = [_f(r.get("r")) for r in cl if _f(r.get("r")) is not None]
        net = {}
        for r in cl:
            net[r.get("ccy") or "₹"] = round(net.get(r.get("ccy") or "₹", 0.0) + _f(r.get("pnl")), 2)
        base = rule
        for suf in ("_5", "_15", "_30", "_60", "_240"):
            if rule.endswith(suf) and rule.startswith("ofp_"):
                base = rule[: -len(suf)]
        q = RESEARCH_Q.get(rule) or RESEARCH_Q.get(base) or ("Queued", "Waiting for its MASTER_BACKTESTER run.")
        out.append({"rule": rule, "label": rs[-1].get("rule_label") or rule, "group": rs[-1].get("group"), "n": len(cl),
                    "open": sum(1 for r in rs if r.get("status") != "closed"), "win": round(100 * sum(1 for r in cl if _f(r.get("pnl")) > 0) / len(cl)) if cl else None,
                    # 22 Nov fix: PF from ONE currency (the one with most trades) - adding rupees and dollars gave PF 274 / 97
                    "pf": _pf([_f(r.get("pnl")) for r in cl if (r.get("ccy") or "₹") == max(net, key=lambda c: sum(1 for x in cl if (x.get("ccy") or "₹") == c))]) if net else None,
                    "net": net, "avg_r": round(sum(rr) / len(rr), 2) if rr else None,
                    "last": max((str(r.get("opened_ist") or "") for r in rs), default=""), "verdict": q[0], "note": q[1]})
    order = {"Passes on majors": 0, "Lead": 1, "Queued": 2, "Fails": 3}
    return sorted(out, key=lambda x: (order.get(x["verdict"], 2), -x["n"]))


def _plain(st, rows):
    out = {}
    for r in rows:
        if r.get("status") != "closed" or str(r.get("opened_ist") or "")[:16] < st["start"]:
            continue
        desk, fam, group, mode = SOURCES[r["rule"]]
        if mode == "mirror":
            p = _f(r.get("pnl"))
            if p is not None:
                out.setdefault((desk, r.get("ccy") or "₹"), []).append(p * MIRROR_MULT.get(group, 1))
            continue
        e, x = _f(r.get("entry")), _f(r.get("exit"))
        if not e or not x:
            continue
        sz = _size(group, r.get("key"), e)
        if not sz:
            continue
        p = _pnl({"side": r.get("side"), "entry": e, "qty": sz["qty"], "cost_unit": sz["cost_unit"]}, x)
        sr, st_ = _f(r.get("r")), _f(r.get("stop"))
        if r["rule"] in PARTIAL_RULES and sr is not None and st_:
            p = round(sr * (abs(e - st_) * sz["qty"] + sz["cost_unit"] * sz["qty"]), 2)
        out.setdefault((desk, sz["ccy"]), []).append(p)
    return out


def _drawdown(closed) -> dict:
    """Worst peak-to-trough fall of the closed agent book, per currency, in money and in R (trade order by close time)."""
    out = {}
    for ccy in ("₹", "$"):
        cc = sorted([c for c in closed if c.get("ccy") == ccy and c.get("pnl") is not None], key=lambda c: str(c.get("closed", "")))
        eq = pk = dd = 0.0; eqr = pkr = ddr = 0.0
        for c in cc:
            eq += c["pnl"]; pk = max(pk, eq); dd = min(dd, eq - pk)
            if c.get("r") is not None:
                eqr += c["r"]; pkr = max(pkr, eqr); ddr = min(ddr, eqr - pkr)
        out[ccy] = {"max_dd": round(dd, 2), "now_dd": round(eq - pk, 2), "max_dd_r": round(ddr, 2), "n": len(cc)}
    return out


def _outcome(c):
    """+1 / -1 result and R (R when the trade has one)."""
    return (1 if (c.get("pnl") or 0) > 0 else 0), c.get("r")


def _claude_score(closed, skips_scored) -> dict:
    """How good were the Claude graph's calls? Only trades the code agent took are reviewed, so 'Claude said skip' means
    'the code agent took it and Claude would not have'. Calibration: the manager's confidence against how often trades won."""
    rv = _reviews()
    rows = []
    for c in closed:
        L = rv.get(c.get("sid"))
        if not L:
            continue
        dp = L.get("deep") or {}
        win, r = _outcome(c)
        rows.append({"call": dp.get("call"), "approve": dp.get("approve"), "conf": dp.get("confidence"), "win": win, "r": r,
                     "desk": c.get("desk"), "rule": c.get("rule")})

    def grp(xs):
        rs = [x["r"] for x in xs if x["r"] is not None]
        return {"n": len(xs), "win": round(100 * sum(x["win"] for x in xs) / len(xs)) if xs else None,
                "avg_r": round(sum(rs) / len(rs), 2) if rs else None}

    by_call = {k: grp([x for x in rows if x["call"] == k]) for k in ("take", "watch", "skip")}
    by_pm = {"approve": grp([x for x in rows if x["approve"] is True]), "reject": grp([x for x in rows if x["approve"] is False])}
    cal = []
    for lo, hi in ((0.0, 0.5), (0.5, 0.65), (0.65, 0.8), (0.8, 1.01)):
        xs = [x for x in rows if isinstance(x["conf"], (int, float)) and lo <= x["conf"] < hi]
        if xs:
            cal.append({"band": f"{int(lo*100)}–{min(100, int(hi*100))}%", "n": len(xs), "said": round(100 * sum(x["conf"] for x in xs) / len(xs)),
                        "won": round(100 * sum(x["win"] for x in xs) / len(xs))})
    good = by_call["take"]["n"] >= 10 and (by_call["skip"]["n"] + by_call["watch"]["n"]) >= 5
    verdict = "Too few reviewed trades to judge (needs 10 'take' and 5 'skip / watch' closed)."
    if good:
        t = by_call["take"]["avg_r"] or 0; o = [by_call[k]["avg_r"] for k in ("skip", "watch") if by_call[k]["avg_r"] is not None]
        verdict = ("Claude's 'take' calls did better than its 'skip / watch' calls - its view adds information."
                   if o and t > max(o) else "Claude's 'skip / watch' calls did as well or better - its view is not adding information yet.")
    return {"reviewed_closed": len(rows), "reviews_total": len(rv), "by_call": by_call, "by_pm": by_pm, "calibration": cal, "verdict": verdict}


def _week(closed, skips_scored, now) -> dict:
    """The last 7 days, per desk: closed agent trades, net, win, PF, R; and what the skips would have made."""
    since = (now - timedelta(days=7)).strftime("%Y-%m-%d %H:%M")
    cw = [c for c in closed if str(c.get("closed", "")) >= since]
    sw = [k for k in skips_scored if str(k.get("closed", "")) >= since and k.get("pnl") is not None]
    rows = []
    for d in DESKS:
        c = [x for x in cw if x["desk"] == d]; k = [x for x in sw if x["desk"] == d]
        if not c and not k:
            continue
        rs = [x["r"] for x in c if x.get("r") is not None]
        rows.append({"desk": d, "n": len(c), "win": round(100 * sum(1 for x in c if (x.get("pnl") or 0) > 0) / len(c)) if c else None,
                     "net": {ccy: round(sum(x.get("pnl") or 0 for x in c if x.get("ccy") == ccy), 2) for ccy in ("₹", "$")},
                     "pf": _pf([x.get("pnl") or 0 for x in c]), "sum_r": round(sum(rs), 2) if rs else None,
                     "skips": len(k), "skip_net": {ccy: round(sum(x["pnl"] for x in k if x.get("ccy") == ccy), 2) for ccy in ("₹", "$")}})
    return {"from": since[:10], "to": now.strftime("%Y-%m-%d"), "rows": rows, "n": len(cw),
            "net": {ccy: round(sum(x.get("pnl") or 0 for x in cw if x.get("ccy") == ccy), 2) for ccy in ("₹", "$")}}


def _baseline(taken, skipped, n_shuffle=1000):
    """Random-skip test: is the agent's choice of which trades to take better than taking the same number at random?"""
    pool = taken + skipped
    if len(taken) < 5 or len(skipped) < 3:
        return None
    rnd = random.Random(7); net = sum(taken); k = len(taken); ge = 0
    for _ in range(n_shuffle):
        if sum(rnd.sample(pool, k)) >= net:
            ge += 1
    return {"taken": k, "skipped": len(skipped), "agent_net": round(net, 2), "random_mean": round(sum(pool) / len(pool) * k, 2),
            "p_random_as_good": round(ge / n_shuffle, 3)}


def _rule_name(rule) -> str:
    """2026-11-24 (Nikhil: "Kairos is not showing proper strategy name - align everywhere"): plain name from app/deskview.py (one source)."""
    try:
        dv = sys.modules.get("deskview")
        if dv is None:
            import importlib
            dv = importlib.import_module("deskview")
        return dv.name(rule)
    except Exception:
        return str(rule)


def _names(rules) -> dict:
    return {r: _rule_name(r) for r in rules if r}


def api(force=False) -> dict:
    _apply_books()
    if force:
        tick(force=True)
    st = _load_state()
    rows, age = _read_log()
    now = _now_ist(); today = now.strftime("%Y-%m-%d")
    regs, reg_age = _regimes()
    mkts = [{"name": n, "trend": (regs.get(rid) or {}).get("trend_state"), "vol": (regs.get(rid) or {}).get("vol_state"),
             "as_of": (regs.get(rid) or {}).get("as_of")} for n, rid in MKT_ROWS]
    fi = _flags(regs, "india_ix", _regime_of(regs, "NIFTY", "india_ix")); fc = _flags(regs, "crypto", _regime_of(regs, "BTC", "crypto"))
    decs = []
    try:
        with open(DEC) as f:
            decs = [json.loads(x) for x in f.readlines()[-150:]][::-1]
        rv = _reviews()
        for x in decs:
            if x.get("id") in rv:
                x["llm"] = rv[x["id"]]
    except Exception:
        pass
    closed, open_ = st["closed"], st["open"]
    plain = _plain(st, rows)
    desks = []
    hm = now.strftime("%H:%M")
    for d in DESKS:
        o = [t for t in open_ if t["desk"] == d]; c = [t for t in closed if t["desk"] == d]
        group = next((v[2] for v in SOURCES.values() if v[0] == d), DESK_GROUP.get(d, ("", ""))[0])
        today_r = sum((t.get("r") or 0) for t in c if str(t.get("closed", ""))[:10] == today)
        status, why = "Running", ""
        if not any(v[0] == d for v in SOURCES.values()):
            status, why = ("Managing open trades" if o else "No Qualified Books"), "no qualified strategy for this desk yet - its candidates run in Kairos Lab"
        elif d in st["paused"]:
            status, why = "Paused", st["paused"][d]
        elif today_r <= LIMITS["day_stop_r"]:
            status, why = "Day stop hit", f"today {today_r:+.2f}R"
        elif age is None or age > 15:
            status, why = "Feed stale", "trade log older than 15 min"
        elif group in ("india_ix", "india_stk", "india_opt"):
            if not _trading_day(now.date()):
                status, why = "Market closed", "not an NSE trading day"
            elif not ("09:20" <= hm <= ("15:25" if group == "india_opt" else "15:00")):
                status, why = ("Managing open trades" if o else "Market closed"), "outside the entry window"
            elif group != "india_opt" and fi["n"] >= 2:
                status, why = "Stress skip", "; ".join(fi["notes"])
        elif group == "crypto" and fc["n"] >= 2:
            status, why = "Shorts only", "; ".join(fc["notes"]) + " - longs skipped; shorts in a Down trend at half size"
        elif group == "metals":
            status, why = "Running", "longs on 55-session breakouts only - quiet weeks are normal"
        rules = sorted(k for k, v in SOURCES.items() if v[0] == d)
        sc = {}
        for ccy in ("₹", "$"):
            a = [t["pnl"] for t in c if t.get("ccy") == ccy and t.get("pnl") is not None]
            p = plain.get((d, ccy), [])
            sk = [k["pnl"] for k in st["skips_scored"] if k["desk"] == d and k.get("ccy") == ccy and k.get("pnl") is not None]
            if a or p or sk:
                sc[ccy] = {"agent_n": len(a), "agent_net": round(sum(a), 2), "agent_pf": _pf(a), "plain_n": len(p), "plain_net": round(sum(p), 2),
                           "plain_pf": _pf(p), "skip_n": len(sk), "skip_net": round(sum(sk), 2), "baseline": _baseline(a, sk)}
        desks.append({"desk": d, "status": status, "why": why, "open": len(o), "closed": len(c), "today_r": round(today_r, 2), "rules": rules,
                      "score": sc, "mode": next((v[3] for v in SOURCES.values() if v[0] == d), DESK_GROUP.get(d, ("", "futures"))[1]),
                      "open_pnl": {ccy: round(sum(t.get("pnl_open") or 0 for t in o if t.get("ccy") == ccy), 2) for ccy in ("₹", "$")}})
    kp = {}
    for ccy in ("₹", "$"):
        cc = [t for t in closed if t.get("ccy") == ccy]
        kp[ccy] = {"open_pnl": round(sum(t.get("pnl_open") or 0 for t in open_ if t.get("ccy") == ccy), 2),
                   "today": round(sum(t.get("pnl") or 0 for t in cc if str(t.get("closed", ""))[:10] == today), 2),
                   "net": round(sum(t.get("pnl") or 0 for t in cc), 2), "n": len(cc),
                   "win": round(100 * sum(1 for t in cc if (t.get("pnl") or 0) > 0) / len(cc)) if cc else None,
                   "pf": _pf([t.get("pnl") or 0 for t in cc]),
                   "margin": round(sum(t.get("margin") or 0 for t in open_ if t.get("ccy") == ccy), 2),
                   "notional": round(sum(t.get("notional") or 0 for t in open_ if t.get("ccy") == ccy), 2)}
    used, byg = _risk_used(open_)
    rs = _rule_stats(closed)
    rules = []
    for rule, (desk, fam, group, mode) in SOURCES.items():
        xs = rs.get(rule, [])
        rules.append({"rule": rule, "desk": desk, "mode": mode, "n": len(xs), "pf": _pf(xs), "avg_r": round(sum(xs) / len(xs), 2) if xs else None,
                      "status": "Benched" if rule in (st.get("bench") or {}) else "Active" if len(xs) >= LIMITS["bench_n"] else f"Learning {len(xs)}/{LIMITS['bench_n']}"})
    lessons = [{"t": c.get("closed"), "market": c.get("market"), "rule": c.get("rule"), "side": c.get("side"), "r": c.get("r"), "text": c.get("lesson")}
               for c in closed[-25:] if c.get("lesson")][::-1]
    try:
        llm_state = _llm_mod().status()
    except Exception as e:
        llm_state = {"on": False, "why": f"{type(e).__name__}: {e}"[:100]}
    bd = st["briefs"].get(today) or {}
    return {"version": VERSION.format(llm="on (Record Only)" if llm_state.get("on") else "off"), "at": st.get("at"), "start": st.get("start"),
            "feed_age_min": None if age is None else round(age, 1), "regime_age_min": None if reg_age is None else round(reg_age, 1),
            "err": S.get("err"), "books": S.get("books"), "llm": {**llm_state, "err": S.get("llm_err")}, "markets": mkts, "flags": {"india": fi, "crypto": fc},
            "desks": desks, "kpi": kp, "risk": {"used": used, "cap": LIMITS["risk_total_r"], "by_group": byg, "group_cap": LIMITS["risk_group_r"]},
            "funnel": (st.get("funnel") or {}).get(today) or {"seen": 0, "gate": 0, "limits": 0, "taken": 0, "skipped": 0},
            "open": sorted(open_, key=lambda t: t.get("taken_at", ""), reverse=True),
            "closed": sorted(closed, key=lambda t: str(t.get("closed", "")), reverse=True)[:60],
            "skips_scored": sorted(st["skips_scored"], key=lambda k: str(k.get("closed", "")), reverse=True)[:40],
            "skips_open": len(st["skips"]), "decisions": decs[:100], "limits": LIMITS, "rules": rules, "lessons": lessons,
            "brief": bd.get("close") or bd.get("morning") or _brief(st, regs, now, "Live Brief"),
            "drawdown": _drawdown(closed), "claude_score": _claude_score(closed, st["skips_scored"]),
            "week": _week(closed, st["skips_scored"], now), "research": _research_lane(),
            "alerts": st["alerts"][-30:][::-1], "paused": st["paused"], "bench": st.get("bench") or {},
            "ban": {"n": len(_BAN["syms"]), "for": _BAN.get("for"), "err": _BAN.get("err")},
            "nse_open": _trading_day(now.date()), "now_ist": now.strftime("%Y-%m-%d %H:%M:%S"),
            "names": _names(set(SOURCES) | {x.get("rule") for x in open_ + closed[-60:] + decs[:100] if x.get("rule")})}   # 2026-11-24: plain names
