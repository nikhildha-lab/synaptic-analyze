"""
FUND DISTRIBUTOR & OPTIMIZER - the platform's fund risk manager (2026-11-13, Nikhil: "a new feature ... Fund distributor and optimizer which
will prepare fund distribution plan across strategies based on market dynamics and play key role as fund risk manager .. it can help us
giving position sizing calculations"; chose: Rs 10 L India + $10K crypto, a blended method, advise first).

Two paper pots: India Rs 10,00,000 and crypto $10,000 (change in POTS). For every strategy in the Kairos agent book it works out:
  1. Edge      tested profit factor (FINDINGS) blended with the rule's own live record:  edge = (PF_bt x 30 + PF_live x n) / (30 + n)
  2. Regime    tilt from today's market:  trend rules x1.15 in an Up trend / x0.6 in a Down trend (India x0.7);
               short-volatility books x1.2 when volatility is Hot / x0.8 when Calm; long-volatility the other way round
  3. Score     risk parity tilted by edge and regime:  score = clamp((edge - 0.9) / 0.5, 0.2, 1.5) x regime   (benched / paused = 0)
  4. Cash      buffer = 20 % + 10 % per stress flag + 10 % if the pot's drawdown is past 5 % (max 60 %)
  5. Capital   score share of (1 - cash), capped at 15 % per strategy and 35 % per desk; what the caps cut goes back to cash
  6. Risk / trade  0.5 % of the pot x (score / average score) x stress multiplier (1 / 0.75 / 0.5), kept between 0.15 % and 1 %
  7. Heat cap  6 % of the pot in open risk at once; open risk is read from Kairos
  8. Size now  from the rule's latest signal (entry, stop, lot): India futures lots (even, minimum 2), crypto quantity / notional /
               leverage (max 5x), options and baskets: the risk budget only (premium-based - use the calculator)
ADVISE ONLY: Kairos keeps its own sizes; the plan shows "plan size vs Kairos size" so the two can be compared over ~30 trades.
Paper only. Never places an order. Not financial advice.
"""
from __future__ import annotations

import csv
import importlib
import json
import math
import os
import sys
import time
from datetime import datetime, timedelta, timezone

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
OUT = os.path.join(ROOT, "data_store", "livedesk", "fundmgr")
IST = timezone(timedelta(hours=5, minutes=30))
IN_GROUPS = ("india_ix", "india_stk", "india_opt", "india_swing")
# 2026-11-13 (Nikhil: "keep 50 lac for Indian market .. 2 groups retail 10 lac and big investor (multiples of 50 lac)"): two India investor
# groups, each planned on its own, plus the crypto pot. The old single "india" key still works in the query (it sets the big-investor pot).
RETAIL_CAP, BIG_UNIT = 1_000_000.0, 5_000_000.0
POTS = {"india_retail": {"ccy": "₹", "capital": RETAIL_CAP, "groups": IN_GROUPS, "label": "Retail Investor · ₹10 L"},
        "india_big": {"ccy": "₹", "capital": BIG_UNIT, "groups": IN_GROUPS, "label": "Big Investor · ₹50 L x 1"},
        "crypto": {"ccy": "$", "capital": 10_000.0, "groups": ("crypto",), "label": "Crypto Pot"}}
# 2026-11-13 (Nikhil: "take input from user if they want use leverage or not .. if not then only non leveraged strategies ..
# conservative .. if leverage then margin calculation .. third option could be both"). No Leverage = premium-paid option buying,
# cash delivery baskets and crypto longs at 1x (spot); everything that needs margin (futures, MIS, option selling, perps) is left out.
NOLEV_INDIA = {"stfa": "option buying - premium paid in full", "vcy_night": "long volatility - option buying",
               "n5m": "cash delivery basket", "n5i": "cash delivery basket", "s261123_1_bnf": "cash delivery basket"}
# 2026-11-24 (Nikhil: no leverage everywhere): crypto / metals rules that trade LONG, paid in full at 1x (short-only books need margin)
NOLEV_CRYPTO = {"emapbv3_4h", "qph", "lab_qph", "b4h_v4", "cbcsol", "ras", "lab_x188", "lab_x192e", "lab_x232", "s02", "s04", "s07",
                "t55", "lab_x243_m"}
