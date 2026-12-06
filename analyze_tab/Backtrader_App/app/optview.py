"""
OPTIONS OVERVIEW - gamma through the day + the "What To Do" playbook card (2026-12-06, Nikhil: "Build rest of the pages"; plan doc
"Synaptic Research Pages: Revamp Plan", Options section). Built on app/gexpro.py (same greeks, same snapshot files):

  * timeline: every 3-minute option-chain snapshot of the session (data_store/flow/option_chain/<day>.csv.gz, the 2 nearest expiries):
    classic GEX, gamma flip (+-4 %), call wall and put wall (largest call / put gamma), spot - all from the SAME snapshot;
  * changes today: spot crossing the flip, GEX changing sign, a wall moving;
  * the playbook state, worded from what was TESTED only (gexpro.EVIDENCE, FINDINGS_gex_india.md):
      Nifty      evening GEX < 0 -> next day's range 1.22x (2014-2026) and OG01 (ORB only on negative days) PASSED its backtest;
      Bank Nifty the evening reading FAILS (0.89x) - only the 09:29 intraday reading carries context (1.31x range);
      fading the call / put wall on positive days FAILED on both indices (PF 0.4) - never suggested;
    plus untested context lines (near the flip, at a wall, expiry afternoon) labelled as such.
Playbook wording, not buy / sell calls. Paper and research only. Not advice.
"""
from __future__ import annotations

import os
import time

import numpy as np
import pandas as pd

_C: dict = globals().get("_C") or {}


def _gp(_mod):
    return _mod("gexpro")


def timeline(GP, sym: str) -> dict:
    fs = sorted(f for f in os.listdir(GP.OC) if f.endswith(".csv.gz")) if os.path.isdir(GP.OC) else []
    if not fs:
        return {"err": "no option-chain snapshots", "rows": []}
    p = os.path.join(GP.OC, fs[-1]); mt = os.path.getmtime(p)
    key = ("tl", sym, p, mt)
    if _C.get("tl_k") == key:
        return _C["tl"]
    D = pd.read_csv(p)
    D = D[(D.symbol == sym) & (D.oi > 0) & (D.iv > 0)].dropna(subset=["expiry"])
    rows = []
    for t, X in D.groupby("ts"):
        Sx = float(X.underlying.iloc[0])
        T = np.maximum((pd.to_datetime(X.expiry + " 15:30:00") - pd.Timestamp(t)).dt.total_seconds().values / 86400 / 365, 1 / 365 / 24)
        K = X.strike.values.astype(float); call = (X.side.values == "CE"); iv = X.iv.values / 100; oi = X.oi.values.astype(float)
        gam = GP._greeks(Sx, K, T, iv, call)[0]; sign = np.where(call, 1.0, -1.0)
        tot = float(np.sum(sign * gam * oi * Sx * Sx * 0.01))
        grid = Sx * np.linspace(0.96, 1.04, 33)
        G = [float(np.sum(sign * GP._greeks(s, K, T, iv, call)[0] * oi * s * s * 0.01)) for s in grid]
        flip = None
        for (s1, g1), (s2, g2) in zip(zip(grid, G), zip(grid[1:], G[1:])):
            if (g1 < 0) != (g2 < 0):
                f = s1 + (s2 - s1) * (0 - g1) / (g2 - g1)
                flip = f if flip is None or abs(f - Sx) < abs(flip - Sx) else flip
        gk = pd.DataFrame({"k": K, "c": np.where(call, gam * oi, 0), "p": np.where(~call, gam * oi, 0)}).groupby("k").sum()
        cw = gk[gk.index >= Sx].c; pw = gk[gk.index <= Sx].p          # walls on their own side of spot (as gexpro / optlab fixed 2 Dec)
        rows.append({"t": str(t)[11:16], "spot": round(Sx, 1), "gex_cr": round(tot / 1e7, 1), "flip": round(float(flip), 1) if flip else None,
                     "call_wall": float(cw.idxmax()) if len(cw) and cw.max() > 0 else None,
                     "put_wall": float(pw.idxmax()) if len(pw) and pw.max() > 0 else None})
    exps = sorted(D.expiry.unique())
    out = {"day": fs[-1][:10], "rows": rows, "next_expiry": exps[0] if exps else None, "age_min": round((time.time() - mt) / 60, 1)}
    _C["tl_k"], _C["tl"] = key, out
    return out


