"""AMT x ORDER FLOW COMBINATIONS (2026-11-21, Nikhil: "add on AMT and add more testing scenarios, COMBINATIONS with Orderflow with AMT").

Idea: an order-flow pattern (absorption, exhaustion, stacked imbalances, trapped traders, finished / unfinished auctions, delta
divergence - app/ofpatterns.py, the same detector as the live chart) means more when it happens at the right AUCTION location
(yesterday's value edges, the initial balance edges, inside a multi-day bracket, on a trend day ...). Each combination below
is a rule written down 2026-11-21 BEFORE any result. Every combination is also run WITHOUT the AMT filter (same patterns,
same exits) so we can see whether the AMT context adds anything.

Test (study()): 12 months of real Binance footprint for BTC / ETH / SOL (app/ofhistory.py), 15-min bars, UTC-day sessions.
  * Context at the signal uses only bars up to and including the signal bar (yesterday's value from yesterday only).
  * Entry at the next bar's open (trapped traders: one bar later, because that pattern is confirmed by the next close).
  * Stop: beyond the signal bar's extreme by one price row; at least half the median bar range of the last 20 bars.
  * Target: fades -> yesterday's POC (or 2R if the POC is closer than 1R); 80 % rule -> the other edge of value;
    continuation -> 2R. Time stop 8 bars (2 hours), flat at the session end. Stop wins when a bar touches both.
  * Costs 14 bp round trip. One open trade per combination at a time.
  * Checks: 60+ trades, PF > 1 in the first 70 % and the last 30 % of dates, PF > 1 at 2x cost and without the best 3,
    60 % of quarters positive, AND the Benjamini-Hochberg q-value < 0.10 across all 11 combinations (many tests = more luck).
Forward (log_forward()): every market on the Orderflow tab - India, metals, alts included - records each combination it
shows, with the trade result by the same rules, in data_store/research/amt/combos/<market>.jsonl. That is the out-of-sample
record. RESEARCH ONLY. NO ORDERS. NOT ADVICE.
"""
from __future__ import annotations

import importlib
import json
import math
import os
import sys
from datetime import datetime, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, ".."))
OUT = os.path.join(ROOT, "data_store", "research", "amt")
STUDY = os.path.join(OUT, "combos_study.json")
FWD = os.path.join(OUT, "combos")
FWDV = {"base": FWD, "wm": os.path.join(OUT, "combos_wm")}
MB = os.path.join(os.path.dirname(os.path.dirname(ROOT)), "MASTER_BACKTESTER")
COST_BP = 14.0
MAX_BARS = 8
TF = 15
if HERE not in sys.path:
    sys.path.insert(0, HERE)

SELL = {("absorb", "short"), ("exhaust", "short"), ("finished", "short"), ("trapped", "short"), ("div", "short")}
BUY = {("absorb", "long"), ("exhaust", "long"), ("finished", "long"), ("trapped", "long"), ("div", "long")}
RESP = {"absorb", "exhaust", "finished"}


def _m():
    return importlib.import_module("amt"), importlib.import_module("ofpatterns")


# ============================================================ context at the signal bar
def ctx_at(sess, i, cfg, pv, phi, plo, bal, step, tf=TF):
    """AMT facts known at the close of sess[i]."""
    A, _ = _m()
    b = sess[i]
    upto = sess[:i + 1]
    vaw = (pv["vah"] - pv["val"]) if pv else 0
    tol = max(2 * step, 0.05 * vaw) if pv else 2 * step
    o = sess[0]["o"]
    ibx = A.ib(upto, cfg)
    ib_done = bool(ibx) and A.smin(b, cfg) >= A.IB_MIN - tf
    hi, lo = max(x["h"] for x in upto), min(x["l"] for x in upto)
    near = lambda lv: lv is not None and b["l"] - tol <= lv <= b["h"] + tol
    c = {"open_loc": A.open_location(o, pv, phi, plo) if pv else None, "tol": tol,
         "at_vah": near(pv["vah"]) if pv else False, "at_val": near(pv["val"]) if pv else False,
         "close": b["c"], "vah": pv["vah"] if pv else None, "val": pv["val"] if pv else None, "poc": pv["poc"] if pv else None,
         "ib_done": ib_done, "ibh": ibx["hi"] if ibx else None, "ibl": ibx["lo"] if ibx else None,
         "bal": (bal or {}).get("state")}
    c["at_ibh"] = ib_done and near(c["ibh"])
    c["at_ibl"] = ib_done and near(c["ibl"])
    c["ext_up"] = ib_done and hi > c["ibh"]
    c["ext_dn"] = ib_done and lo < c["ibl"]
    r = A.rule80(upto, cfg, pv) if pv else {}
    c["r80"] = r.get("state")
    c["r80_from"] = r.get("from")
    c["r80_target"] = r.get("target")
    return c


