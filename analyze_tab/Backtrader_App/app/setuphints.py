"""SETUP HINTS for the Orderflow tab (2026-11-21, Nikhil: "see if anything can be added to Kairos for optimized setup hinting ...
do you think Kairos should have chart based setup hinting").

For the market on screen it answers one question: "which TESTED setups matter here right now?" - read only, no orders, not advice.
  1. Tested strategies on this market, best evidence first: Qualified -> Confirmed (needs a live rule) -> Shortlist.
     Each with its backtest on THIS market (PF, trades) and how it did in TODAY's Trend x Volatility regime
     (Strategy Library regime grid: this market's cell if 20+ trades, else the strategy's pooled cell) -> Fits / Weak / Few Trades.
  2. Live now: Kairos Desk open paper trades and Kairos Lab open forward trades on this market (failed backtests are not run).
  3. Order-flow patterns graded Promising / Strong by the scenario study for this market's group (pattern hints with evidence).
  4. What is NOT evidence: the chart's own marks (absorption, trapped, sweeps ...) and the tracker's setup chip are descriptive.
Sources: data_store/strategy_library/library.json, livedesk/aidesk/state.json, livedesk/fwdlab/summary.json,
         research/ofstudy/latest.json. Served by livedesk at /api/livedesk/setuphints?m=<market>; cached 60 s per market."""
from __future__ import annotations

import json
import os
import re
import time

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
DS = os.path.join(ROOT, "data_store")
F = {"lib": os.path.join(DS, "strategy_library", "library.json"), "desk": os.path.join(DS, "livedesk", "aidesk", "state.json"),
     "lab": os.path.join(DS, "livedesk", "fwdlab", "summary.json"), "ofs": os.path.join(DS, "research", "ofstudy", "latest.json")}
RANK = {"Qualified": 0, "Confirmed · Needs Live Rule": 1, "Shortlist": 2}
TW = {"Up": "Bullish", "Flat": "Sideways", "Down": "Bearish"}
VW = {"Calm": "Calm", "Normal": "Normal", "Busy": "Volatile", "Hot": "Very Volatile"}
ALIAS = {"PAXG": "GOLD", "XAU": "GOLD", "XAUT": "GOLD", "GC": "GOLD", "XAG": "SILVER", "SI": "SILVER", "HG": "COPPER",
         "MCX CRUDE": "CRUDE", "WTI CRUDE": "CRUDE", "CRUDE OIL": "CRUDE", "CL": "CRUDE", "NATURAL GAS": "NATGAS", "NG": "NATGAS",
         "NIFTY 50": "NIFTY", "BANK NIFTY": "BANKNIFTY", "NIFTYBEES": "NIFTY", "BANKBEES": "BANKNIFTY"}
MAJORS = {"BTC", "ETH", "SOL"}
METALS = {"GOLD", "SILVER", "COPPER", "CRUDE", "NATGAS", "ALUMINIUM", "ALUMINUM"}
_C: dict = {}


def norm(m) -> str:
    s = str(m or "").strip().upper()
    s = re.sub(r"\s+\d{4}-\d\d-\d\d.*$", "", s)                     # "SENSEX 2026-11-19" (an option expiry)
    s = re.sub(r"_(1D|4H|1H|15M|5M|30M)(_EPB20)?$", "", s)
    if s.startswith("US_"):
        s = s[3:]
    s = s.replace("_COMEX", "").replace("_WTI", "").replace("_CASH", "")
    if s.endswith("USDT") and len(s) > 4:
        s = s[:-4]
    return ALIAS.get(s, s)


def _j(k):
    try:
        return json.load(open(F[k]))
    except Exception:
        return {}


def _scope(key):
    if key in MAJORS:
        return "Crypto Majors · 12 Mo"
    if key in METALS:
        return "Metals & Energy · Live"
    if key in ("NIFTY", "BANKNIFTY", "SENSEX"):
        return "India Index · Live"
    if re.fullmatch(r"[A-Z0-9]{2,12}", key) and key not in METALS:
        return None                                                  # crypto alt or Indian stock - decided by the caller's desk
    return None