def changes(rows: list) -> list:
    ev = []
    for a, b in zip(rows, rows[1:]):
        if a["flip"] and b["flip"] and (a["spot"] - a["flip"]) * (b["spot"] - b["flip"]) < 0:
            up = b["spot"] > b["flip"]
            ev.append({"t": b["t"], "what": f"Spot crossed {'above' if up else 'below'} the flip ({b['flip']:,.0f})",
                       "means": "Hedging now tends to calm moves" if up else "Hedging now tends to add to moves: swings can get bigger"})
        if (a["gex_cr"] < 0) != (b["gex_cr"] < 0):
            ev.append({"t": b["t"], "what": f"Gamma turned {'positive' if b['gex_cr'] >= 0 else 'negative'} (₹{b['gex_cr']:,.0f} Cr per 1%)",
                       "means": "Dealer hedging (classic model) switches from adding to moves to calming them" if b["gex_cr"] >= 0
                       else "Dealer hedging (classic model) switches from calming moves to adding to them"})
    for a, b, c in zip(rows, rows[1:], rows[2:]):            # a wall move counts only if it holds for 2 snapshots (6 min): no flicker
        for w, lab in (("call_wall", "Call wall"), ("put_wall", "Put wall")):
            if a[w] and b[w] and a[w] != b[w] and c[w] == b[w]:
                ev.append({"t": b["t"], "what": f"{lab} moved {a[w]:,.0f} → {b[w]:,.0f}",
                           "means": ("Resistance from option hedging moved " if w == "call_wall" else "Support from option hedging moved ") + ("up" if b[w] > a[w] else "down")})
    return sorted(ev, key=lambda e: e["t"], reverse=True)


def state(sym: str, E: dict | None, L: dict, rows: list, day: str, next_exp: str | None) -> dict:
    """the What To Do card: one main state + context notes. Only tested facts as rules; the rest is marked untested."""
    notes = []
    main = {"state": "No Clear Read", "tone": "", "means": "Gamma gives no tested edge for this index right now.", "do": [], "avoid": [], "evidence": ""}
    first = rows[0] if rows else None
    if sym == "NIFTY":
        if E and E.get("gex_cr") is not None:
            if E.get("near_zero"):
                main = {"state": "Wait · Reading Near Zero", "tone": "",
                        "means": "Last evening's gamma was too close to zero to trust: a few points of spot can flip its sign.",
                        "do": ["Treat today as a normal day: no gamma-based rule applies"], "avoid": ["Reading meaning into the sign today"],
                        "evidence": "Near zero = gamma under 5 % of gross; the tested rule needs a clear reading."}
            elif E["gex_cr"] < 0:
                main = {"state": "Big Move Rules", "tone": "dn",
                        "means": "Last evening's gamma was negative: hedging tends to add to moves. The tested trade for these days is the opening-range breakout (OG01).",
                        "do": ["Opening-range breakout rules apply (OG01, paper)", "Allow for a wider range: since 2023 it has not been reliably bigger"],
                        "avoid": ["Selling options naked for small premium", "Fading the call or put wall (tested: failed, PF 0.4)"],
                        "evidence": "Nifty, 2014-2026: next-day range 1.22x after a negative evening (9 of 13 years), but flat since 2023 (0.99x on 945 days, test of 6 Dec 2026). OG01 (ORB on negative days only) passed its backtest: 120 trades, PF 1.58."}
            else:
                main = {"state": "Normal Range Rules", "tone": "up",
                        "means": "Last evening's gamma was positive: hedging tends to calm moves. There is no tested trade for these days.",
                        "do": ["Expect a normal range", "Use your usual rules; gamma adds nothing tested today"],
                        "avoid": ["Breakout trades just because of gamma (ORB on positive days: PF 0.97)", "Fading the call or put wall (tested: failed, PF 0.4)"],
                        "evidence": "Nifty: ranges after positive evenings are the baseline; no positive-gamma rule has passed a test."}
    else:
        r9 = next((r for r in rows if r["t"] >= "09:29"), None)
        if r9:
            neg = r9["gex_cr"] < 0
            main = {"state": "Bigger Range Likely" if neg else "No Clear Read", "tone": "dn" if neg else "",
                    "means": ("The 09:29 gamma reading was negative: on Bank Nifty that has come with a bigger range (context, not a tested trade)."
                              if neg else "The 09:29 reading was positive. On Bank Nifty neither the evening nor a positive morning reading predicts the day."),
                    "do": ["Expect a wider range than usual"] if neg else ["Use your usual rules"],
                    "avoid": ["Fading the call or put wall (tested: failed, PF 0.4)"] + (["Using last evening's reading: it fails on Bank Nifty (0.89x)"]),
                    "evidence": "Bank Nifty 09:29 intraday GEX: 1.31x range on negative readings (3 years, context only). Evening reading: 0.89x - fails."}
    last = rows[-1] if rows else None
    if last and last.get("flip") and abs(last["spot"] / last["flip"] - 1) <= 0.002:
        notes.append({"k": "Near the Flip", "v": f"Spot {last['spot']:,.0f} is within 0.2% of the flip {last['flip']:,.0f}: hedging can switch either way here.", "tested": False})
    for w, lab in (("call_wall", "Call Wall"), ("put_wall", "Put Wall")):
        if last and last.get(w) and abs(last["spot"] / last[w] - 1) <= 0.003:
            notes.append({"k": f"At the {lab}", "v": f"Spot is within 0.3% of the {lab.lower()} {last[w]:,.0f}. Watch only: fading walls failed in tests.", "tested": True})
    if next_exp and day == next_exp and last and last["t"] >= "13:00":
        notes.append({"k": "Expiry Afternoon", "v": "Expiry day after 13:00: price can stick near the biggest gamma strike. Untested.", "tested": False})
    return {**main, "notes": notes, "since": first["t"] if first else None}


