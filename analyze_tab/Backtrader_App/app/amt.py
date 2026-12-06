"""AUCTION MARKET THEORY (AMT) for the Orderflow tab (2026-11-21, Nikhil: "add analysis on auction market theory to understand
markets much better and find an edge along with Orderflow .. see what data we need, plan and add on Orderflow page").
Plan and data needs: docs/kairos/amt-plan.md.

The idea in one line: price moves to find a level where both buyers and sellers are happy to trade (VALUE). While price
stays near value the market is in BALANCE (rotates); when it leaves value and the new prices are ACCEPTED it is in IMBALANCE
(trends) until it finds a new value. AMT reads where today's auction is against yesterday's value and how it opened.

What build(market, desk) reads, from the same footprint bars the Orderflow chart uses (closed bars only, nothing re-fetched):
  * Yesterday's value: volume POC / VAH / VAL (70 %), high / low, profile shape, excess (tails) vs poor highs / lows.
  * Today so far: open location vs yesterday (inside value / outside value / outside range), open type (Drive, Test Drive,
    Rejection Reverse, Auction), initial balance (first 60 min) and its width vs recent days, range extension, day type
    (Non-Trend, Normal, Normal Variation, Trend, Double Distribution, Neutral), developing value and where it is moving,
    single prints, the 80 % rule state, and order flow (delta) where price met yesterday's value edges and the IB edges.
  * Bigger picture: balance (overlapping value) or imbalance (value moving) over the last sessions, naked POCs and
    unrepaired poor highs / lows still open above / below.
Sessions: India 09:15-15:30 IST; crypto, metals and energy use the UTC day (00:00-24:00). TPO periods are 30 minutes.

Evidence: study() tests a FIXED list of AMT ideas (H1-H5 below, written before any result) on 12 months of real Binance
footprint for BTC / ETH / SOL with MASTER_BACKTESTER rules. log_sessions() keeps a daily log of every market's finished
session so India and the other markets build their own evidence over time.

READ ONLY. Descriptive. No orders. Not advice.
"""
from __future__ import annotations

import importlib
import json
import math
import os
import sys
import threading
import time
from datetime import datetime, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, ".."))
OUT = os.path.join(ROOT, "data_store", "research", "amt")
LOGD = os.path.join(OUT, "log")
STUDY = os.path.join(OUT, "study.json")
MB = os.path.join(os.path.dirname(os.path.dirname(ROOT)), "MASTER_BACKTESTER")
TF = 15                       # bar size the AMT read uses (minutes)
TPO = 30                      # TPO period (minutes)
IB_MIN = 60                   # initial balance = first hour
COST_BP = 14.0                # crypto round trip (same as the order-flow study)
_C: dict = {}
_T = globals().get("_T") or {"thread": None, "last": 0.0, "status": ""}

if HERE not in sys.path:
    sys.path.insert(0, HERE)


def _flow():
    """app/amtflow.py, reloaded when its file changes (the dashboard keeps running while it is edited)."""
    m = importlib.import_module("amtflow")
    try:
        mt = os.path.getmtime(m.__file__)
        if getattr(m, "_MT", None) != mt:
            m = importlib.reload(m)
            m._MT = mt
    except Exception:
        pass
    return m


def _mods():
    return importlib.import_module("ofpatterns"), importlib.import_module("ofhistory")


# ============================================================ bars and sessions
def cfg_for(key, desk):
    india = desk == "nifty"
    return {"india": india, "start": 9 * 60 + 15 if india else 0, "end": 15 * 60 + 30 if india else 24 * 60,
            "tz": "IST" if india else "UTC"}


def _m(hm):
    h, m = str(hm).split(":")[:2]
    return int(h) * 60 + int(m)


def smin(b, cfg):
    """minutes since the session start"""
    return _m(b["t"]) - cfg["start"]


def load(key, desk, days=14):
    """(15-min closed bars, desk, cfg, source) for a live market, oldest first."""
    O, _ = _mods()
    if key in O.MARKETS:
        desk, src = O.MARKETS[key][0], O.MARKETS[key][1]
    else:
        src = "fp15"
    bars, srcname = [], ""
    if src == "of1m":
        try:
            bars = O.merge(O.india_1m(key, days=days), TF, 9 * 60 + 15)
            srcname = "Dhan 1-min footprint (futures)"
        except Exception:
            bars = []
    if not bars:
        bars = O.stored_15(desk, key, days=days)
        srcname = srcname or ("stored 15-min footprint" + (" (Hyperliquid / Binance trades)" if desk != "nifty" else " (NSE)"))
    if desk == "nifty":
        bars = [b for b in bars if 9 * 60 + 15 <= _m(b["t"]) < 15 * 60 + 30]
    return bars, desk, cfg_for(key, desk), srcname


def sessions(bars):
    s = {}
    for b in bars:
        s.setdefault(b["d"], []).append(b)
    return [sorted(s[d], key=lambda x: x["t"]) for d in sorted(s)]


# ============================================================ building blocks
def nice(x):
    if not x or x <= 0:
        return 1.0
    e = 10 ** math.floor(math.log10(x))
    for m in (1, 2, 2.5, 5, 10):
        if x <= m * e:
            return m * e
    return 10 * e