def _fit(cell):
    n, pf = (cell or {}).get("n") or 0, (cell or {}).get("pf")
    if n < 20 or pf is None:
        return "Few Trades", n, pf
    return ("Fits Today" if pf >= 1.2 else "Weak Today" if pf < 1.0 else "Neutral Today"), n, pf


def build(market: str, desk: str = "") -> dict:
    key = norm(market)
    ck = f"{key}|{desk}"
    if ck in _C and time.time() - _C[ck][0] < 60:
        return _C[ck][1]
    lib = _j("lib")
    rows, today_reg, today_raw = [], None, None
    for sid, e in (lib.get("strategies") or {}).items():
        st = e.get("status")
        if st not in RANK:
            continue
        for mname, md in (e.get("markets_detail") or {}).items():
            if norm(mname) != key:
                continue
            kp = md.get("kpi") or {}
            td = (md.get("today") or [{}])[0] or {}
            reg = f"{TW.get(td.get('trend'), td.get('trend') or '?')} · {VW.get(td.get('vol'), td.get('vol') or '?')}" if td.get("trend") else None
            today_reg = today_reg or reg
            mc, pc = td.get("market_cell") or {}, td.get("cell") or {}
            rg = e.get("regime") or {}
            vol_c = (rg.get("by_vol") or {}).get(td.get("vol")) or {}
            tr_c = (rg.get("by_trend") or {}).get(td.get("trend")) or {}
            vname, tname = VW.get(td.get("vol"), td.get("vol")), TW.get(td.get("trend"), td.get("trend"))
            use, basis = {}, ""
            for c, b_ in ((mc, f"{reg} on this market"), (pc, f"{reg}, all its markets"),
                          (vol_c, f"{vname} days (any trend), all its markets"), (tr_c, f"{tname} days (any volatility), all its markets")):
                if (c.get("n") or 0) >= 20:
                    use, basis = c, b_
                    break
            fit, n, pf = _fit(use)
            if not use:
                basis = f"fewer than 20 past trades in {reg}"
            if not td.get("trend"):
                rows.append({"_late": e, "id": sid, "name": e.get("name"), "status": st, "tf": e.get("timeframe"), "side": e.get("side"),
                             "pf": kp.get("pf"), "n": kp.get("n"), "win": kp.get("win"), "pos_years": kp.get("pos_years"),
                             "live": bool(e.get("live_rules")), "where": e.get("live_where")})
                break
            today_raw = today_raw or (td.get("trend"), td.get("vol"))
            rows.append({"id": sid, "name": e.get("name"), "status": st, "tf": e.get("timeframe"), "side": e.get("side"),
                         "pf": kp.get("pf"), "n": kp.get("n"), "win": kp.get("win"), "pos_years": kp.get("pos_years"),
                         "regime": reg, "fit": fit, "fit_n": n, "fit_pf": pf, "fit_basis": basis,
                         "live": bool(e.get("live_rules")), "where": e.get("live_where")})
            break
    if not today_raw:                                            # no Qualified strategy on this market: read today's regime from the Regime Board
        try:
            rb = json.load(open(os.path.join(DS, "livedesk", "regimeboard", "latest.json"))).get("rows") or {}
            names = {"NIFTY": "Nifty 50", "BANKNIFTY": "Bank Nifty", "GOLD": "metals|Gold", "SILVER": "metals|Silver", "COPPER": "metals|Copper",
                     "CRUDE": "global|Crude (WTI)", "NATGAS": "global|Natural gas", "SPX": "us|S&P 500", "ES": "us|S&P 500",
                     "NQ": "us|Nasdaq 100", "NDX": "us|Nasdaq 100"}
            x = rb.get(names.get(key, f"crypto|{key}")) or {}
            if x.get("trend_state"):
                today_raw = (x["trend_state"], x.get("vol_state"))
                today_reg = f"{TW.get(today_raw[0], today_raw[0])} · {VW.get(today_raw[1], today_raw[1])}"
        except Exception:
            pass
    for r in rows:                                               # setups with no "today" record (Shortlist / Confirmed): use the market's regime
        e = r.pop("_late", None)
        if e is None:
            continue
        r["regime"] = today_reg
        use, basis = {}, "no regime record for this setup yet"
        if today_raw:
            rg = e.get("regime") or {}
            g = ((rg.get("grid") or {}).get(today_raw[0]) or {}).get(today_raw[1]) or {}
            for c, b_ in ((g, f"{today_reg}, all its markets"),
                          ((rg.get("by_vol") or {}).get(today_raw[1]) or {}, f"{VW.get(today_raw[1], today_raw[1])} days (any trend), all its markets"),
                          ((rg.get("by_trend") or {}).get(today_raw[0]) or {}, f"{TW.get(today_raw[0], today_raw[0])} days (any volatility), all its markets")):
                if (c.get("n") or 0) >= 20:
                    use, basis = c, b_
                    break
            if not use:
                basis = f"fewer than 20 past trades in {today_reg}"
        r["fit"], r["fit_n"], r["fit_pf"] = _fit(use)
        r["fit_basis"] = basis
    order = {"Fits Today": 0, "Neutral Today": 1, "Few Trades": 2, "Weak Today": 3}
    rows.sort(key=lambda r: (RANK[r["status"]], order.get(r["fit"], 9), -(r["pf"] or 0)))
    # live now
    dk = _j("desk")
    try:                                                   # 2026-11-24: plain strategy names (app/deskview.py, one source)
        import deskview as _dv; _nm = _dv.name
    except Exception:
        _nm = str
    desk_open = [{"rule": t.get("rule"), "name": _nm(t.get("rule")), "side": t.get("side"), "entry": t.get("entry"), "stop": t.get("stop"), "target": t.get("target"),
                  "pnl": t.get("pnl_open"), "ccy": t.get("ccy"), "opened": str(t.get("opened") or t.get("t") or "")[:16]}
                 for t in (dk.get("open") or []) if norm(t.get("market")) == key]
    lab = _j("lab")
    st_by = {r["sid"]: r for r in (lab.get("table") or [])}
    lab_open = []
    for t in (lab.get("open") or []):
        if norm(t.get("market")) != key:
            continue
        r = st_by.get(t.get("sid")) or {}
        if r.get("status") in ("Failed Backtest", "Retired"):
            continue
        lab_open.append({"sid": t.get("sid"), "name": (t.get("name") or "")[:70], "side": t.get("side"), "entry_time": str(t.get("entry_time"))[:16],
                         "ret": t.get("ret"), "status": r.get("status"), "backtest": r.get("backtest"), "fwd_pf": (r.get("metrics") or {}).get("pf"),
                         "fwd_n": (r.get("metrics") or {}).get("n")})
    grp = {}                                                     # one line per strategy: count of open trades, the oldest entry
    for o in lab_open:
        g = grp.setdefault(o["sid"], {**o, "open_n": 0})
        g["open_n"] += 1
        g["entry_time"] = min(g["entry_time"], o["entry_time"])
    lab_open = list(grp.values())
    lab_open.sort(key=lambda x: ({"Graduate": 0, "Watch": 1}.get(x["status"], 2), -(x["fwd_pf"] or 0)))
    # order-flow patterns with evidence
    sc = _scope(key)
    if sc is None and desk:
        sc = "Crypto Alts · Live" if desk == "crypto" else "India Stocks · Live" if desk == "nifty" else "Metals & Energy · Live"
    ofs = _j("ofs")
    pats = [{"label": t.get("label"), "tf": t.get("tf"), "verdict": t.get("verdict"), "n": t.get("n"), "win": t.get("win"),
             "net": t.get("net1"), "streak": t.get("streak"), "kind": t.get("kind")}
            for t in (ofs.get("tests") or []) if t.get("scope") == sc and t.get("verdict") in ("Strong", "Promising")]
    pats.sort(key=lambda x: (x["verdict"] != "Strong", -(x["net"] or 0)))
    v = {"ok": True, "market": market, "key": key, "regime_today": today_reg, "strategies": rows[:12], "n_strategies": len(rows),
         "desk_open": desk_open, "lab_open": lab_open[:8], "patterns": pats[:6], "pattern_scope": sc, "ofs_at": ofs.get("at"),
         "note": "Hints only - ranked by tested evidence. Not a signal to trade, not advice. Chart marks (absorption, trapped, sweeps) "
                 "and the tracker's setup chip are descriptive and have not passed a backtest."}
    _C[ck] = (time.time(), v)
    return v