def api(sym: str, _mod) -> dict:
    sym = (sym or "NIFTY").upper()
    sym = sym if sym in ("NIFTY", "BANKNIFTY") else "NIFTY"
    GP = _gp(_mod)
    base = GP.api(sym)
    try:
        T = timeline(GP, sym)
    except Exception as e:
        T = {"err": f"{type(e).__name__}: {str(e)[:120]}", "rows": []}
    rows = T.get("rows") or []
    E, L = base.get("evening"), base.get("live") or {}
    st = state(sym, E, L, rows, T.get("day"), T.get("next_expiry"))
    last = rows[-1] if rows else {}
    strad = None
    try:
        p = os.path.join(GP.OC, sorted(f for f in os.listdir(GP.OC) if f.endswith(".csv.gz"))[-1])
        D = pd.read_csv(p); D = D[D.symbol == sym]; t = D.ts.max(); X = D[D.ts == t]
        e0 = sorted(X.expiry.unique())[0]; X = X[X.expiry == e0]; Sx = float(X.underlying.iloc[0])
        k = X.strike.iloc[(X.strike - Sx).abs().argsort().iloc[0]]
        c = X[(X.strike == k) & (X.side == "CE")].ltp.iloc[0]; pp = X[(X.strike == k) & (X.side == "PE")].ltp.iloc[0]
        strad = {"expiry": e0, "strike": float(k), "straddle": round(float(c + pp), 1), "move_pct": round(float(c + pp) / Sx * 100, 2),
                 "days": int((pd.Timestamp(e0) - pd.Timestamp(str(t)[:10])).days)}
    except Exception:
        pass
    return {"ok": True, "sym": sym, "day": T.get("day"), "age_min": T.get("age_min"), "evening": E, "now": last, "timeline": rows,
            "changes": changes(rows)[:20], "playbook": st, "straddle": strad, "next_expiry": T.get("next_expiry"),
            "err": T.get("err"), "evidence": base.get("evidence"),
            "note": "Classic dealer model (dealers long calls, short puts) for the live numbers, as tested. Playbook wording, not a buy or sell call. Not advice."}