# ============================================================ the combinations (fixed 2026-11-21, before any result)
def _c1(e, c):    # responsive fade at the value edge on an inside-value open
    k = (e["pattern"], e["side"])
    if c["open_loc"] != "Inside Value":
        return None
    if k in SELL and c["at_vah"] and c["close"] <= c["vah"]:
        return "short"
    if k in BUY and c["at_val"] and c["close"] >= c["val"]:
        return "long"


def _c2(e, c):    # failed acceptance: opened outside value, back at the edge with responsive flow
    k = (e["pattern"], e["side"])
    ol = c["open_loc"] or ""
    if ol.startswith("Above") and k in SELL and c["at_vah"] and c["close"] < c["vah"]:
        return "short"
    if ol.startswith("Below") and k in BUY and c["at_val"] and c["close"] > c["val"]:
        return "long"


def _c3(e, c):    # initiative break of yesterday's value with stacked imbalances
    if e["pattern"] != "stack":
        return None
    if e["side"] == "long" and c["at_vah"] and c["close"] > c["vah"]:
        return "long"
    if e["side"] == "short" and c["at_val"] and c["close"] < c["val"]:
        return "short"


def _c4(e, c):    # range extension beyond the IB with stacked imbalances
    if e["pattern"] != "stack" or not c["ib_done"]:
        return None
    if e["side"] == "long" and c["at_ibh"] and c["close"] > c["ibh"]:
        return "long"
    if e["side"] == "short" and c["at_ibl"] and c["close"] < c["ibl"]:
        return "short"


def _c5(e, c):    # absorption at the IB edge (responsive)
    if e["pattern"] != "absorb" or not c["ib_done"]:
        return None
    if e["side"] == "long" and c["at_ibl"]:
        return "long"
    if e["side"] == "short" and c["at_ibh"]:
        return "short"


def _c6(e, c):    # trapped traders at the value edge
    if e["pattern"] != "trapped":
        return None
    if e["side"] == "long" and c["at_val"]:
        return "long"
    if e["side"] == "short" and c["at_vah"]:
        return "short"


def _c7(e, c):    # delta divergence at the value edge
    if e["pattern"] != "div":
        return None
    if e["side"] == "long" and c["at_val"]:
        return "long"
    if e["side"] == "short" and c["at_vah"]:
        return "short"


def _c8(e, c):    # multi-day balance: fade the bracket edge with responsive flow
    if c["bal"] != "Balance" or e["pattern"] not in RESP:
        return None
    if e["side"] == "short" and c["at_vah"]:
        return "short"
    if e["side"] == "long" and c["at_val"]:
        return "long"


def _c9(e, c):    # multi-day imbalance: stacked imbalances with the value trend
    if e["pattern"] != "stack":
        return None
    if c["bal"] == "Imbalance Up" and e["side"] == "long":
        return "long"
    if c["bal"] == "Imbalance Down" and e["side"] == "short":
        return "short"


def _c10(e, c):   # 80 % rule with order-flow confirmation inside value
    if c["r80"] != "Active":
        return None
    k = (e["pattern"], e["side"])
    inside = c["val"] <= c["close"] <= c["vah"]
    if c["r80_from"] == "above" and k in SELL and inside:
        return "short"
    if c["r80_from"] == "below" and k in BUY and inside:
        return "long"


def _c11(e, c):   # trend-day pullback: opened outside value, extended one way only, stacked imbalance with it
    if e["pattern"] != "stack" or not c["ib_done"]:
        return None
    ol = c["open_loc"] or ""
    if ol.startswith("Above") and c["ext_up"] and not c["ext_dn"] and e["side"] == "long":
        return "long"
    if ol.startswith("Below") and c["ext_dn"] and not c["ext_up"] and e["side"] == "short":
        return "short"


