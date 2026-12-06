"""QUANT LAB - FAILED STRATEGIES, MONTE CARLO SECOND LOOK (2026-11-21, Nikhil: "run all failed strategies through Monte Carlo
simulation on Quant desk").

Every backtest trade file in MASTER_BACKTESTER/experiments/**/out/*_trades.csv whose strategy FAILED its backtest (the same
verdict Kairos Lab uses, app/fwdgate.py) is re-sampled thousands of times:
  * Edge check: block bootstrap (blocks of 5 trades, keeps streaks) of the whole trade history -> the share of re-samples
    whose average trade is above zero after costs = "chance the edge is real". Same on the last 30 % of the trades only.
  * Next 12 months: block bootstrap paths of one year of trades (the strategy's own trades per year) -> middle / bad (5 %) /
    good (95 %) outcome, chance of a loss, typical worst fall. Unit: sum of per-trade returns, % of notional, after costs.
Reading: Confirmed Bad (edge chance < 60 %), Unclear (60-90 %), Near Miss (>= 90 % on the whole history AND >= 70 % on the
last 30 %). A near miss failed some OTHER check (quarters, best 3 out, random entries, out-of-sample confirmation ...). With
hundreds of failed strategies, some reach 90 % by luck alone; the result says how many to expect. Monte Carlo re-uses the
same trades, so it can never turn a failed backtest into a pass - it only shows which failures were close. Research only.
"""
from __future__ import annotations

import csv
import glob
import importlib
import json
import math
import os
import re
import sys
import threading
import time
from datetime import datetime

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, ".."))
MB = os.path.join(os.path.dirname(os.path.dirname(ROOT)), "MASTER_BACKTESTER")
OUT = os.path.join(ROOT, "data_store", "research", "quantlab")
RES = os.path.join(OUT, "failed_mc.json")
REG = os.path.join(ROOT, "app", "agents", "registry.csv")
B_EDGE, B_PATH, BLOCK = 1000, 2000, 5
_S = globals().get("_S") or {"busy": False, "msg": "", "thread": None}
if HERE not in sys.path:
    sys.path.insert(0, HERE)


def _gate():
    G = importlib.import_module("fwdgate")
    return G.gate()


def _num(x):
    try:
        v = float(x)
        return v if math.isfinite(v) else None
    except Exception:
        return None


def read_trades(path):
    """-> (list of (exit_time, net return as a fraction of notional), markets, unit). None if the format is unknown."""
    try:
        rows = list(csv.DictReader(open(path, encoding="utf-8")))
    except Exception:
        return None
    if not rows:
        return None
    h = set(rows[0])
    out, mk = [], set()
    unit = "% of notional"
    for r in rows:
        if "gross" in h and "costpart" in h:
            g, c, f = _num(r.get("gross")), _num(r.get("costpart")) or 0.0, _num(r.get("fund")) or 0.0
            v = None if g is None else g - c - f
        elif "net" in h:
            v = _num(r.get("net"))
        elif "ret" in h:
            v = _num(r.get("ret"))
            if v is not None and abs(v) > 2:                 # some files write ret in percent
                v = v / 100.0
        elif "R" in h:
            v = _num(r.get("R")); unit = "R"
        else:
            return None
        if v is None:
            continue
        t = r.get("exit_time") or r.get("et") or r.get("entry_time") or ""
        out.append((str(t), v))
        m = r.get("market") or r.get("sym") or r.get("mkt")
        if m:
            mk.add(str(m))
    if not out:
        return None
    out.sort(key=lambda x: x[0])
    return out, sorted(mk), unit


def _names():
    nm = {}
    try:
        for r in csv.DictReader(open(REG, encoding="utf-8")):
            idea = (r.get("idea") or "").strip()
            m = re.match(r"([A-Z]{1,3}\d{1,4}[A-Z]{0,3})\b", idea)
            if m and m.group(1) not in nm:
                nm[m.group(1)] = idea[:90]
    except Exception:
        pass
    return nm


