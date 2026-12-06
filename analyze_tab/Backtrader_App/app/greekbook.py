"""GREEKS BOOK - PAPER ONLY (2026-11-06, Nikhil: "greeks monitoring should be deep and continuous to take decision trades on data").
Never places orders. Used by app/volcycle.py; any option position given as legs {name: {strike, cp, qty, expiry, entry}} works.

On every option-chain snapshot (~3 min) for an open position:
  - forward F from put-call parity at the strike nearest spot (weekly options carry ~20-90 pts over spot)
  - each leg's IV solved from its traded price (Black-76 on F, r = 0, calendar days to 15:30 on expiry)
  - book greeks per 1 unit (x lot for rupees): delta, gamma (per pt), theta (pts per calendar day), vega (pts per vol pt)
  - P&L since the last snapshot split exactly, in order: delta (D x dF), gamma (rest of the spot move), theta (time), vega (IV);
    summed into a running attribution, so a trade shows *why* it is winning or losing while it is open
  - hedge indication: book delta outside the band -> how many synthetic-future lots (buy ATM CE + sell ATM PE) bring it back
hedge_path() replays the same rule through a day's snapshots (record-only "hedged" versions).
"""
from __future__ import annotations

import math

import pandas as pd

LOT = 65


def _N(x):
    return 0.5 * (1 + math.erf(x / math.sqrt(2)))


def _n(x):
    return math.exp(-0.5 * x * x) / math.sqrt(2 * math.pi)


def price(F, K, iv, days, cp):
    t = max(days, 1e-4) / 365.0; s = max(iv, 1e-3) / 100.0
    d1 = (math.log(F / K) + 0.5 * s * s * t) / (s * math.sqrt(t)); d2 = d1 - s * math.sqrt(t)
    return F * _N(d1) - K * _N(d2) if cp == "CE" else K * _N(-d2) - F * _N(-d1)


def solve_iv(p, F, K, days, cp):
    lo, hi = 0.5, 300.0
    if p <= price(F, K, lo, days, cp):
        return lo
    for _ in range(70):
        mid = 0.5 * (lo + hi)
        if price(F, K, mid, days, cp) > p:
            hi = mid
        else:
            lo = mid
    return 0.5 * (lo + hi)


def greeks(F, K, iv, days, cp):
    """delta, gamma per pt, theta per calendar day, vega per vol point (all per 1 unit)."""
    t = max(days, 1e-4) / 365.0; s = max(iv, 1e-3) / 100.0
    d1 = (math.log(F / K) + 0.5 * s * s * t) / (s * math.sqrt(t))
    delta = _N(d1) if cp == "CE" else _N(d1) - 1
    gamma = _n(d1) / (F * s * math.sqrt(t))
    vega = F * _n(d1) * math.sqrt(t) / 100.0
    theta = -F * _n(d1) * s / (2 * math.sqrt(t)) / 365.0
    return delta, gamma, theta, vega


def days_left(exp, ts):
    return (pd.Timestamp(exp) + pd.Timedelta(hours=15.5) - pd.Timestamp(ts)).total_seconds() / 86400


def forward(a, exp):
    S = float(a.underlying.iloc[0])
    b = a[(a.expiry == exp) & (a.ltp > 0)]
    both = sorted(set(b[b.side == "CE"].strike) & set(b[b.side == "PE"].strike), key=lambda k: abs(k - S))
    for k in both[:3]:
        c = float(b[(b.strike == k) & (b.side == "CE")].ltp.iloc[0]); p = float(b[(b.strike == k) & (b.side == "PE")].ltp.iloc[0])
        F = k + c - p
        if abs(F / S - 1) < 0.01:
            return F
    return S


def _ltp(a, lg):
    r = a[(a.expiry == lg["expiry"]) & (a.strike == lg["strike"]) & (a.side == lg["cp"]) & (a.ltp > 0)]
    return float(r.ltp.iloc[0]) if len(r) else None


def state(a, legs):
    """Book state at snapshot rows a: forward, per-leg price / IV, book greeks per 1 unit. None if a leg has no price."""
    exp = next(iter(legs.values()))["expiry"]
    ts = a.ts.iloc[0]; F = forward(a, exp); T = days_left(exp, ts)
    out = {"ts": str(ts), "F": round(F, 2), "spot": round(float(a.underlying.iloc[0]), 2), "T": round(T, 4), "legs": {}}
    D = G = TH = V = val = pnl = 0.0
    for n, lg in legs.items():
        p = _ltp(a, lg)
        if p is None:
            return None
        iv = solve_iv(p, F, lg["strike"], T, lg["cp"])
        d, g, th, v = greeks(F, lg["strike"], iv, T, lg["cp"])
        q = lg["qty"]
        D += q * d; G += q * g; TH += q * th; V += q * v; val += q * p; pnl += q * (p - lg["entry"])
        out["legs"][n] = {"px": p, "iv": round(iv, 3)}
    out.update(delta=round(D, 4), gamma=round(G, 6), theta=round(TH, 2), vega=round(V, 3), value=round(val, 2), pnl_pts=round(pnl, 2))
    return out