ALLP = {"absorb", "exhaust", "finished", "trapped", "div", "stack", "unfinished"}
COMBOS = [  # id, name, rule, patterns (for the "without AMT" run), exit kind, function
    ("C1", "Responsive Fade At The Value Edge", "Opened inside yesterday's value; a sell signal (absorption, exhaustion, finished high, trapped buyers, "
     "bear divergence) at yesterday's VAH closing at or below it -> short; mirror at VAL -> long. Target yesterday's POC.",
     {"absorb", "exhaust", "finished", "trapped", "div"}, "fade", _c1),
    ("C2", "Failed Acceptance Back Into Value", "Opened above (below) yesterday's value; a sell (buy) signal at VAH (VAL) closing back inside value "
     "-> short (long) toward the POC.", {"absorb", "exhaust", "finished", "trapped", "div"}, "fade", _c2),
    ("C3", "Initiative Break Of Value With Stacked Imbalances", "Stacked buy (sell) imbalances on the bar that closes above VAH (below VAL) "
     "-> long (short), 2R target.", {"stack"}, "cont", _c3),
    ("C4", "IB Range Extension With Stacked Imbalances", "After the first hour, stacked buy (sell) imbalances on the bar that closes above the IB "
     "high (below the IB low) -> long (short), 2R.", {"stack"}, "cont", _c4),
    ("C5", "Absorption At The IB Edge", "After the first hour, selling (buying) absorbed at the IB low (high) -> long (short) toward yesterday's POC.",
     {"absorb"}, "fade", _c5),
    ("C6", "Trapped Traders At The Value Edge", "Trapped sellers at VAL -> long; trapped buyers at VAH -> short; toward the POC.", {"trapped"}, "fade", _c6),
    ("C7", "Delta Divergence At The Value Edge", "Bull divergence at VAL -> long; bear divergence at VAH -> short; toward the POC.", {"div"}, "fade", _c7),
    ("C8", "Fade The Bracket Edge In Multi-Day Balance", "Value overlapped 3+ sessions (balance); absorption / exhaustion / finished auction at "
     "yesterday's VAH -> short, at VAL -> long; toward the POC.", {"absorb", "exhaust", "finished"}, "fade", _c8),
    ("C9", "Stacked Imbalances With The Multi-Day Value Trend", "Value (POC) rising 2+ sessions -> stacked buy imbalances -> long; falling -> "
     "stacked sell imbalances -> short; 2R.", {"stack"}, "cont", _c9),
    ("C10", "80 % Rule With Order-Flow Confirmation", "80 % rule active (opened outside value, two 30-min closes back inside) and a signal in the "
     "rule's direction inside value -> trade to the other edge of value.", {"absorb", "exhaust", "finished", "trapped", "div"}, "r80", _c10),
    ("C11", "Trend-Day Stacked Imbalance", "Opened above (below) value, first hour broken up (down) only, stacked buy (sell) imbalances -> long "
     "(short), 2R.", {"stack"}, "cont", _c11),
]
CID = {x[0]: x for x in COMBOS}


# ============================================================ trade simulation
def cost_of(key, price):
    """Round-trip cost in price units, the same as the order-flow study: Nifty 18 pts, Bank Nifty 45 pts, NSE stocks 10 bp,
    crypto / metals / energy 14 bp."""
    try:
        _, O = _m()
        if key in O.COST_PTS:
            return float(O.COST_PTS[key])
        if key not in O.MARKETS:
            return 10.0 / 1e4 * price
    except Exception:
        pass
    return COST_BP / 1e4 * price


MAKER_BP, TAKER_BP = 2.0, 5.0     # Binance USD-M regular fees per side (maker / taker), for the wide-stop maker variant
VARIANTS = {   # fixed 2026-11-21 before the variant was run (Nikhil: "yes" to the wider-stop + maker-fee test)
    "base": "Market entry at the next bar open; stop one row beyond the signal bar (at least half the median bar range); 14 bp round trip.",
    "wm": "Limit (maker) entry at the signal bar's close, filled only if the next bar trades there; stop = the wider of the signal-bar stop "
          "and 1 x ATR(20) from entry; costs maker 2 bp in, maker 2 bp out at the target, taker 5 bp out at the stop or time exit "
          "(crypto); India keeps its point costs.",
}