def _blocks(n, k, rng, B):
    """B x k indexes into n trades, drawn as blocks of BLOCK consecutive trades."""
    nb = int(math.ceil(k / BLOCK))
    starts = rng.integers(0, max(1, n - BLOCK + 1), size=(B, nb))
    idx = (starts[:, :, None] + np.arange(BLOCK)[None, None, :]).reshape(B, -1)[:, :k]
    return np.minimum(idx, n - 1)


def edge_chance(x, rng, B=B_EDGE):
    n = len(x)
    if n < 10:
        return None
    idx = _blocks(n, n, rng, B)
    return float((x[idx].mean(axis=1) > 0).mean())


def year_paths(x, per_year, rng, B=B_PATH):
    n = len(x)
    k = max(1, int(round(per_year)))
    idx = _blocks(n, k, rng, B)
    P = np.cumsum(x[idx], axis=1)
    end = P[:, -1]
    peak = np.maximum.accumulate(np.concatenate([np.zeros((B, 1)), P], axis=1), axis=1)[:, 1:]
    dd = (P - peak).min(axis=1)
    q = lambda a, p: float(np.percentile(a, p))
    return {"k": k, "mid": q(end, 50), "bad": q(end, 5), "good": q(end, 95), "p_loss": float((end < 0).mean()),
            "dd_mid": q(dd, 50), "dd_bad": q(dd, 5)}


def _years(ts):
    try:
        a = datetime.fromisoformat(str(ts[0])[:19].replace("T", " "))
        b = datetime.fromisoformat(str(ts[-1])[:19].replace("T", " "))
        return max(0.25, (b - a).days / 365.25)
    except Exception:
        return None


def run(limit=None):
    G = _gate()
    names = _names()
    files = sorted(glob.glob(os.path.join(MB, "experiments", "**", "out", "*_trades.csv"), recursive=True))
    rng = np.random.default_rng(20261121)
    rows, skipped, unknown = [], {"not failed": 0, "unreadable": 0, "too few trades": 0}, 0
    for f in files[:limit] if limit else files:
        stem = os.path.basename(f)[:-len("_trades.csv")]
        batch = os.path.relpath(os.path.dirname(os.path.dirname(f)), os.path.join(MB, "experiments"))
        sid = stem.split("_")[0]
        key = f"book:{sid}" if batch.startswith("book30") else sid
        try:
            lab, failed, why = G.verdict(key)
        except Exception:
            lab, failed, why = "Not Judged", False, ""
        if not failed:
            skipped["not failed"] += 1
            continue
        rt = read_trades(f)
        if not rt:
            skipped["unreadable"] += 1
            continue
        tr, mk, unit = rt
        if len(tr) < 20:
            skipped["too few trades"] += 1
            continue
        x = np.array([v for _, v in tr], dtype=float)
        yrs = _years([t for t, _ in tr])
        per_year = len(x) / yrs if yrs else len(x)
        cut = int(0.7 * len(x))
        g, l = x[x > 0].sum(), -x[x < 0].sum()
        ec, ec_last = edge_chance(x, rng), edge_chance(x[cut:], rng)
        yp = year_paths(x, per_year, rng)
        sc = 100.0 if unit != "R" else 1.0
        if ec is not None and ec >= 0.9 and (ec_last or 0) >= 0.7:
            read = "Near Miss"
        elif ec is not None and ec >= 0.6:
            read = "Unclear"
        else:
            read = "Confirmed Bad"
        mid = re.match(r"([A-Z]{1,3}\d{1,4}[A-Z]{0,3})", sid)
        rows.append({"id": stem, "sid": sid, "batch": batch, "name": names.get(sid) or names.get(mid.group(1) if mid else "", "") or sid,
                     "markets": mk[:6], "unit": "R" if unit == "R" else "%", "n": int(len(x)), "years": round(yrs, 1) if yrs else None,
                     "per_year": round(per_year, 1), "pf": round(float(g / l), 2) if l > 0 else None, "avg": round(float(x.mean()) * sc, 3),
                     "win": round(100 * float((x > 0).mean())), "edge": round(ec, 3) if ec is not None else None,
                     "edge_last": round(ec_last, 3) if ec_last is not None else None,
                     "y_mid": round(yp["mid"] * sc, 2), "y_bad": round(yp["bad"] * sc, 2), "y_good": round(yp["good"] * sc, 2),
                     "p_loss": round(yp["p_loss"], 3), "dd_mid": round(yp["dd_mid"] * sc, 2), "dd_bad": round(yp["dd_bad"] * sc, 2),
                     "read": read, "why_failed": str(why)[:120], "file": os.path.relpath(f, MB)})
    rows.sort(key=lambda r: -(r["edge"] or 0))
    n = len(rows)
    cnt = {k: sum(1 for r in rows if r["read"] == k) for k in ("Near Miss", "Unclear", "Confirmed Bad")}
    res = {"ok": True, "run": datetime.now().strftime("%Y-%m-%d %H:%M"), "files": len(files), "n": n, "counts": cnt, "skipped": skipped,
           "luck_note": f"If none of these {n} strategies had a real edge, about {round(0.10 * n)} would still show a 90 %+ edge chance by luck "
                        f"(10 %). {cnt['Near Miss']} near misses found.",
           "how": __doc__.split("\n\n")[1] if __doc__ else "", "rows": rows}
    os.makedirs(OUT, exist_ok=True)
    tmp = RES + ".tmp"
    json.dump(res, open(tmp, "w"))
    os.replace(tmp, RES)
    return res