def step_attr(prev, cur, legs):
    """Exact split of the P&L between two states (pts per unit): delta, gamma, theta, vega (residual ~ 0)."""
    F0, F1, T0, T1 = prev["F"], cur["F"], prev["T"], cur["T"]
    out = {"delta": 0.0, "gamma": 0.0, "theta": 0.0, "vega": 0.0, "resid": 0.0}
    for n, lg in legs.items():
        K, cp, q = lg["strike"], lg["cp"], lg["qty"]
        iv0, iv1 = prev["legs"][n]["iv"], cur["legs"][n]["iv"]
        m00 = price(F0, K, iv0, T0, cp); m10 = price(F1, K, iv0, T0, cp)
        m11 = price(F1, K, iv0, T1, cp); m_end = price(F1, K, iv1, T1, cp)
        d = greeks(F0, K, iv0, T0, cp)[0]
        out["delta"] += q * d * (F1 - F0); out["gamma"] += q * (m10 - m00 - d * (F1 - F0))
        out["theta"] += q * (m11 - m10); out["vega"] += q * (m_end - m11)
        out["resid"] += q * ((cur["legs"][n]["px"] - prev["legs"][n]["px"]) - (m_end - m00))
    return out


def hedge_signal(delta_per_unit, lots, band, held=0.0):
    """Indication only. Book delta in synthetic-lot units = delta x position lots + hedge already held (synthetic = delta 1 per lot).
    Outside +-band -> the whole number of synthetic lots that brings it closest to 0."""
    net = delta_per_unit * lots + held
    if abs(net) < band:
        return None
    k = -round(net)
    if k == 0:
        return None
    return {"net_delta_lots": round(net, 2), "synthetic_lots": int(k),
            "action": f"{'buy' if k > 0 else 'sell'} {abs(k)} lot synthetic (= {'buy ATM CE + sell ATM PE' if k > 0 else 'sell ATM CE + buy ATM PE'})"}


def _synth_cost(a, exp, lots, TT):
    """One-way cost of `lots` synthetic-future lots (2 option legs at ATM), Rs - half of each leg's round-trip cost."""
    S = float(a.underlying.iloc[0])
    b = a[(a.expiry == exp) & (a.ltp > 0)]
    both = sorted(set(b[b.side == "CE"].strike) & set(b[b.side == "PE"].strike), key=lambda k: abs(k - S))
    if not both or lots == 0:
        return 0.0
    k = both[0]; c = 0.0
    for cp in ("CE", "PE"):
        p = float(b[(b.strike == k) & (b.side == cp)].ltp.iloc[0]) * LOT
        c += TT._costs(p, p, "NIFTY", LOT) / 2
    return c * abs(lots)


def hedge_path(o, legs, t_in, t_out, lots=4, band=1.0, TT=None):
    """Replay the delta-band hedge through every snapshot between entry and exit (both included).
    lots = option position size (straddle lots); hedge in whole synthetic lots (delta 1 each). Returns per-1-straddle-lot figures:
    hedge P&L pts per unit, hedge cost Rs, number of hedge trades, path log."""
    exp = next(iter(legs.values()))["expiry"]
    x = o[(o.ts >= pd.Timestamp(t_in)) & (o.ts <= pd.Timestamp(t_out))]
    held = 0.0; pnl_pts = 0.0; cost = 0.0; trades = 0; prevF = None; log = []
    snaps = list(x.groupby("ts"))
    for i, (ts, a) in enumerate(snaps):
        st = state(a, legs)
        if st is None:
            continue
        if prevF is not None:
            pnl_pts += held * (st["F"] - prevF)            # synthetic lots x pts (per unit of 1 lot)
        prevF = st["F"]
        last = i == len(snaps) - 1
        if last:
            if held and TT is not None:
                cost += _synth_cost(a, exp, held, TT); trades += 1
            log.append({"ts": str(ts)[11:16], "F": st["F"], "delta_lots": round(st["delta"] * lots + held, 2), "held": held, "exit": True})
            break
        sig = hedge_signal(st["delta"], lots, band, held)
        if sig:
            held += sig["synthetic_lots"]; trades += 1
            if TT is not None:
                cost += _synth_cost(a, exp, sig["synthetic_lots"], TT)
            log.append({"ts": str(ts)[11:16], "F": st["F"], "delta_lots": sig["net_delta_lots"], "trade": sig["synthetic_lots"], "held": held})
    # hedge pnl is for the whole book of `lots` straddle lots; express per 1 straddle lot
    return {"hedge_pts": round(pnl_pts / lots, 2), "hedge_cost": round(cost / lots, 1), "hedge_trades": trades, "lots": lots, "band": band, "path": log}