def trade(sess, i, side, kind, c, entry_shift=1, cost_mult=1.0, floor=None, key="", variant="base", atr=None):
    k = i + entry_shift
    if k >= len(sess):
        return None
    sd = 1 if side == "long" else -1
    b = sess[i]
    step = b.get("step") or 0
    if variant == "wm":
        e = sess[k - 1]["c"]                                    # limit at the close of the bar before entry
        if not (sess[k]["l"] <= e <= sess[k]["h"]):
            return None                                         # not filled
    else:
        e = sess[k]["o"]
    stop = (b["l"] - step) if sd > 0 else (b["h"] + step)
    risk = (e - stop) * sd
    if floor and risk < floor:
        risk = floor
        stop = e - sd * risk
    if variant == "wm" and atr and risk < atr:
        risk = atr
        stop = e - sd * risk
    if risk <= 0:
        return None
    tgt = None
    if kind == "fade" and c.get("poc") is not None and (c["poc"] - e) * sd >= risk:
        tgt = c["poc"]
    elif kind == "r80" and c.get("r80_target") is not None and (c["r80_target"] - e) * sd > 0:
        tgt = c["r80_target"]
    if tgt is None:
        tgt = e + sd * 2 * risk
    x, how, j = sess[min(len(sess) - 1, k + MAX_BARS - 1)]["c"], "time", min(len(sess) - 1, k + MAX_BARS - 1)
    for jj in range(k, min(len(sess), k + MAX_BARS)):
        bb = sess[jj]
        if (bb["l"] <= stop) if sd > 0 else (bb["h"] >= stop):
            x, how, j = stop, "stop", jj
            break
        if (bb["h"] >= tgt) if sd > 0 else (bb["l"] <= tgt):
            x, how, j = tgt, "target", jj
            break
    if variant == "wm" and (key not in _m()[1].COST_PTS) and key in _m()[1].MARKETS:
        cost = (MAKER_BP + (MAKER_BP if how == "target" else TAKER_BP)) / 1e4 * e
    else:
        cost = cost_of(key, e)
    return {"d": sess[0]["d"], "t": sess[i]["t"], "side": side, "entry": e, "stop": stop, "target": tgt, "exit": x, "how": how,
            "exit_idx": j, "R": ((x - e) * sd - cost * cost_mult) / risk, "R_raw": (x - e) * sd / risk, "cost_R": cost / risk}


def _atr(hist, n=20):
    h = hist[-(n + 1):]
    if len(h) < 2:
        return None
    tr = [max(b["h"] - b["l"], abs(b["h"] - a["c"]), abs(b["l"] - a["c"])) for a, b in zip(h, h[1:])]
    return sum(tr) / len(tr)