def _bg():
    try:
        _S["msg"] = "running"
        r = run()
        _S["msg"] = f"done {r['run']} · {r['n']} failed strategies"
    except Exception as e:
        _S["msg"] = f"error: {type(e).__name__}: {e}"[:200]
    finally:
        _S["busy"] = False


def start():
    if _S.get("busy"):
        return False
    _S["busy"] = True
    th = threading.Thread(target=_bg, name="ql-failed-mc", daemon=True)
    _S["thread"] = th
    th.start()
    return True


def api(q):
    if q.get("run"):
        start()
    try:
        res = json.load(open(RES))
    except Exception:
        res = {"ok": True, "n": 0, "rows": [], "counts": {}, "run": None}
    res["busy"], res["msg"] = _S.get("busy"), _S.get("msg")
    # 2026-11-21 15:11 (Nikhil: "send and archive rest and don't show on the dashboard"): only the strategies sent for re-test are listed
    try:
        sent = json.load(open(os.path.join(OUT, "failed_sent.json")))
        keep = list(sent.get("sent") or [])
        all_rows = res.get("rows") or []
        byid = {r["id"]: r for r in all_rows}
        try:                                                    # 2026-11-21 18:01: second batch came from the version Monte Carlo run
            vr = json.load(open(os.path.join(MB, "experiments", "failed_mc_versions_2026_11_21", "out", "result.json"))).get("rows", [])
            for r in vr:
                if r["id"] in keep and r["id"] not in byid and r.get("main", True):
                    byid[r["id"]] = {**r, "avg": r.get("avg_pct"), "unit": "%", "why_failed": "failed backtest (Lab version)", "file": ""}
        except Exception:
            pass
        st = {}                                                 # the Researcher's re-test verdict per id
        try:
            for rr in csv.DictReader(open(REG, encoding="utf-8")):
                m = re.match(r"Re-test near miss (\S+?)(?::|\s)", rr.get("idea") or "")
                if m:
                    st[m.group(1)] = rr.get("verdict") or ""
        except Exception:
            pass
        st["RG8_US_NQ_1d_ungated"] = st.get("X90", st.get("RG8_US_NQ_1d_ungated", ""))
        shown, gone = [], 0
        for i in keep:
            r = byid.get(i)
            if not r:
                continue
            v = st.get(i, "")
            if "FAIL" in v.upper():
                gone += 1                                       # failed the re-test too: archived, not shown (Nikhil 18:01)
                continue
            shown.append({**r, "retest": v or "QUEUED"})
        res["rows"] = shown
        res["retest_failed"] = gone
        res["sent_at"] = sent.get("at")
        res["archived"] = len(all_rows) - len(res["rows"])
        res["archive_file"] = "data_store/research/archive/failed_strategies_2026-11-21.json"
    except Exception:
        pass
    return res