MARGIN_CAP = 0.60     # leverage mode: margin for every next signal at once should stay under 60 % of the pot
# 2026-11-13 (Nikhil: "for no leverage 80% fund can be used max which user can change, by default 80%"): with only a few
# unleveraged strategies the normal 15 % / 35 % caps left ~55 % invested, so No Leverage gets wider caps and a user-set max use.
NOLEV_USE = 0.80                     # default max share of the pot in use (No Leverage); the tab can change it
NOLEV_CAP_STRAT, NOLEV_CAP_DESK = 0.30, 0.50
LEV_LABEL = {"no": "No Leverage", "yes": "With Leverage"}
TOO_BIG = 1.5   # a futures rule whose 2-lot minimum risks more than 1.5x its budget is left out of that fund and its share re-spread
BASE_RISK, RISK_MIN, RISK_MAX, HEAT_CAP = 0.005, 0.0015, 0.010, 0.06
CAP_STRAT, CAP_DESK, CASH_MIN, CASH_MAX = 0.15, 0.35, 0.20, 0.60
PRIOR_N = 30
# tested profit factor per rule and where it comes from (FINDINGS / project docs, 13 Nov 2026); "assumed" = no clean number yet -> neutral
EDGE = {
    "b4h": (1.20, "assumed: block test 2023-26, ETH net +38 / +62 bps a trade both halves (no PF on file)"),
    "t55": (1.49, "backtest: Trend 55, gold / silver / copper / WTI / natgas 2012-26, 878 trades"),
    "emapbv3_4h": (1.42, "backtest: EMA PB v3 4H, BTC/ETH/SOL/Gold 2017-26"), "emapb_cs": (1.81, "backtest: Calm Shorts 4H, majors"),
    "emapb_1h_cs": (1.32, "backtest: Calm Shorts 1H, majors"), "dom_ix_break": (1.49, "backtest: DOM v4 BREAK, 17 trades (provisional)"),
    "svb": (1.30, "backtest: volume + ADX breaks, 149 trades, +0.17R (picked from a grid)"), "svb_tr": (1.25, "backtest: same entries, trail exit"),
    "qph": (1.20, "assumed: Crypto 30-day high passed (no PF on file)"), "b4h_v4": (1.20, "assumed: ETH 4H break passed (no PF on file)"),
    "n5m": (1.15, "backtest: N500 Momentum 12-1, PROVISIONAL"), "n5i": (1.10, "backtest: N500 Industry Rotation"),
    "sorb": (1.05, "assumed: provisional"), "fsb2": (1.05, "assumed: provisional"), "bkf": (1.00, "assumed: provisional"),
    "cbcsol": (1.10, "assumed: SOL daily lead"), "stfa": (1.10, "assumed: provisional live paper"),
    "istr_n": (1.15, "assumed: tested short-vol family"), "icon_s": (1.15, "assumed: tested short-vol family"),
    "vcy_day": (1.10, "assumed: vol-cycle family"), "vcy_night": (1.05, "assumed: vol-cycle family"),
}
S: dict = globals().get("S") or {"t": 0.0, "last": None, "err": None}


def _A():
    return sys.modules.get("aidesk") or importlib.import_module("aidesk")


def _f(x):
    try:
        v = float(x)
        return v if math.isfinite(v) else None
    except Exception:
        return None


def _pf(xs):
    w = sum(x for x in xs if x > 0); l = -sum(x for x in xs if x <= 0)
    return round(w / l, 2) if l > 0 else (None if not xs else 3.0)


def _rule_rows(A):
    """Each agent rule's own closed P&L list and its latest signal (entry, stop, key) from the trade log."""
    rec, last = {}, {}
    try:
        with open(A.TLOG, newline="", encoding="utf-8") as f:
            for r in csv.DictReader(f):
                k = r.get("rule")
                if k not in A.SOURCES:
                    continue
                if r.get("status") == "closed" and _f(r.get("pnl")) is not None:
                    rec.setdefault(k, []).append(_f(r["pnl"]))
                if str(r.get("opened_ist") or "") >= str((last.get(k) or {}).get("opened_ist") or ""):
                    last[k] = r
    except Exception:
        pass
    return rec, last