def _floor(hist):
    rs = sorted(x["h"] - x["l"] for x in hist[-20:])
    return 0.5 * rs[len(rs) // 2] if rs else None


# ============================================================ one session -> combo trades (and "without AMT" trades)
def session_trades(sess, prior, older, cfg, hist_bars, key, tf=TF, variant="base"):
    A, O = _m()
    pv = A.vprofile(prior) if prior else None
    if not pv:
        return {}, {}
    phi, plo = max(b["h"] for b in prior), min(b["l"] for b in prior)
    bal = A.balance(older + [prior])
    step = sess[-1].get("step") or 1.0
    ev = O.detect(sess, {"hist": hist_bars[-60:], "prior": pv}, key, tf)
    idx = {b["t"]: n for n, b in enumerate(sess)}
    ev = sorted([e for e in ev if e["d"] == sess[0]["d"] and e["t"] in idx], key=lambda e: idx[e["t"]])
    with_, without = {c[0]: [] for c in COMBOS}, {c[0]: [] for c in COMBOS}
    busy, busy0 = {c[0]: -1 for c in COMBOS}, {c[0]: -1 for c in COMBOS}
    for e in ev:
        i = idx[e["t"]]
        shift = 2 if e["pattern"] == "trapped" else 1
        c = ctx_at(sess, i, cfg, pv, phi, plo, bal, step, tf)
        fl = _floor(hist_bars + sess[:i + 1])
        at = _atr(hist_bars + sess[:i + 1]) if variant == "wm" else None
        for cid, _, _, pats, kind, fn in COMBOS:
            if e["pattern"] in pats and i + shift > busy0[cid]:
                t = trade(sess, i, e["side"], kind, c, shift, floor=fl, key=key, variant=variant, atr=at)
                if t:
                    t["pattern"] = e["pattern"]
                    without[cid].append(t)
                    busy0[cid] = t["exit_idx"]
            side = fn(e, c)
            if side and i + shift > busy[cid]:
                t = trade(sess, i, side, kind, c, shift, floor=fl, key=key, variant=variant, atr=at)
                if t:
                    t["pattern"] = e["pattern"]
                    with_[cid].append(t)
                    busy[cid] = t["exit_idx"]
    return with_, without


def coin_trades(coin, b5, tf=TF, variant="base"):
    A, O = _m()
    cfg = A.cfg_for(coin, "crypto")
    bars = O.merge(b5, tf, 0, base=5)
    S = [s for s in A.sessions(bars) if len(s) >= 0.94 * (1440 // tf)]
    W, N = {c[0]: [] for c in COMBOS}, {c[0]: [] for c in COMBOS}
    for i in range(1, len(S)):
        try:
            gap = (datetime.strptime(S[i][0]["d"], "%Y-%m-%d") - datetime.strptime(S[i - 1][0]["d"], "%Y-%m-%d")).days
        except Exception:
            gap = 1
        if gap != 1:
            continue
        hist = [b for s in S[max(0, i - 3):i] for b in s]
        w, n = session_trades(S[i], S[i - 1], S[max(0, i - 11):i - 1], cfg, hist, coin, tf, variant)
        for k in W:
            W[k] += [dict(t, coin=coin) for t in w.get(k, [])]
            N[k] += [dict(t, coin=coin) for t in n.get(k, [])]
    return W, N, len(S)


def _p_one_sided(rs):
    n = len(rs)
    if n < 10:
        return 1.0
    m = sum(rs) / n
    sd = math.sqrt(sum((r - m) ** 2 for r in rs) / (n - 1)) or 1e-9
    z = m / (sd / math.sqrt(n))
    return 0.5 * math.erfc(z / math.sqrt(2))


def _bh(ps):
    """Benjamini-Hochberg q-values in the input order."""
    n = len(ps)
    order = sorted(range(n), key=lambda i: ps[i])
    q = [1.0] * n
    prev = 1.0
    for rank in range(n, 0, -1):
        i = order[rank - 1]
        prev = min(prev, ps[i] * n / rank)
        q[i] = prev
    return q


TFS = (15, 30, 60)        # the live order-flow books' timeframes (fixed before results)


def study(coins=("BTC", "ETH", "SOL")):
    A, O = _m()
    H = importlib.import_module("ofhistory")
    b5 = {c: H.bars(c) for c in coins}
    rows, days, alld = [], 0, set()
    raw = {}
    for v, tf in [(v, tf) for v in VARIANTS for tf in TFS]:
        W, N = {c[0]: [] for c in COMBOS}, {c[0]: [] for c in COMBOS}
        for coin in coins:
            w, n, d = coin_trades(coin, b5[coin], tf, v)
            days = max(days, d)
            for k in W:
                W[k] += w[k]
                N[k] += n[k]
        raw[(v, tf)] = (W, N)
        alld |= {t["d"] for v in W.values() for t in v} | {t["d"] for v in N.values() for t in v}
    dates = sorted(alld)
    split = dates[int(0.7 * len(dates))] if dates else "9999"
    for v, tf in [(v, tf) for v in VARIANTS for tf in TFS]:
        W, N = raw[(v, tf)]
        for cid, name, rule, pats, kind, _ in COMBOS:
            s = A._stats(W[cid], split)
            s.setdefault("verdict", "NO TRADES")
            s0 = A._stats(N[cid], split)
            by_coin = {c: {"n": sum(1 for t in W[cid] if t["coin"] == c), "pf": A._pf([t["R"] for t in W[cid] if t["coin"] == c])} for c in coins}
            rows.append({"id": f"{cid}-{tf}" + ("" if v == "base" else "-" + v), "combo": cid, "tf": tf, "variant": v, "name": name, "rule": rule, "kind": kind, **s,
                         "p": _p_one_sided([t["R"] for t in W[cid]]),
                         "without": {"n": s0.get("n"), "pf": s0.get("pf"), "win": s0.get("win"), "avg": s0.get("avg"),
                                     "gross_pf": A._pf([t["R_raw"] for t in N[cid]])},
                         "gross_pf": A._pf([t["R_raw"] for t in W[cid]]),
                         "cost_R": round(sum(t["cost_R"] for t in W[cid]) / len(W[cid]), 2) if W[cid] else None, "by_coin": by_coin})
    qs = _bh([r["p"] for r in rows])
    for r, q in zip(rows, qs):
        r["q"] = round(q, 3)
        r["p"] = round(r["p"], 4)
        if r.get("verdict") == "PASSES" and q >= 0.10:
            r["verdict"] = "DOES NOT PASS"
            r["why"] = "passes the checks but not the many-tests correction (q >= 0.10)"
        a, b_ = r.get("gross_pf"), (r.get("without") or {}).get("gross_pf")
        r["lift"] = round(a - b_, 2) if a is not None and b_ is not None else None
    res = {"run": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"), "coins": list(coins), "days": days, "split": split,
           "first_day": dates[0] if dates else None, "last_day": dates[-1] if dates else None, "tests": rows, "n_tests": len(rows),
           "rules": "Footprint bars (Binance aggTrades) at 15, 30 and 60 min, UTC-day sessions; entry next bar open (trapped: one bar later); stop beyond the "
                    "signal bar by one row, at least half the median bar range; fades target yesterday's POC (else 2R), 80 % rule targets the "
                    "other value edge, continuation 2R; time stop 8 bars, flat at session end; stop wins ties; 14 bp round trip (variant wm: maker / taker fees, "
                    "1 x ATR stop, limit entry); one open trade "
                    f"per combination; 70/30 split, 2x cost, best 3 out, quarters, Benjamini-Hochberg q < 0.10 over all {len(rows)} tests."}
    os.makedirs(OUT, exist_ok=True)
    json.dump(res, open(STUDY, "w"), indent=1)
    try:
        os.makedirs(os.path.join(MB, "experiments", "amt_2026_11_21"), exist_ok=True)
        json.dump(res, open(os.path.join(MB, "experiments", "amt_2026_11_21", "combos_result.json"), "w"), indent=1)
        open(os.path.join(MB, "FINDINGS_amt_orderflow_combos.md"), "w").write(findings_md(res))
    except Exception:
        pass
    return res


def findings_md(res):
    T = res["tests"]
    np_ = sum(1 for t in T if t["verdict"] == "PASSES")
    L = [f"# FINDINGS - AMT x Order-Flow combinations on crypto majors ({res['run'][:10]})", "",
         f"**Verdict: {np_} of {len(T)} combinations pass on BTC / ETH / SOL (UTC-day sessions, 15 / 30 / 60 min). Research only.**", "",
         "## Setup", f"- Data: Binance USD-M aggTrades as 5-min footprint (Backtrader_App app/ofhistory.py), {res['first_day']} to {res['last_day']} "
         f"({res['days']} sessions a coin). Footprint is not in data/clean.", f"- {res['rules']}", f"- Split date {res['split']}. Code: Backtrader_App/app/amtflow.py. "
         "Patterns: app/ofpatterns.py detect() (the live chart's detector). Rules fixed before results.", "",
         "## Results", "", "Gross PF = before costs. Without AMT = the same patterns and exits with no auction filter (gross PF / trades).", "",
         "| Combo | TF | Trades | Win % | PF | Gross PF | Cost per trade (R) | First 70 % | Last 30 % | 2x Cost | Best 3 Out | Qtrs + | q | Without AMT gross PF / trades | Verdict |",
         "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for t in T:
        w = t.get("without") or {}
        L.append(f"| {t['combo']} {t['name']} | {t['tf']}m{'' if t.get('variant', 'base') == 'base' else ' · wide stop + maker'} | {t.get('n', 0)} | {t.get('win', '–')} | {t.get('pf')} | {t.get('gross_pf')} | {t.get('cost_R')} | {t.get('pf_first')} ({t.get('n_first')}) | "
                 f"{t.get('pf_last')} ({t.get('n_last')}) | {t.get('pf_2x')} | {t.get('pf_no_best3')} | {t.get('q_pos')}/{t.get('q_n')} | {t.get('q')} | "
                 f"{w.get('gross_pf')} / {w.get('n')} | {t['verdict']} |")
    L += ["", "## Rules", ""] + [f"- **{c[0]} {c[1]}**: {c[2]}" for c in COMBOS]
    L += ["", "## Exit / cost variants", ""] + [f"- **{k}**: {v}" for k, v in VARIANTS.items()]
    L += ["", "## Limitations", "- One year, three related coins; UTC day has no real open (open-location combos are weaker here).",
          "- 15-min bars; pattern thresholds are the live detector's, not tuned here.",
          "- India / metals / alts: only the forward log (data_store/research/amt/combos/) - not enough sessions yet to judge.", ""]
    return "\n".join(L)


# ============================================================ live: combinations showing today, and the forward log
def today(key, desk, bars=None, cfg=None):
    A, O = _m()
    if bars is None:
        bars, desk, cfg, _ = A.load(key, desk)
    S = A.sessions(bars)
    if len(S) < 2:
        return []
    with_, _ = session_trades(S[-1], S[-2], S[max(0, len(S) - 12):-2], cfg, [b for s in S[-4:-1] for b in s], key)
    out = []
    for cid, ts in with_.items():
        for t in ts:
            out.append({"id": cid, "name": CID[cid][1], "t": t["t"], "side": t["side"], "pattern": t["pattern"], "entry": t["entry"],
                        "stop": round(t["stop"], 6), "target": round(t["target"], 6), "status": t["how"] if t["exit_idx"] < len(S[-1]) - 1 else "open"})
    return sorted(out, key=lambda x: x["t"])


def verdicts():
    """Per combination: the study rows for each timeframe."""
    try:
        st = json.load(open(STUDY))
    except Exception:
        return {}
    out = {}
    for t in st.get("tests", []):
        out.setdefault(t.get("combo", t["id"]), []).append({"tf": t.get("tf"), "variant": t.get("variant", "base"), "verdict": t["verdict"], "pf": t.get("pf"), "gross_pf": t.get("gross_pf"),
                                                          "n": t.get("n"), "without_gross_pf": (t.get("without") or {}).get("gross_pf"), "q": t.get("q")})
    return out


def log_forward(keys=None):
    n = 0
    for v in VARIANTS:
        n += _log_forward(keys, v)
    return n


def _log_forward(keys=None, variant="base"):
    """Score every FINISHED session's combinations for every market (idempotent by market + date), one folder per variant."""
    A, O = _m()
    FWD = FWDV[variant]
    os.makedirs(FWD, exist_ok=True)
    keys = keys or list(O.MARKETS)
    n = 0
    for key in keys:
        try:
            bars, desk, cfg, _ = A.load(key, "", days=14)
            S = A.sessions(bars)
            f = os.path.join(FWD, f"{key}.jsonl")
            have = set()
            if os.path.exists(f):
                for ln in open(f):
                    try:
                        have.add(json.loads(ln)["date"])
                    except Exception:
                        pass
            with open(f, "a") as fh:
                for i in range(1, len(S) - 1):
                    d = S[i][0]["d"]
                    if d in have or len(S[i]) < 4:
                        continue
                    w, _ = session_trades(S[i], S[i - 1], S[max(0, i - 11):i - 1], cfg, [b for s in S[max(0, i - 3):i] for b in s], key,
                                          variant=variant)
                    rec = {"date": d, "key": key, "trades": [{"id": k, **{x: t[x] for x in ("t", "side", "pattern", "entry", "stop", "target", "exit", "how", "R")}}
                                                            for k, ts in w.items() for t in ts]}
                    fh.write(json.dumps(rec) + "\n")
                    n += 1
        except Exception:
            continue
    return n


def forward_summary(key=None, variant="base", keys=None):
    out = {}
    FWD = FWDV[variant]
    try:
        files = [f for f in os.listdir(FWD) if f.endswith(".jsonl")]
    except Exception:
        return {}
    for f in files:
        if key and f != f"{key}.jsonl":
            continue
        if keys is not None and f[:-6] not in keys:
            continue
        for ln in open(os.path.join(FWD, f)):
            try:
                r = json.loads(ln)
            except Exception:
                continue
            for t in r.get("trades", []):
                o = out.setdefault(t["id"], {"n": 0, "sum": 0.0, "win": 0, "sessions": set()})
                o["n"] += 1
                o["sum"] += t["R"]
                o["win"] += t["R"] > 0
    for o in out.values():
        o["avg"] = round(o["sum"] / o["n"], 2) if o["n"] else None
        o["sum"] = round(o["sum"], 1)
        o.pop("sessions", None)
    return out


def _scope(key):
    _, O = _m()
    if key in O.COST_PTS:
        return "India Index"
    if key in ("BTC", "ETH", "SOL"):
        return "Crypto Majors"
    d = (O.MARKETS.get(key) or ("",))[0]
    return "Crypto Alts" if d == "crypto" else "Metals & Energy" if d == "metals" else "Other"


def research():
    """Research tab -> Order Flow: the AMT x order-flow combination study (both exit variants), the forward record pooled by
    market group, and a 12-month cross-check of the scenario study's live 'Promising' tests."""
    _, O = _m()
    try:
        st = json.load(open(STUDY))
    except Exception:
        st = {}
    groups = {}
    for k in O.MARKETS:
        groups.setdefault(_scope(k), []).append(k)
    fwd = {v: {g: forward_summary(None, v, set(ks)) for g, ks in groups.items()} for v in VARIANTS}
    sess = {}
    for v in VARIANTS:
        for g, ks in groups.items():
            c = 0
            for k in ks:
                try:
                    c += sum(1 for _ in open(os.path.join(FWDV[v], f"{k}.jsonl")))
                except Exception:
                    pass
            sess.setdefault(v, {})[g] = c
    cross = []
    try:
        ofs = json.load(open(os.path.join(ROOT, "data_store", "research", "ofstudy", "latest.json")))
        T = ofs.get("tests", [])
        maj = {(t["tf"], t["label"]): t for t in T if str(t.get("scope", "")).startswith("Crypto Majors")}
        for t in T:
            if t.get("verdict") in ("Promising", "Strong"):
                m = maj.get((t["tf"], t["label"]))
                cross.append({"scope": t["scope"], "tf": t["tf"], "label": t["label"], "n": t["n"], "win": t["win"], "net": t.get("net1"),
                              "days": t.get("days"), "verdict": t["verdict"], "failed": [k for k, ok in (t.get("checks") or {}).items() if not ok],
                              "maj": ({"n": m["n"], "net": m.get("net1"), "days": m.get("days"), "verdict": m["verdict"]} if m else None)})
        cross.sort(key=lambda x: -(x["net"] or 0))
        ofs_at = ofs.get("at")
    except Exception:
        ofs_at = None
    return {"ok": True, "study": {"run": st.get("run"), "first_day": st.get("first_day"), "last_day": st.get("last_day"), "days": st.get("days"),
                                  "n_tests": st.get("n_tests"), "tests": [{k: t.get(k) for k in ("id", "combo", "tf", "variant", "name", "n", "win", "pf", "gross_pf",
                                  "cost_R", "pf_first", "pf_last", "q", "verdict")} | {"without_gross_pf": (t.get("without") or {}).get("gross_pf")}
                                  for t in st.get("tests", [])]},
            "variants": VARIANTS, "combos": [{"id": c[0], "name": c[1], "rule": c[2]} for c in COMBOS],
            "forward": fwd, "forward_sessions": sess, "groups": groups, "cross": cross, "ofstudy_at": ofs_at}


def api(q):
    if q.get("op") == "research":
        return research()
    op = q.get("op", "")
    if op == "study":
        r = study()
        return {"ok": True, "tests": [{"id": t["id"], "verdict": t["verdict"], "pf": t.get("pf"), "n": t.get("n")} for t in r["tests"]]}
    if op == "forward":
        return {"ok": True, "new": log_forward(), "summary": forward_summary()}
    return {"ok": True, "verdicts": verdicts(), "forward": forward_summary(q.get("m") or None)}