def tpo_step(prior_sessions, step):
    rng = sorted(max(b["h"] for b in s) - min(b["l"] for b in s) for s in prior_sessions[-10:] if s)
    if not rng:
        return max(step, 1e-9)
    return max(step or 0, nice(rng[len(rng) // 2] / 40.0))


def vprofile(bars):
    O, _ = _mods()
    return O.profile(bars)


def tpo_profile(sess, cfg, t):
    """TPO counts per price row (row = floor(price / t)). Returns dict with rows ascending [(price, count)], extremes and tails."""
    per = {}
    for b in sess:
        k = smin(b, cfg) // TPO
        lo, hi = per.get(k, (math.inf, -math.inf))
        per[k] = (min(lo, b["l"]), max(hi, b["h"]))
    if not per:
        return None
    cnt = {}
    for lo, hi in per.values():
        for r in range(int(math.floor(lo / t + 1e-9)), int(math.floor(hi / t + 1e-9)) + 1):
            cnt[r] = cnt.get(r, 0) + 1
    rs = sorted(cnt)
    rows = [(round(r * t, 10), cnt[r]) for r in rs]
    top_tail = 0
    for r in reversed(rs):
        if cnt[r] == 1:
            top_tail += 1
        else:
            break
    bot_tail = 0
    for r in rs:
        if cnt[r] == 1:
            bot_tail += 1
        else:
            break
    n = len(rs)
    # interior single prints: runs of >= 2 one-TPO rows that touch neither tail
    singles, run = [], []
    for i, r in enumerate(rs):
        inside = bot_tail <= i < n - top_tail
        if inside and cnt[r] == 1:
            run.append(r)
        else:
            if len(run) >= 2:
                singles.append((run[0] * t, (run[-1] + 1) * t))
            run = []
    if len(run) >= 2:
        singles.append((run[0] * t, (run[-1] + 1) * t))
    return {"rows": rows, "periods": len(per), "top_tail": top_tail if top_tail < n else 0, "bot_tail": bot_tail if bot_tail < n else 0,
            "top_count": cnt[rs[-1]], "bot_count": cnt[rs[0]], "singles": singles, "step": t}


def extreme_quality(tp, side):
    """'Excess' (tail of 2+ single prints), 'Poor' (the extreme row traded in 2+ TPO periods) or 'Thin' (one single print)."""
    if not tp:
        return None
    tail = tp["top_tail"] if side == "high" else tp["bot_tail"]
    cnt = tp["top_count"] if side == "high" else tp["bot_count"]
    if tail >= 2:
        return "Excess"
    if cnt >= 2:
        return "Poor"
    return "Thin"


def shape(vp, hi, lo):
    """Profile shape from where the volume POC sits in the day's range."""
    if not vp or hi <= lo:
        return "–"
    pos = (vp["poc"] - lo) / (hi - lo)
    vaw = (vp["vah"] - vp["val"]) / (hi - lo)
    if vaw < 0.35 and 0.3 < pos < 0.7:
        return "Thin / Elongated (trend)"
    if pos >= 0.65:
        return "P-shape (short covering / buying above)"
    if pos <= 0.35:
        return "b-shape (long liquidation / selling below)"
    return "D-shape (balanced)"


def open_location(o, pv, phi, plo):
    if not pv:
        return None
    if pv["val"] <= o <= pv["vah"]:
        return "Inside Value"
    if pv["vah"] < o <= phi:
        return "Above Value, Inside Range"
    if o > phi:
        return "Above Range"
    if plo <= o < pv["val"]:
        return "Below Value, Inside Range"
    return "Below Range"


def open_type(sess, cfg):
    """Open type from the first two 30-min periods (needs 60 minutes). With 15-min bars the order inside a bar is unknown, so this is a rough read."""
    p1 = [b for b in sess if smin(b, cfg) < TPO]
    p2 = [b for b in sess if TPO <= smin(b, cfg) < 2 * TPO]
    if not p1 or not p2:
        return None
    o = p1[0]["o"]
    h1, l1 = max(b["h"] for b in p1), min(b["l"] for b in p1)
    h2, l2, c2 = max(b["h"] for b in p2), min(b["l"] for b in p2), p2[-1]["c"]
    r1 = h1 - l1
    if r1 <= 0:
        return "Open Auction"
    pos = (o - l1) / r1
    if pos <= 0.2 and l2 > o and c2 >= o + 0.5 * r1:
        return "Open Drive Up"
    if pos >= 0.8 and h2 < o and c2 <= o - 0.5 * r1:
        return "Open Drive Down"
    seq = p1 + p2
    i_lo = min(range(len(seq)), key=lambda i: seq[i]["l"])
    i_hi = max(range(len(seq)), key=lambda i: seq[i]["h"])
    if o - l1 >= 0.25 * r1 and i_lo < i_hi and c2 > o and h2 > h1 and l2 > l1:
        return "Open Test Drive Up"
    if h1 - o >= 0.25 * r1 and i_hi < i_lo and c2 < o and l2 < l1 and h2 < h1:
        return "Open Test Drive Down"
    first_up = i_hi < i_lo
    if first_up and h1 - o >= 0.4 * r1 and c2 < o:
        return "Open Rejection Reverse Down"
    if not first_up and o - l1 >= 0.4 * r1 and c2 > o:
        return "Open Rejection Reverse Up"
    return "Open Auction"


def ib(sess, cfg):
    x = [b for b in sess if smin(b, cfg) < IB_MIN]
    done = any(smin(b, cfg) >= IB_MIN for b in sess)
    if not x:
        return None
    return {"hi": max(b["h"] for b in x), "lo": min(b["l"] for b in x), "done": done}


def ib_class(r, prior_ranges):
    pr = sorted(x for x in prior_ranges if x and x > 0)
    if len(pr) < 3 or not r:
        return None, None
    med = pr[len(pr) // 2]
    k = r / med
    return ("Narrow" if k < 0.7 else "Wide" if k > 1.3 else "Normal"), round(k, 2)


def day_type(sess, ibx, ibcls, tp):
    if not ibx or not ibx["done"]:
        return "Forming (initial balance not done)"
    hi, lo, c = max(b["h"] for b in sess), min(b["l"] for b in sess), sess[-1]["c"]
    r, ibr = hi - lo, ibx["hi"] - ibx["lo"]
    up, dn = hi > ibx["hi"], lo < ibx["lo"]
    pos = (c - lo) / r if r > 0 else 0.5
    if not up and not dn:
        return "Non-Trend" if ibcls == "Narrow" else "Normal"
    if up and dn:
        return "Neutral Extreme" if pos >= 0.8 or pos <= 0.2 else "Neutral Center"
    big_single = any((b - a) >= 3 * tp["step"] for a, b in (tp or {}).get("singles", [])) if tp else False
    if big_single:
        return "Double Distribution " + ("Up" if up else "Down")
    if ibr > 0 and r >= 2.0 * ibr and ((up and pos >= 0.75) or (dn and pos <= 0.25)):
        return "Trend " + ("Up" if up else "Down")
    return "Normal Variation " + ("Up" if up else "Down")


def migration(tv, pv):
    if not tv or not pv:
        return None
    if tv["val"] > pv["vah"]:
        return "Higher (no overlap)"
    if tv["vah"] < pv["val"]:
        return "Lower (no overlap)"
    if tv["val"] >= pv["val"] and tv["vah"] <= pv["vah"]:
        return "Inside (balance)"
    if tv["val"] < pv["val"] and tv["vah"] > pv["vah"]:
        return "Outside (wider)"
    if tv["poc"] > pv["poc"]:
        return "Overlapping Higher"
    if tv["poc"] < pv["poc"]:
        return "Overlapping Lower"
    return "Overlapping"


def periods(sess, cfg):
    per = {}
    for b in sess:
        per.setdefault(smin(b, cfg) // TPO, []).append(b)
    return [per[k] for k in sorted(per)]


def rule80(sess, cfg, pv):
    """Opened outside yesterday's value, then two 30-min periods in a row closed back inside value -> the '80 % rule' says
    price often crosses to the other side of value. A trading folk rule - the study tests it (H1)."""
    if not pv or not sess:
        return {"state": "–"}
    o = sess[0]["o"]
    if pv["val"] <= o <= pv["vah"]:
        return {"state": "Not In Play", "why": "opened inside value"}
    side = "above" if o > pv["vah"] else "below"
    P = periods(sess, cfg)
    run = 0
    for i, g in enumerate(P):
        c = g[-1]["c"]
        if pv["val"] <= c <= pv["vah"]:
            run += 1
        else:
            run = 0
        if run == 2:
            tgt = pv["val"] if side == "above" else pv["vah"]
            later = [b for gg in P[i + 1:] for b in gg]
            hit = any((b["l"] <= tgt) if side == "above" else (b["h"] >= tgt) for b in later)
            return {"state": "Target Hit" if hit else "Active", "from": side, "target": tgt,
                    "since": g[-1]["t"], "why": f"opened {side} value, two 30-min closes back inside"}
    return {"state": "Watching", "from": side, "why": f"opened {side} value - needs two 30-min closes inside value"}


def edge_flow(sess, level, step, name, side_above_is_out=True):
    """Order flow where price met a level: did one side push through and hold (acceptance) or get turned back (rejection)?"""
    if level is None:
        return None
    tol = step
    touch = [b for b in sess if b["l"] - tol <= level <= b["h"] + tol]
    if not touch:
        return None
    d = sum(b["delta"] for b in touch)
    closed_above = any(b["c"] > level for b in sess)
    closed_below = any(b["c"] < level for b in sess)
    first_side = "above" if sess[0]["o"] > level else "below"
    last = sess[-1]["c"]
    who = "buyers" if d > 0 else "sellers" if d < 0 else "nobody"
    if last > level + tol:
        verdict = (f"Broke above {name} and held" if first_side == "below" else f"Held above {name} (defended)") if closed_below or first_side == "below" \
            else f"Held above {name} (defended)"
    elif last < level - tol:
        verdict = (f"Broke below {name} and held" if first_side == "above" else f"Held below {name} (defended)") if closed_above or first_side == "above" \
            else f"Held below {name} (defended)"
    else:
        verdict = f"At {name} now - two-sided"
    return {"level": level, "bars": len(touch), "delta": round(d, 3), "who": who,
            "verdict": f"{verdict} · {who} more aggressive there ({len(touch)} bars)"}


def balance(done_sessions):
    """Overlapping value areas back from the latest finished session = balance; value moving one way = imbalance."""
    vps = []
    for s in done_sessions[-10:]:
        v = vprofile(s)
        if v:
            vps.append((s[0]["d"], v))
    if len(vps) < 2:
        return None
    n = 1
    lo, hi = vps[-1][1]["val"], vps[-1][1]["vah"]
    for k in range(len(vps) - 2, -1, -1):
        a, b = vps[k][1], vps[k + 1][1]
        if a["val"] <= b["vah"] and b["val"] <= a["vah"]:
            n += 1
            lo, hi = min(lo, a["val"]), max(hi, a["vah"])
        else:
            break
    up = dn = 0
    for k in range(len(vps) - 1, 0, -1):
        if vps[k][1]["poc"] > vps[k - 1][1]["poc"] and (up or not dn):
            up += 1
        elif vps[k][1]["poc"] < vps[k - 1][1]["poc"] and (dn or not up):
            dn += 1
        else:
            break
    if n >= 3:
        return {"state": "Balance", "sessions": n, "lo": lo, "hi": hi,
                "why": f"value areas overlapped for {n} sessions: a bracket {lo:g} - {hi:g}"}
    if up >= 2 or dn >= 2:
        k = max(up, dn)
        return {"state": "Imbalance " + ("Up" if up >= 2 else "Down"), "sessions": k,
                "why": f"value (POC) moved {'higher' if up >= 2 else 'lower'} {k} sessions in a row"}
    return {"state": "Mixed", "sessions": n, "why": "value neither bracketing (3+ overlaps) nor trending (2+ moves one way)"}


def open_refs(done_sessions, now_hi, now_lo, cfg, tsteps):
    """Naked POCs and unrepaired poor highs / lows from the last finished sessions (not traded through since)."""
    out = []
    S = done_sessions[-10:]
    for k, s in enumerate(S):
        later = [b for x in S[k + 1:] for b in x]
        lh = max([b["h"] for b in later] + [now_hi]) if (later or now_hi is not None) else None
        ll = min([b["l"] for b in later] + [now_lo]) if (later or now_lo is not None) else None
        v = vprofile(s)
        if v and not (ll <= v["poc"] <= lh):
            out.append({"kind": "Naked POC", "p": v["poc"], "d": s[0]["d"]})
        t = tsteps.get(s[0]["d"])
        tp = tpo_profile(s, cfg, t) if t else None
        hi, lo = max(b["h"] for b in s), min(b["l"] for b in s)
        if extreme_quality(tp, "high") == "Poor" and lh < hi:
            out.append({"kind": "Poor High (unrepaired)", "p": hi, "d": s[0]["d"]})
        if extreme_quality(tp, "low") == "Poor" and ll > lo:
            out.append({"kind": "Poor Low (unrepaired)", "p": lo, "d": s[0]["d"]})
    return out


# ============================================================ one session, as of its last closed bar
def read_session(sess, prior, older, cfg):
    """AMT read of `sess` (closed bars so far) against `prior` (yesterday's bars); `older` = earlier finished sessions (for IB widths, steps)."""
    step = sess[-1].get("step") or 1.0
    t = tpo_step(older + [prior] if prior else older, step)
    hi, lo, last = max(b["h"] for b in sess), min(b["l"] for b in sess), sess[-1]["c"]
    pv = vprofile(prior) if prior else None
    phi = max(b["h"] for b in prior) if prior else None
    plo = min(b["l"] for b in prior) if prior else None
    ptp = tpo_profile(prior, cfg, t) if prior else None
    tv = vprofile(sess)
    tp = tpo_profile(sess, cfg, t)
    ibx = ib(sess, cfg)
    pr = []
    for s in (older + ([prior] if prior else []))[-10:]:
        x = ib(s, cfg)
        if x:
            pr.append(x["hi"] - x["lo"])
    ibr = (ibx["hi"] - ibx["lo"]) if ibx else None
    ibc, ibk = ib_class(ibr, pr)
    dt = day_type(sess, ibx, ibc, tp)
    o = sess[0]["o"]
    r = {
        "date": sess[0]["d"], "as_of": sess[-1]["t"], "bars": len(sess), "last": last, "hi": hi, "lo": lo, "open": o,
        "tpo_step": t,
        "prior": ({"date": prior[0]["d"], "poc": pv["poc"], "vah": pv["vah"], "val": pv["val"], "hi": phi, "lo": plo,
                   "shape": shape(pv, phi, plo), "high_q": extreme_quality(ptp, "high"), "low_q": extreme_quality(ptp, "low"),
                   "close": prior[-1]["c"]} if pv else None),
        "open_location": open_location(o, pv, phi, plo) if pv else None,
        "open_type": open_type(sess, cfg),
        "ib": ({"hi": ibx["hi"], "lo": ibx["lo"], "range": ibr, "class": ibc, "vs_median": ibk, "done": ibx["done"],
                "ext_up": bool(ibx["done"] and hi > ibx["hi"]), "ext_dn": bool(ibx["done"] and lo < ibx["lo"])} if ibx else None),
        "day_type": dt,
        "today": ({"poc": tv["poc"], "vah": tv["vah"], "val": tv["val"], "shape": shape(tv, hi, lo)} if tv else None),
        "migration": migration(tv, pv),
        "singles": (tp or {}).get("singles", []),
        "high_q": extreme_quality(tp, "high"), "low_q": extreme_quality(tp, "low"),
        "rule80": rule80(sess, cfg, pv),
        "delta": round(sum(b["delta"] for b in sess), 3),
        "flow": [x for x in [
            edge_flow(sess, pv["vah"], t, "yesterday's VAH", True) if pv else None,
            edge_flow(sess, pv["val"], t, "yesterday's VAL", False) if pv else None,
            edge_flow(sess, ibx["hi"], t, "IB high", True) if ibx and ibx["done"] else None,
            edge_flow(sess, ibx["lo"], t, "IB low", False) if ibx and ibx["done"] else None] if x],
    }
    return r


# ============================================================ plain-words read
def guide(r, bal):
    out = []
    loc, ot, dt = r.get("open_location"), r.get("open_type") or "", r.get("day_type") or ""
    if loc == "Inside Value":
        out.append("Opened inside yesterday's value: buyers and sellers still agree on price, so rotation (balance) is more likely. "
                   "The edges (VAH / VAL) tend to be sold / bought back toward the POC unless price closes outside them and stays (acceptance).")
    elif loc and "Value, Inside Range" in loc:
        out.append(f"Opened {loc.split(',')[0].lower()} but inside yesterday's range: a test of whether the new prices are accepted. "
                   "If two 30-min periods close back inside value, the 80 % rule says watch for a move to the other side of value; if price holds outside, value is moving.")
    elif loc in ("Above Range", "Below Range"):
        out.append(f"Opened {loc.lower()}: out of balance. If the first hour holds outside yesterday's range, trend days are more likely - "
                   "don't fade it early. A quick return into yesterday's range is a failed move and often rotates back through value.")
    if ot.startswith("Open Drive"):
        out.append(f"{ot}: one side took control from the open - the strongest open; pullbacks are usually bought / sold, fading it is the risky side.")
    elif ot.startswith("Open Test Drive"):
        out.append(f"{ot}: the open tested the other way, found no business, then drove - conviction, but less than a pure drive.")
    elif ot.startswith("Open Rejection Reverse"):
        out.append(f"{ot}: the first move was rejected back through the open - expect more two-way trade; the open price is a pivot.")
    elif ot == "Open Auction":
        out.append("Open Auction: price rotated around the open - no early conviction; the initial balance edges matter most.")
    ibx = r.get("ib") or {}
    if ibx.get("class") == "Narrow" and ibx.get("done") and not (ibx.get("ext_up") or ibx.get("ext_dn")):
        out.append("Narrow initial balance: the day has room - a break of the IB edge with order flow behind it can travel.")
    elif ibx.get("class") == "Wide":
        out.append("Wide initial balance: much of the day's range may already be in - range extension is less likely, edges often hold.")
    if dt.startswith("Trend"):
        out.append("Trend day so far: price keeps extending one way with value following - trade with it or stand aside.")
    elif dt.startswith("Neutral"):
        out.append("Neutral day: both IB edges broke - neither side in control; the close location (extreme or center) shows who won.")
    elif dt.startswith("Double Distribution"):
        out.append("Double distribution: a fast move left single prints between two value areas - the single-print zone is support / resistance.")
    m = r.get("migration")
    if m:
        out.append(f"Developing value vs yesterday: {m.lower()}.")
    x = r.get("rule80") or {}
    if x.get("state") == "Active":
        out.append(f"80 % rule active since {x.get('since')}: other side of value at {x.get('target'):g}. Check the study before trusting it.")
    if bal:
        out.append(f"Bigger picture: {bal['state'].lower()} - {bal['why']}.")
    return out


def ladder(r, refs):
    L = []
    p = r.get("prior") or {}
    for k, nm in (("vah", "Yesterday VAH"), ("poc", "Yesterday POC"), ("val", "Yesterday VAL"), ("hi", "Yesterday High"), ("lo", "Yesterday Low")):
        if p.get(k) is not None:
            q = ""
            if k == "hi":
                q = p.get("high_q") or ""
            if k == "lo":
                q = p.get("low_q") or ""
            L.append({"p": p[k], "name": nm, "note": q})
    ibx = r.get("ib") or {}
    if ibx.get("hi") is not None:
        L += [{"p": ibx["hi"], "name": "IB High", "note": "" if ibx.get("done") else "forming"},
              {"p": ibx["lo"], "name": "IB Low", "note": "" if ibx.get("done") else "forming"}]
    t = r.get("today") or {}
    for k, nm in (("vah", "Today VAH (dev.)"), ("poc", "Today POC (dev.)"), ("val", "Today VAL (dev.)")):
        if t.get(k) is not None:
            L.append({"p": t[k], "name": nm, "note": ""})
    for a, b in r.get("singles") or []:
        L.append({"p": (a + b) / 2, "name": "Single Prints", "note": f"{a:g} - {b:g}"})
    last = r["last"]
    pd_ = p.get("date")
    refs = [x for x in refs if x["d"] != pd_]                                         # yesterday is already listed above
    up = sorted([x for x in refs if x["p"] >= last], key=lambda x: x["p"])[:3]           # nearest three open references each side
    dn = sorted([x for x in refs if x["p"] < last], key=lambda x: -x["p"])[:3]
    for x in up + dn:
        L.append({"p": x["p"], "name": x["kind"], "note": x["d"]})
    for x in L:
        x["dist_pct"] = round((x["p"] / last - 1) * 100, 2) if last else None
    return sorted(L, key=lambda x: -x["p"])


# ============================================================ API for the Orderflow tab
def build(market: str, desk: str = "") -> dict:
    try:
        sh = importlib.import_module("setuphints")
        key = sh.norm(market)
    except Exception:
        key = str(market or "").upper()
    ck = f"{key}|{desk}"
    if ck in _C and time.time() - _C[ck][0] < 60:
        return _C[ck][1]
    try:                                         # 2026-11-21: the loggers run in app/jobworker.py when it is on
        import jobbridge as _JB
        _own = _JB.managed()
    except Exception:
        _own = False
    if not _own:
        start()
    bars, desk2, cfg, src = load(key, desk)
    S = sessions(bars)
    if len(S) < 2:
        res = {"ok": True, "market": key, "available": False,
               "note": f"Not enough footprint history for {key} yet ({len(S)} session). AMT needs yesterday's full session."}
        _C[ck] = (time.time(), res)
        return res
    today, prior, older = S[-1], S[-2], S[:-2]
    r = read_session(today, prior, older, cfg)
    tsteps = {}
    for i, s in enumerate(S[:-1]):
        tsteps[s[0]["d"]] = tpo_step(S[max(0, i - 10):i] or [s], s[-1].get("step") or 1.0)
    refs = open_refs(S[:-1], r["hi"], r["lo"], cfg, tsteps)
    bal = balance(S[:-1])
    tp = tpo_profile(today, cfg, r["tpo_step"])
    res = {"ok": True, "market": key, "desk": desk2, "available": True, "session": cfg["tz"], "source": src,
           "read": r, "balance": bal, "refs": refs, "guide": guide(r, bal), "ladder": ladder(r, refs),
           "tpo": (tp or {}).get("rows", []), "evidence": evidence(key, desk2), "logged": logged(key),
           "combos": _combos(key, desk2, bars, cfg),
           "note": ("Sessions: India 09:15-15:30 IST; 24-hour markets use the UTC day. Built from closed "
                    f"{TF}-min footprint bars only. Descriptive - not a signal, not advice.")}
    _C[ck] = (time.time(), res)
    return res


def _combos(key, desk, bars, cfg):
    """AMT x order-flow combinations showing today (app/amtflow.py) with their study results and forward record."""
    try:
        F = _flow()
        return {"today": F.today(key, desk, bars, cfg), "study": F.verdicts(), "forward": F.forward_summary(key),
                "names": {c[0]: c[1] for c in F.COMBOS}, "rules": {c[0]: c[2] for c in F.COMBOS}}
    except Exception as e:
        return {"error": f"{type(e).__name__}: {e}"[:200]}


def evidence(key, desk):
    """What the study found that applies to this market (crypto majors only for now)."""
    try:
        st = json.load(open(STUDY))
    except Exception:
        return {"state": "No study yet"}
    group = "Crypto Majors (BTC ETH SOL), UTC day" if key in ("BTC", "ETH", "SOL") else None
    rows = [{"id": h["id"], "name": h["name"], "verdict": h["verdict"], "n": h.get("n"), "pf": h.get("pf"), "win": h.get("win"),
             "pf_first": h.get("pf_first"), "pf_last": h.get("pf_last"), "rate": h.get("rate"), "base": h.get("base")}
            for h in st.get("tests", [])]
    return {"state": "ok", "applies": bool(group), "group": group or "Crypto majors only - not yet tested on this market",
            "run": st.get("run"), "days": st.get("days"), "tests": rows}


# ============================================================ daily log (each market builds its own evidence)
def _logf(key):
    return os.path.join(LOGD, f"{key.replace('/', '_')}.jsonl")


def logged(key):
    try:
        return sum(1 for _ in open(_logf(key)))
    except Exception:
        return 0


def log_sessions(keys=None):
    """Append each FINISHED session's read once (idempotent by date). The day after is used to score the read later."""
    O, _ = _mods()
    os.makedirs(LOGD, exist_ok=True)
    keys = keys or list(O.MARKETS)
    n = 0
    for key in keys:
        try:
            bars, desk, cfg, _ = load(key, "", days=14)
            S = sessions(bars)
            f = _logf(key)
            have = set()
            if os.path.exists(f):
                for ln in open(f):
                    try:
                        have.add(json.loads(ln)["date"])
                    except Exception:
                        pass
            with open(f, "a") as fh:
                for i in range(1, len(S) - 1):              # S[-1] may still be trading
                    s = S[i]
                    if s[0]["d"] in have or len(s) < 4:
                        continue
                    r = read_session(s, S[i - 1], S[max(0, i - 11):i - 1], cfg)
                    nxt = S[i + 1]
                    r["next"] = {"hi": max(b["h"] for b in nxt), "lo": min(b["l"] for b in nxt), "close": nxt[-1]["c"],
                                 "complete": i + 1 < len(S) - 1}
                    if not r["next"]["complete"]:
                        continue                            # log once the next session is finished too
                    r.pop("flow", None)
                    fh.write(json.dumps({"key": key, **r}) + "\n")
                    have.add(s[0]["d"])
                    n += 1
        except Exception:
            continue
    return n


def _loop():
    while True:
        try:
            k = log_sessions()
            _T["status"] = f"logged {k} new session(s) at {datetime.now(timezone.utc).strftime('%H:%M')} UTC"
        except Exception as e:
            _T["status"] = f"log error: {e}"[:200]
        _T["last"] = time.time()
        time.sleep(1800)


def _loop_combos():
    """2026-11-21: forward log of the AMT x order-flow combinations (app/amtflow.py), every 30 min, its own thread."""
    while True:
        try:
            k = _flow().log_forward()
            _T["status2"] = f"logged {k} combo session(s) at {datetime.now(timezone.utc).strftime('%H:%M')} UTC"
        except Exception as e:
            _T["status2"] = f"combo log error: {e}"[:200]
        time.sleep(1800)


def start():
    t2 = _T.get("thread2")
    if not (t2 and t2.is_alive()):
        t2 = threading.Thread(target=_loop_combos, name="amt-combos-log", daemon=True)
        _T["thread2"] = t2
        t2.start()
    th = _T.get("thread")
    if th and th.is_alive():
        return
    th = threading.Thread(target=_loop, name="amt-log", daemon=True)
    _T["thread"] = th
    th.start()


# ============================================================ the study (crypto majors, 12 months)
HYP = [  # written down 2026-11-21 BEFORE any result; nothing below is tuned
    ("H1", "80 % Rule", "Open outside yesterday's value, two 30-min closes back inside -> enter at the next bar open toward the other side of "
     "value; stop = the edge it came back through +/- 25 % of value width; target = the other edge; flat at session end."),
    ("H2", "Open Drive Follow-Through", "Open Drive Up / Down -> enter at the first bar after 60 min in the drive direction; stop = the "
     "session's opposite extreme so far; no target; flat at session end."),
    ("H3a", "IB Break After A Narrow IB", "Narrow initial balance (< 0.7 x median of the last 10) -> first 15-min close beyond the IB, "
     "enter next bar open that way; stop = IB middle; flat at session end."),
    ("H3b", "IB Break After A Normal / Wide IB", "Same rule as H3a when the IB is not narrow (the comparison group)."),
    ("H4", "Inside-Value Open, Fade The Edge", "Open inside yesterday's value; after the IB, the first bar that trades through yesterday's "
     "VAH (VAL) and closes back inside -> short (long) next bar open; stop = edge +/- 50 % of value width; target = yesterday's POC; "
     "flat at session end."),
    ("H5", "Poor Highs / Lows Get Repaired", "Probability that the next session trades beyond a POOR high / low, vs beyond an EXCESS "
     "high / low (tail of 2+ single prints). AMT says poor extremes are unfinished business and get revisited more often."),
]


def _sim(bars, k, side, stop, target, entry=None):
    """Enter at bars[k] open; walk to the session end. Stop wins if a bar touches both. Returns (exit price, how)."""
    e = bars[k]["o"] if entry is None else entry
    for b in bars[k:]:
        hit_s = (b["l"] <= stop) if side > 0 else (b["h"] >= stop)
        hit_t = target is not None and ((b["h"] >= target) if side > 0 else (b["l"] <= target))
        if hit_s:
            return stop, "stop"
        if hit_t:
            return target, "target"
    return bars[-1]["c"], "close"


def _trade(sess, k, side, stop, target, cost_mult=1.0):
    if k >= len(sess):
        return None
    e = sess[k]["o"]
    risk = (e - stop) * side
    if risk <= 0:
        return None
    if target is not None and (target - e) * side <= 0:
        return None
    x, how = _sim(sess, k, side, stop, target)
    cost = COST_BP / 1e4 * e * cost_mult
    return {"d": sess[0]["d"], "R": ((x - e) * side - cost) / risk, "R_raw": (x - e) * side / risk, "cost_R": cost / risk, "how": how}


def study_coin(coin, b5):
    O, _ = _mods()
    cfg = cfg_for(coin, "crypto")
    bars = O.merge(b5, TF, 0, base=5)
    S = [s for s in sessions(bars) if len(s) >= 90]                 # full UTC days only (96 bars; allow a few missing)
    T = {h[0]: [] for h in HYP if h[0] != "H5"}
    poor, excess = [], []
    for i in range(1, len(S)):
        sess, prior, older = S[i], S[i - 1], S[max(0, i - 11):i - 1]
        try:
            gap = (datetime.strptime(sess[0]["d"], "%Y-%m-%d") - datetime.strptime(prior[0]["d"], "%Y-%m-%d")).days
        except Exception:
            gap = 1
        if gap != 1:
            continue                                               # yesterday missing in the archive - no "yesterday's value"
        pv = vprofile(prior)
        if not pv:
            continue
        vaw = pv["vah"] - pv["val"]
        o = sess[0]["o"]
        # ---- H1
        if vaw > 0 and not (pv["val"] <= o <= pv["vah"]):
            side_from = 1 if o > pv["vah"] else -1                   # came from above -> short toward VAL
            P = periods(sess, cfg)
            run, idx = 0, 0
            for g in P:
                idx += len(g)
                c = g[-1]["c"]
                run = run + 1 if pv["val"] <= c <= pv["vah"] else 0
                if run == 2:
                    side = -side_from
                    edge = pv["vah"] if side_from > 0 else pv["val"]
                    stop = edge + side_from * 0.25 * vaw
                    tgt = pv["val"] if side_from > 0 else pv["vah"]
                    t = _trade(sess, idx, side, stop, tgt)
                    if t:
                        T["H1"].append(t)
                    break
        # ---- H2
        ot = open_type(sess, cfg)
        if ot in ("Open Drive Up", "Open Drive Down"):
            k = sum(1 for b in sess if smin(b, cfg) < IB_MIN)
            side = 1 if ot.endswith("Up") else -1
            first = sess[:k]
            stop = min(b["l"] for b in first) if side > 0 else max(b["h"] for b in first)
            t = _trade(sess, k, side, stop, None)
            if t:
                T["H2"].append(t)
        # ---- H3
        ibx = ib(sess, cfg)
        pr = [ (lambda x: x["hi"] - x["lo"])(ib(s, cfg)) for s in (older + [prior]) if ib(s, cfg)]
        ibr = ibx["hi"] - ibx["lo"] if ibx else 0
        cls, _k = ib_class(ibr, pr)
        if ibx and cls and ibr > 0:
            mid = (ibx["hi"] + ibx["lo"]) / 2
            for j, b in enumerate(sess):
                if smin(b, cfg) < IB_MIN:
                    continue
                side = 1 if b["c"] > ibx["hi"] else -1 if b["c"] < ibx["lo"] else 0
                if side:
                    t = _trade(sess, j + 1, side, mid, None)
                    if t:
                        T["H3a" if cls == "Narrow" else "H3b"].append(t)
                    break
        # ---- H4
        if vaw > 0 and pv["val"] <= o <= pv["vah"]:
            for j, b in enumerate(sess):
                if smin(b, cfg) < IB_MIN:
                    continue
                if b["h"] > pv["vah"] and b["c"] < pv["vah"]:
                    t = _trade(sess, j + 1, -1, pv["vah"] + 0.5 * vaw, pv["poc"])
                    if t:
                        T["H4"].append(t)
                    break
                if b["l"] < pv["val"] and b["c"] > pv["val"]:
                    t = _trade(sess, j + 1, 1, pv["val"] - 0.5 * vaw, pv["poc"])
                    if t:
                        T["H4"].append(t)
                    break
        # ---- H5 (prior session's extremes, repaired by this session?)
        tstep = tpo_step(older, prior[-1].get("step") or 1.0)
        ptp = tpo_profile(prior, cfg, tstep)
        phi, plo = max(b["h"] for b in prior), min(b["l"] for b in prior)
        hi, lo = max(b["h"] for b in sess), min(b["l"] for b in sess)
        for q, rep in ((extreme_quality(ptp, "high"), hi > phi), (extreme_quality(ptp, "low"), lo < plo)):
            if q == "Poor":
                poor.append({"d": sess[0]["d"], "rep": rep})
            elif q == "Excess":
                excess.append({"d": sess[0]["d"], "rep": rep})
    return T, poor, excess, len(S)


def _pf(rs):
    g = sum(r for r in rs if r > 0)
    l = -sum(r for r in rs if r < 0)
    return round(g / l, 2) if l > 0 else (None if not rs else 99.0)


def _stats(tr, split):
    rs = [t["R"] for t in tr]
    if not rs:
        return {"n": 0}
    first = [t["R"] for t in tr if t["d"] < split]
    last = [t["R"] for t in tr if t["d"] >= split]
    r2 = [t["R_raw"] - 2 * t["cost_R"] for t in tr]
    best3 = sorted(rs)[:-3] if len(rs) > 3 else []
    q = {}
    for t in tr:
        k = t["d"][:4] + "Q" + str((int(t["d"][5:7]) - 1) // 3 + 1)
        q[k] = q.get(k, 0.0) + t["R"]
    s = {"n": len(rs), "win": round(100 * sum(1 for r in rs if r > 0) / len(rs)), "avg": round(sum(rs) / len(rs), 3),
         "total": round(sum(rs), 1), "pf": _pf(rs), "n_first": len(first), "pf_first": _pf(first), "n_last": len(last),
         "pf_last": _pf(last), "pf_2x": _pf(r2), "pf_no_best3": _pf(best3), "q_pos": sum(1 for v in q.values() if v > 0), "q_n": len(q),
         "how": {h: sum(1 for t in tr if t["how"] == h) for h in ("stop", "target", "close")}}
    ok = (s["n"] >= 60 and s["n_first"] >= 30 and s["n_last"] >= 15 and (s["pf_first"] or 0) > 1 and (s["pf_last"] or 0) > 1
          and (s["pf_2x"] or 0) > 1 and (s["pf_no_best3"] or 0) > 1 and s["q_pos"] >= 0.6 * s["q_n"])
    s["verdict"] = "PASSES" if ok else ("TOO FEW TRADES" if s["n"] < 60 else "DOES NOT PASS")
    return s


def study(coins=("BTC", "ETH", "SOL")):
    O, H = _mods()
    allT = {h[0]: [] for h in HYP if h[0] != "H5"}
    poor, excess, per_coin, days = [], [], {}, 0
    for c in coins:
        T, p, e, n = study_coin(c, H.bars(c))
        days = max(days, n)
        for k, v in T.items():
            allT[k] += v
            per_coin.setdefault(k, {})[c] = {"n": len(v), "pf": _pf([t["R"] for t in v])}
        poor += p
        excess += e
    dates = sorted({t["d"] for v in allT.values() for t in v} | {x["d"] for x in poor + excess})
    split = dates[int(0.7 * len(dates))] if dates else "9999"
    tests = []
    for hid, name, rule in HYP:
        if hid == "H5":
            def rate(xs):
                return round(100 * sum(1 for x in xs if x["rep"]) / len(xs), 1) if xs else None
            pf_, pl_ = [x for x in poor if x["d"] < split], [x for x in poor if x["d"] >= split]
            ef_, el_ = [x for x in excess if x["d"] < split], [x for x in excess if x["d"] >= split]
            ok = (len(poor) >= 60 and len(excess) >= 60 and (rate(pf_) or 0) > (rate(ef_) or 0) + 5 and (rate(pl_) or 0) > (rate(el_) or 0) + 5)
            tests.append({"id": hid, "name": name, "rule": rule, "kind": "probability", "n": len(poor), "rate": rate(poor),
                          "n_base": len(excess), "base": rate(excess), "rate_first": rate(pf_), "base_first": rate(ef_),
                          "rate_last": rate(pl_), "base_last": rate(el_),
                          "verdict": "PASSES" if ok else ("TOO FEW" if len(poor) < 60 or len(excess) < 60 else "DOES NOT PASS")})
            continue
        s = _stats(allT[hid], split)
        tests.append({"id": hid, "name": name, "rule": rule, "kind": "trade", **s, "per_coin": per_coin.get(hid, {})})
    res = {"run": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"), "coins": list(coins), "days": days, "split": split,
           "first_day": dates[0] if dates else None, "last_day": dates[-1] if dates else None,
           "rules": "15-min bars from Binance USD-M 5-min footprint (aggTrades); UTC day sessions; entries at the next bar open after a closed "
                    "signal bar; stop wins when a bar touches stop and target; flat at session end; 14 bp round trip; "
                    "70/30 date split; 2x cost; best 3 removed; 60 % of quarters positive; 6 tests run (one by luck can look good).",
           "tests": tests}
    os.makedirs(OUT, exist_ok=True)
    json.dump(res, open(STUDY, "w"), indent=1)
    _C.clear()
    return res


def findings_md(res):
    L = [f"# FINDINGS - Auction Market Theory ideas on crypto majors ({res['run'][:10]})", ""]
    np_ = sum(1 for t in res["tests"] if t["verdict"] == "PASSES")
    L.append(f"**Verdict: {np_} of {len(res['tests'])} AMT ideas pass on BTC / ETH / SOL (UTC-day sessions). Research only.**")
    L += ["", "## Setup", f"- Data: Binance USD-M aggTrades rebuilt as 5-min footprint (Backtrader_App app/ofhistory.py), "
          f"{res['first_day']} to {res['last_day']} ({res['days']} sessions a coin). Not from data/clean - footprint (volume at price) is not there.",
          f"- {res['rules']}", f"- Split date: {res['split']}. Code: Backtrader_App/app/amt.py (study()).", "- Rules were written before any result (HYP list in the code).", "",
          "## Results", "", "| Test | Idea | Trades / Cases | PF All | PF First 70 % | PF Last 30 % | PF 2x Cost | PF Best 3 Out | Quarters + | Verdict |",
          "|---|---|---|---|---|---|---|---|---|---|"]
    for t in res["tests"]:
        if t["kind"] == "probability":
            L.append(f"| {t['id']} | {t['name']} | poor {t['n']} vs excess {t['n_base']} | repaired {t['rate']} % vs {t['base']} % | "
                     f"{t['rate_first']} % vs {t['base_first']} % | {t['rate_last']} % vs {t['base_last']} % | – | – | – | {t['verdict']} |")
        else:
            L.append(f"| {t['id']} | {t['name']} | {t.get('n', 0)} | {t.get('pf')} | {t.get('pf_first')} ({t.get('n_first')}) | "
                     f"{t.get('pf_last')} ({t.get('n_last')}) | {t.get('pf_2x')} | {t.get('pf_no_best3')} | {t.get('q_pos')}/{t.get('q_n')} | {t['verdict']} |")
    L += ["", "## Rules tested", ""] + [f"- **{t['id']} {t['name']}**: {t['rule']}" for t in res["tests"]]
    L += ["", "## Limitations", "- 12 months, one market regime mix, three related coins (they move together).",
          "- UTC day sessions: crypto has no real open; an NY-session (13:30 UTC) version is a separate, later test.",
          "- 15-min bars: open type and intrabar order are rough; no slippage beyond the 14 bp cost.",
          "- India and the other markets are not tested yet - the daily AMT log collects their sessions (data_store/research/amt/log/).", ""]
    return "\n".join(L)


def api(q):
    op = q.get("op", "read")
    if op == "study":
        res = study()
        try:
            os.makedirs(os.path.join(MB, "experiments", "amt_2026_11_21"), exist_ok=True)
            json.dump(res, open(os.path.join(MB, "experiments", "amt_2026_11_21", "result.json"), "w"), indent=1)
            open(os.path.join(MB, "FINDINGS_amt_crypto.md"), "w").write(findings_md(res))
        except Exception:
            pass
        return {"ok": True, "tests": [{"id": t["id"], "verdict": t["verdict"]} for t in res["tests"]]}
    if op == "research":
        return _flow().research()
    if op in ("combos_study", "combos", "forward"):
        F = _flow()
        return F.api({"op": {"combos_study": "study", "forward": "forward"}.get(op, ""), "m": q.get("m", "")})
    if op == "log":
        return {"ok": True, "new": log_sessions(), "status": _T.get("status")}
    return build(q.get("m", ""), q.get("d", ""))