def _tilt(fam, group, side_hint, rg):
    t, v = rg.get("trend"), rg.get("vol")
    if fam == "trend":
        if t == "Up":
            return 1.15, f"{rg.get('row') or 'market'} trend Up"
        if t == "Down":
            return (0.6 if group == "crypto" else 0.7), f"{rg.get('row') or 'market'} trend Down (trend longs blocked)"
        return 0.9, f"{rg.get('row') or 'market'} trend {t or 'unclear'}"
    if fam == "shortvol":
        return ({"Hot": 1.2, "Calm": 0.8}.get(v, 1.0)), f"volatility {v or 'unclear'} (short-vol does best when Hot)"
    if fam == "longvol":
        return ({"Calm": 1.15, "Hot": 0.85}.get(v, 1.0)), f"volatility {v or 'unclear'} (long-vol does best from Calm)"
    return ({"Hot": 1.1}.get(v, 1.0)), f"volatility {v or 'unclear'}"


def _size_now(A, rule, group, r, risk_money, cap_money, lev_x=None):
    """What one trade of this rule would look like at today's risk budget, from its latest signal."""
    if not r:
        return {"text": "no signal on file yet - use the calculator"}
    key, entry, stop = r.get("key"), _f(r.get("entry")), _f(r.get("stop"))
    if group in ("india_opt", "india_swing"):
        return {"text": f"risk budget {A_money('₹', risk_money)} a trade - premium / basket sized, use the calculator with the premium and stop"}
    if not entry or not stop or entry == stop:
        return {"text": "latest signal has no stop - use the calculator"}
    dist = abs(entry - stop)
    if group == "crypto":
        cost = entry * (A.CRYPTO_COST + 2 * A.SLIP_PCT["crypto"])
        qty = risk_money / (dist + cost)
        notional = qty * entry
        L = lev_x or A.CRYPTO_LEV
        lev_cap = cap_money * L
        capped = notional > lev_cap
        if capped:
            notional = lev_cap; qty = notional / entry
        margin = notional / L
        return {"qty": round(qty, 6), "notional": round(notional, 2), "margin": round(margin, 2), "lev": L,
                "risk": round(qty * (dist + cost), 2), "stop_pct": round(dist / entry * 100, 2),
                "text": f"{qty:.4g} {key} · {A_money('$', notional)} notional · "
                        + (f"{A_money('$', margin)} cash at 1x (spot, longs only)" if L == 1 else f"{A_money('$', margin)} margin at {L:g}x")
                        + f" · stop {dist / entry * 100:.2f} %"
                        + (" · capped by the strategy's capital" if capped else "")}
    lot = None
    try:
        lot = A._lot(key)
    except Exception:
        pass
    if not lot:
        return {"text": f"lot size for {key} unknown - use the calculator"}
    cost_pts = (A.COST_PTS[key] + 2 * A.SLIP_PTS.get(key, 1.0)) if key in A.COST_PTS else (A.STK_COST + 2 * A.SLIP_PCT["india_stk"]) * entry
    per_lot = (dist + cost_pts) * lot
    lots = int(risk_money // per_lot)
    lots -= lots % 2
    need2 = 2 * per_lot
    mp = A.MARGIN_EST.get(group, 0.2)
    if lots < 2:
        return {"lots": 0, "per_lot_risk": round(per_lot), "text": f"2 lots (the minimum) risk {A_money('₹', need2)} > budget {A_money('₹', risk_money)} - "
                                                                   f"skip at this size, or accept {need2 / risk_money:.1f}x the budget"}
    margin = lots * lot * entry * mp
    return {"lots": lots, "qty": lots * lot, "per_lot_risk": round(per_lot), "risk": round(lots * per_lot), "margin": round(margin),
            "text": f"{lots} lots x {lot} · risk {A_money('₹', lots * per_lot)} · margin ≈ {A_money('₹', margin)} · stop {dist:.1f} pts"}


def A_money(c, v):
    if v is None:
        return "—"
    if c == "₹":
        return f"₹{v / 1e5:.2f} L" if abs(v) >= 1e5 else f"₹{v:,.0f}"
    return f"${v:,.0f}"


def _weigh(A, rows, cash, cap, smult, last, lev="yes"):
    """Risk parity tilted by edge and regime, capped, then each strategy's risk per trade and the size for its next signal."""
    cap_s, cap_d = (NOLEV_CAP_STRAT, NOLEV_CAP_DESK) if lev == "no" else (CAP_STRAT, CAP_DESK)
    tot = sum(r["score"] for r in rows) or 1.0
    for r in rows:
        r["w"] = (1 - cash) * r["score"] / tot
    for _ in range(3):                                   # caps: strategy then desk; the cut goes to cash
        for r in rows:
            r["w"] = min(r["w"], cap_s)
        n_desks = len({r["desk"] for r in rows})
        for d in {r["desk"] for r in rows}:
            dw = sum(r["w"] for r in rows if r["desk"] == d)
            if n_desks >= 3 and dw > cap_d:             # a one-desk pot (crypto) is capped per strategy only
                for r in rows:
                    if r["desk"] == d:
                        r["w"] *= cap_d / dw
    mean_s = (sum(r["score"] for r in rows if r["score"] > 0) / max(1, sum(1 for r in rows if r["score"] > 0))) or 1.0
    for r in rows:
        r["capital"] = round(r["w"] * cap, 2)
        rp = 0.0 if r["score"] == 0 else min(RISK_MAX, max(RISK_MIN, BASE_RISK * r["score"] / mean_s * smult))
        r["risk_pct"] = round(rp * 100, 3)
        r["risk_money"] = round(rp * cap, 2)
        r["size_now"] = (_size_now(A, r["rule"], r["group"], last.get(r["rule"]), r["risk_money"], r["capital"], 1 if lev == "no" else None)
                         if r["score"] > 0 else {"text": r["off"] or "no allocation"})
        r["w_pct"] = round(r["w"] * 100, 2)


def _label(rule):
    """2026-11-23 (polish fix 2): plain strategy name for a rule ID (the same names as the Kairos Book page)."""
    try:
        import sys as _s
        dv = _s.modules.get("deskview")
        if dv is None:
            import importlib
            _s.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
            dv = importlib.import_module("deskview")
        m = (dv._book_meta().get(rule) or {}).get("label")
        return m or getattr(dv, "LABEL", {}).get(rule) or rule
    except Exception:
        return rule


def plan(pots=None, lev="yes", use=None):
    A = _A()
    pots = pots or POTS
    st = A._load_state()
    regs, _ = A._regimes()
    rec, last = _rule_rows(A)
    dd = {}
    try:
        dd = A._drawdown(st.get("closed") or [])
    except Exception:
        pass
    used, byg = A._risk_used(st.get("open") or [])
    out = {"at": datetime.now(IST).strftime("%Y-%m-%d %H:%M:%S"), "pots": {}, "advise_only": True}
    for pk, P in pots.items():
        cap = float(P["capital"]); ccy = P["ccy"]
        rules = [(k, v) for k, v in A.SOURCES.items() if v[2] in P["groups"]]
        # stress for this pot (the strongest reading across its groups)
        flags, notes = 0, []
        for g in P["groups"]:
            key = "BTC" if g == "crypto" else "NIFTY"
            rg = A._regime_of(regs, key, g); fl = A._flags(regs, g, rg)
            if fl.get("n", 0) > flags:
                flags, notes = fl["n"], fl.get("notes") or []
        d_now = (dd.get(ccy) or {}).get("now_dd") or 0.0
        dd_hit = d_now < -0.05 * cap
        base_cash = (1 - (use or NOLEV_USE)) if lev == "no" else CASH_MIN
        cash_top = max(CASH_MAX, base_cash)
        cash = min(cash_top, base_cash + 0.10 * flags + (0.10 if dd_hit else 0.0))
        smult = {0: 1.0, 1: 0.75}.get(flags, 0.5)
        rows = []
        for rule, (desk, fam, group, mode) in rules:
            bt, src = EDGE.get(rule, (1.0, "assumed: no record"))
            xs = rec.get(rule) or []
            live = _pf(xs) if xs else None
            n = len(xs)
            edge = (bt * PRIOR_N + (min(max(live, 0.5), 3.0) if live is not None else bt) * n) / (PRIOR_N + n)
            key = "BTC" if group == "crypto" else "NIFTY"
            rg = A._regime_of(regs, key, group)
            tilt, why_t = _tilt(fam, group, None, rg)
            off = None
            lev_why = ("needs margin (futures / MIS / option selling / perps)" if group not in ("crypto", "metals") or rule not in NOLEV_CRYPTO
                       else "longs only at 1x - shorts need a perp")
            if group != "crypto" and rule in NOLEV_INDIA:
                lev_why = NOLEV_INDIA[rule]
            uses_lev = not (rule in NOLEV_INDIA or (group in ("crypto", "metals") and rule in NOLEV_CRYPTO and lev == "no"))
            if lev == "no" and rule not in NOLEV_INDIA and not (group in ("crypto", "metals") and rule in NOLEV_CRYPTO):
                off = "uses leverage - left out in No Leverage mode"
            elif rule in (st.get("bench") or {}):
                off = "benched by its record"
            elif desk in (st.get("paused") or {}):
                off = "desk paused"
            score = 0.0 if off else max(0.2, min(1.5, (edge - 0.9) / 0.5)) * tilt
            rows.append({"rule": rule, "label": _label(rule), "desk": desk, "family": fam, "group": group, "mode": mode, "edge_bt": bt, "edge_src": src,
                         "live_pf": live, "live_n": n, "edge": round(edge, 2), "tilt": tilt, "tilt_why": why_t, "off": off, "score": round(score, 3),
                         "uses_lev": uses_lev, "lev_why": lev_why})
        live_t = [r["tilt"] for r in rows if not r["off"]]
        weak = bool(live_t) and sum(live_t) / len(live_t) < 0.8          # most of the pot's strategies face an unfavourable market
        if weak:
            cash = min(cash_top, cash + 0.10)
        for _pass in range(4):
            _weigh(A, rows, cash, cap, smult, last, lev)
            big = [r for r in rows if r["score"] > 0 and (r.get("size_now") or {}).get("lots") == 0
                   and (r["size_now"].get("per_lot_risk") or 0) * 2 > TOO_BIG * r["risk_money"]]
            if not big or _pass == 3:
                break
            for r in big:
                r["off"] = (f"too big for this fund: 2 lots (the minimum) risk {A_money(ccy, 2 * r['size_now']['per_lot_risk'])} "
                            f"vs a {A_money(ccy, r['risk_money'])} budget - its share goes to the others")
                r["score"] = 0.0
        invested = sum(r["w"] for r in rows)
        # Kairos comparison (advisory): open trades in this pot, Kairos risk vs the plan's risk per trade
        kair = []
        for t in st.get("open") or []:
            if t.get("group") not in P["groups"]:
                continue
            pr = next((r for r in rows if r["rule"] == t.get("rule")), None)
            kair.append({"rule": t.get("rule"), "name": _label(t.get("rule")), "market": t.get("market"), "side": t.get("side"), "kairos_size": t.get("size_text"),
                         "kairos_risk": t.get("risk_money"), "plan_risk": pr["risk_money"] if pr else None,
                         "plan_size": (pr or {}).get("size_now", {}).get("text") if pr else None})
        open_risk = sum((t.get("risk_money") or 0) for t in st.get("open") or [] if t.get("group") in P["groups"] and t.get("ccy") == ccy)
        desks = {}
        for r in rows:
            desks[r["desk"]] = round(desks.get(r["desk"], 0) + r["w"] * 100, 2)
        live_rows = [r for r in rows if r["score"] > 0]
        m_tot = sum((r.get("size_now") or {}).get("margin") or 0 for r in live_rows if r["uses_lev"])
        cash_tot = sum((r.get("size_now") or {}).get("margin") or 0 for r in live_rows if not r["uses_lev"])
        m_unknown = [r["rule"] for r in live_rows if r["uses_lev"] and not (r.get("size_now") or {}).get("margin")]
        lev_box = {"max_use_pct": round((1 - base_cash) * 100, 1), "mode": lev, "label": LEV_LABEL.get(lev, lev), "margin_next": round(m_tot, 2), "margin_pct": round(m_tot / cap * 100, 2),
                   "margin_cap": round(MARGIN_CAP * cap, 2), "margin_over": m_tot > MARGIN_CAP * cap, "cash_next": round(cash_tot, 2),
                   "margin_unknown": m_unknown, "n_lev": sum(1 for r in live_rows if r["uses_lev"]), "n_nolev": sum(1 for r in live_rows if not r["uses_lev"])}
        out["pots"][pk] = {
            "lev": lev_box,
            "label": (P.get("label") or pk) + " · " + LEV_LABEL.get(lev, lev), "too_big": [r["rule"] for r in rows if str(r.get("off") or "").startswith("too big")],
            "ccy": ccy, "capital": cap, "cash_pct": round((1 - invested) * 100, 2), "cash_min_pct": round(cash * 100, 1),
            "invested_pct": round(invested * 100, 2), "stress_flags": flags, "stress_notes": notes, "stress_mult": smult,
            "drawdown_now": round(d_now, 2), "drawdown_throttle": dd_hit, "weak_market": weak, "heat_cap": round(HEAT_CAP * cap, 2), "open_risk": round(open_risk, 2),
            "heat_pct": round(open_risk / cap * 100, 2), "desks": desks, "rows": sorted(rows, key=lambda r: -r["w"]), "kairos": kair}
    out["rules_note"] = (f"Risk parity tilted by edge and regime · edge = (tested PF x {PRIOR_N} + live PF x n) / ({PRIOR_N} + n) · "
                         f"caps {CAP_STRAT * 100:.0f} % a strategy, {CAP_DESK * 100:.0f} % a desk · cash {CASH_MIN * 100:.0f} % + 10 % per stress flag "
                         f"(+10 % past a 5 % drawdown, +10 % when the average market tilt is under 0.8) · risk a trade {BASE_RISK * 100:.1f} % of the pot x score, {RISK_MIN * 100:.2f}-{RISK_MAX * 100:.0f} % · "
                         f"heat cap {HEAT_CAP * 100:.0f} % open risk")
    return out


def api(q=None):
    """q = 'mult=2,crypto=10000' (big investor = Rs 50 L x mult) · 'retail=1000000' · 'big=10000000' · old 'india=..' sets the big pot.
    Plans are advice only and not saved as settings."""
    pots = json.loads(json.dumps(POTS))
    kv = {}
    if q:
        for part in str(q).split(","):
            if "=" in part:
                k, v = part.split("=", 1)
                kv[k.strip().lower()] = v.strip()
        m = _f(kv.get("mult"))
        if m and m >= 1:
            pots["india_big"]["capital"] = BIG_UNIT * int(m)
        for k, pk in (("india", "india_big"), ("big", "india_big"), ("india_big", "india_big"),
                      ("retail", "india_retail"), ("india_retail", "india_retail"), ("crypto", "crypto")):
            if _f(kv.get(k)):
                pots[pk]["capital"] = max(1.0, _f(kv[k]))
        bc = pots["india_big"]["capital"]
        pots["india_big"]["label"] = (f"Big Investor · ₹50 L x {int(bc // BIG_UNIT)}" if bc % BIG_UNIT == 0
                                      else f"Big Investor · ₹{bc / 1e5:g} L")
        rc = pots["india_retail"]["capital"]
        pots["india_retail"]["label"] = f"Retail Investor · ₹{rc / 1e5:g} L"
    lev = str(kv.get("lev") or "yes").lower()     # 24 Nov 11:13 (Nikhil): leverage kept - the user chooses again
    lev = lev if lev in ("no", "yes", "both") else "yes"
    use = _f(kv.get("use"))                                      # No Leverage max use, in % (default 80)
    use = min(1.0, max(0.1, use / 100)) if use else NOLEV_USE
    try:
        if lev == "both":                                   # the same pots planned twice, side by side
            p = plan(pots, "no", use); p2 = plan(pots, "yes")
            p["pots"] = {k2: v2 for k in pots for k2, v2 in ((k + "__no", p["pots"][k]), (k + "__yes", p2["pots"][k]))}
        else:
            p = plan(pots, lev, use)
            p["pots"] = {k + "__" + lev: v for k, v in p["pots"].items()}
        p["lev_mode"] = lev
        S.update(last=p, err=None, t=time.time())
        try:
            os.makedirs(OUT, exist_ok=True)
            day = p["at"][:10]
            f = os.path.join(OUT, f"plan_{day}.jsonl")
            if not os.path.exists(f) or time.time() - os.path.getmtime(f) > 1800:     # a plan record every 30 minutes
                with open(f, "a") as fh:
                    fh.write(json.dumps(p, default=str) + "\n")
        except Exception:
            pass
        return p
    except Exception as e:
        S["err"] = f"{type(e).__name__}: {e}"[:200]
        return {"err": S["err"], "last": S.get("last")}
