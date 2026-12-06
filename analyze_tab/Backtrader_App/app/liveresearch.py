"""LIVE RESEARCH (2026-12-02, Nikhil: "NOW BUILD THIS ON DASHBOARD" - Analyze & Live Research Plan v3, for paying users).
Rev 2 (2026-12-02 21:10, Nikhil: "check the calculations and logics once again .. remove simulated, fake and hallucinated numbers"):
every number is now read from a source file at request time - nothing is typed in by hand:
  * strategy verdicts / backtest figures  -> the Backtest page scorecard (fwdpause._load(): MASTER_BACKTESTER market_scorecard)
  * paper trades of Forward-Test setups    -> data_store/livedesk/fwdlab/forward_trades.json (ALL trades; summary.json keeps only
                                              the latest 200 open / closed of 10,000+ setups, which had undercounted 170 open -> 35)
                                              + summary.json for 'dashboard' rows (not in forward_trades.json)
  * OG01 paper trades                      -> data_store/livedesk/og01/state.json
  * VC01 signals / paper trades            -> data_store/livedesk/vcscan/state.json (win rate / PF computed here from its closed list)
  * gamma readings                         -> data_store/livedesk/gexpro/state.json (evening, bhavcopy) and app/optlab.gex (live)
  * the "what it has meant" lines          -> quoted from MASTER_BACKTESTER FINDINGS_gex_india.md / FINDINGS_groww_orb_gex.md
                                              (tables copied exactly; file + table named on the page)
Three layers, one gate:
  A  LIVE SIGNALS  forward_ok setup (strategy Passed on the Backtest page) with >= A_MIN_N closed paper trades and paper PF >= A_MIN_PF.
  B  PAPER TRACK   forward_ok but the paper record is short / below PF 1, plus OG01 and VC01 - full record, losers included.
  C  CONTEXT       readings with a tested meaning. Never a trade instruction.
Wording mode "full" (side / entry / stop shown) or "research" ("conditions met", no side or price) - config.json; preview switch on the page.
Paper / research only. Nothing here is sent to a broker. Not investment advice."""
from __future__ import annotations

import json
import os
import time
from datetime import datetime, timedelta, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
LD = os.path.join(ROOT, "data_store", "livedesk")
OUT = os.path.join(LD, "liveresearch")
CFG = os.path.join(OUT, "config.json")
IST = timezone(timedelta(hours=5, minutes=30))
A_MIN_N = 20          # closed paper trades needed before a setup can be a Live Signal (policy, shown on the page)
A_MIN_PF = 1.0        # and its paper profit factor (policy, shown on the page)
MAX_CARDS = 24        # open paper positions shown as cards (the rest are counted)
_C: dict = {}

# Tested meaning of the gamma sign. Figures copied from the FINDINGS tables named in "src"; nothing estimated.
GMEANT = {
    ("NIFTY", "negative"): {"t": "From Jul 2014 to Nov 2026, the day after a negative evening reading had a 22% bigger high-low range on "
                                 "average (1.25% vs 1.03%), mostly on volatile days (calm days +4%; 9 of 13 years). A bigger range, not a direction.",
                            "src": "FINDINGS_gex_india.md, Test A"},
    ("NIFTY", "positive"): {"t": "On days after a positive reading the three opening-range setups together had PF 0.96 after costs (2022-26) - "
                                 "no edge. No trade rule is built on positive days.",
                            "src": "FINDINGS_groww_orb_gex.md, results table"},
    ("BANKNIFTY", "negative"): {"t": "From Oct 2024 to Oct 2026, a negative reading at 09:29 came before a 31% bigger rest-of-day range "
                                     "(1.20% vs 0.92%), in each of 2024, 2025 and 2026. Trade rules built on it failed (12 of 12).",
                                "src": "FINDINGS_gex_india.md, Range After 09:30"},
    ("BANKNIFTY", "positive"): {"t": "No edge was found on positive readings.", "src": "FINDINGS_gex_india.md"},
}


def _j(p, default):
    try:
        with open(p) as f:
            return json.load(f)
    except Exception:
        return default


def _now():
    return datetime.now(IST)


def mode():
    m = (_j(CFG, {}) or {}).get("mode")
    return m if m in ("full", "research") else "full"


def set_mode(m):
    if m not in ("full", "research"):
        return mode()
    os.makedirs(OUT, exist_ok=True)
    tmp = CFG + ".tmp"
    with open(tmp, "w") as f:
        json.dump({"mode": m, "at": _now().strftime("%Y-%m-%d %H:%M")}, f)
    os.replace(tmp, CFG)
    return m


def _cached(key, ttl, fn):
    c = _C.get(key)
    if c and time.time() - c[0] < ttl:
        return c[1]
    v = fn()
    _C[key] = (time.time(), v)
    return v


def _fmt(v, d=2):
    return "–" if v is None else f"{v:,.{d}f}"


def _pf(v):
    """Profit factor text. 99 is the scorecard / lab placeholder for 'no losing trade' - never shown as a number."""
    if v is None:
        return "–"
    return "no losing trade" if v >= 99 else f"{v:.2f}"


def _rec_stats(vals):
    """n, PF, wins from a list of closed-trade results (same formula as fwdlab.metrics)."""
    n = len(vals); g = sum(v for v in vals if v > 0); l = -sum(v for v in vals if v < 0)
    return {"n": n, "pf": round(g / l, 2) if l else (99.0 if g else None), "won": sum(1 for v in vals if v > 0)}


# ------------------------------------------------------------------ Backtest page scorecard (source of every verdict)
def _scorecard():
    def go():
        try:
            import fwdpause as FP
            FP._load()
            return FP._C.get("S") or {}
        except Exception:
            return {}
    return _cached(("sc",), 300, go)


def _bt_line(key):
    """One honest line from the scorecard for a strategy key, or '' when it is not on the Backtest page."""
    s = _scorecard().get(key) or {}
    p = s.get("pooled") or {}
    if not s:
        return ""
    yrs = sorted((p.get("yearly_pct") or {}).keys())
    span = f"{yrs[0]}-{yrs[-1]}" if yrs else "–"
    out = (f"Backtest page: {s.get('status', '–')} (passed: {', '.join(s.get('passed') or []) or 'none'}"
           + (f"; watch: {', '.join(s.get('watch') or [])}" if s.get("watch") else "") + ")")
    if p.get("trades"):
        out += (f" · {p['trades']} trades {span}, win {_fmt(p.get('win_pct'), 1)}%, PF {_pf(p.get('pf_backtest'))} (unseen 30% "
                f"{_pf(p.get('pf_unseen'))}, 3x costs {_pf(p.get('pf_3x_costs'))})"
                + (f", risk:reward 1 : {_fmt(p.get('rr'))}" if p.get("rr") is not None else ""))
    return out


# ------------------------------------------------------------------ the gate (layer A / B)
def gate(S):
    """sid -> {layer, key, name, n, pf, win, markets, src}. Only forward_ok setups (strategy Passed on the Backtest page)."""
    def go():
        try:
            import fwdpause as FP
        except Exception:
            return {}
        out = {}
        for r in S.get("table") or []:
            if r.get("status") not in ("Forward", "Watch", "Graduate"):
                continue
            sid = r.get("sid")
            try:
                if not FP.forward_ok(sid):
                    continue
                b = FP.backtest_stats(sid) or {}
            except Exception:
                continue
            m = r.get("metrics") or {}
            n = int(m.get("n") or 0); pf = m.get("pf")
            out[sid] = {"layer": "A" if n >= A_MIN_N and pf is not None and pf >= A_MIN_PF else "B", "key": b.get("key"),
                        "name": r.get("name") or b.get("key") or sid, "n": n, "pf": pf, "win": m.get("win"),
                        "markets": r.get("markets") or [], "src": r.get("src")}
        return out
    return _cached(("gate", S.get("at")), 300, go)


def _trades(S, gt):
    """Every open / closed paper trade of the gated setups (full store, not the capped summary)."""
    F = _j(os.path.join(LD, "fwdlab", "forward_trades.json"), {})
    recs = [v for v in (F.values() if isinstance(F, dict) else F) if v.get("sid") in gt]
    seen = {(v.get("sid"), v.get("market"), str(v.get("entry_time"))) for v in recs}
    for t in (S.get("open") or []) + (S.get("closed") or []):          # 'dashboard' rows live only in the summary
        k = (t.get("sid"), t.get("market"), str(t.get("entry_time")))
        if t.get("sid") in gt and k not in seen:
            recs.append(t); seen.add(k)
    return recs


def _res(t):
    """Result text + value for one forward-lab trade. Units by source (checked 2 Dec): tv / lab / bt / book / ft = fraction of
    notional; dashboard = money in 'ccy' with 'r' = R multiple when closed."""
    if t.get("r") not in (None, ""):
        try:
            v = float(t["r"]); return f"{v:+.2f} R", v
        except Exception:
            pass
    v = t.get("ret")
    if v is None:
        return "–", 0.0
    v = float(v)
    if t.get("ccy"):
        return f"{v:+,.2f} {t['ccy']}", v
    return f"{v * 100:+.2f}%", v


# ------------------------------------------------------------------ named paper rules
def _og01(today):
    S = _j(os.path.join(LD, "og01", "state.json"), {})
    days = S.get("days") or {}
    d = days.get(today) or {}
    allt = S.get("trades") or []
    tr = [t for t in allt if t.get("day") == today]
    closed = [t for t in allt if t.get("status") == "closed"]
    pnl_of = lambda t: (t.get("legs") or {}).get("pnl")
    wins = sum(1 for t in closed if (pnl_of(t) or 0) > 0)
    pnl = sum((pnl_of(t) or 0) for t in closed)
    if tr and tr[-1].get("status") != "closed":
        st = "IN TRADE"
    elif tr:
        st = "CLOSED TODAY"
    elif d.get("trade_day") and d.get("done"):
        st = "NO SIGNAL TODAY"
    elif d.get("trade_day"):
        st = "WATCHING"
    elif d:
        st = "NO TRADE DAY"
    else:
        st = "WAITING"
    t = tr[-1] if tr else None
    g = d.get("gex")
    chips = [{"t": f"Evening GEX {d.get('gex_date') or '–'}: " + ("negative" if g is not None and g < 0 else "positive" if g is not None else "–"),
              "ok": bool(d.get("trade_day"))}]
    if t:
        chips.append({"t": t.get("setup") or "setup", "ok": True})
    log = [{"at": f"{x.get('day')} {str(x.get('opened') or '')[11:16]}".strip(), "name": "OG01 Nifty ORB", "market": "NIFTY",
            "side": x.get("side"), "res": f"₹{pnl_of(x):+,.0f}" if pnl_of(x) is not None else "–", "v": pnl_of(x) or 0, "layer": "B"}
           for x in closed]
    proof = _bt_line("OG01")
    proof += (" · " if proof else "") + (f"paper (2 lots): {len(closed)} closed, {wins} won, ₹{pnl:+,.0f} net" if closed else "paper: no closed trades yet")
    return {"layer": "B", "id": "OG01", "title": "OG01 · Nifty ORB on negative-gamma days", "market": "NIFTY", "status": st,
            "note": d.get("status") or "Waiting for the evening GEX reading.",
            "side": (t or {}).get("side"), "entry": (t or {}).get("entry"), "stop": (t or {}).get("stop"), "since": (t or {}).get("opened"),
            "chips": chips, "proof": proof, "tab": "lab"}, log, closed


def _vc01():
    S = _j(os.path.join(LD, "vcscan", "state.json"), {})
    if not S:
        return None, [], []
    new = S.get("new") or []; op = S.get("open") or []; cl = S.get("closed") or []
    nifty = [x for x in new if x.get("index")]
    pnl = [x.get("pnl_pct") for x in cl if x.get("pnl_pct") is not None]
    g = sum(v for v in pnl if v > 0); l = -sum(v for v in pnl if v < 0)
    won = sum(1 for v in pnl if v > 0)
    paper = (f"paper (equal weight, % per trade): {len(pnl)} closed, {won} won ({100 * won / len(pnl):.0f}%), "
             f"PF {g / l:.2f}" if pnl and l else f"paper: {len(pnl)} closed, {won} won") if pnl else "paper: no closed trades yet"
    chips = [{"t": f"{len(new)} qualified for {S.get('scan_day') or '–'}", "ok": bool(new)},
             {"t": "Nifty: " + ((nifty[0].get("side") if mode() == "full" else "signal") if nifty else "no signal"), "ok": bool(nifty)},
             {"t": f"{len(op)} paper trades open", "ok": None}]
    log = [{"at": f"{x.get('exit_day') or ''}", "name": "VC01 Daily", "market": x.get("sym"), "side": (x.get("side") or "").lower(),
            "res": f"{x['pnl_pct']:+.2f}%" if x.get("pnl_pct") is not None else "–", "v": x.get("pnl_pct") or 0, "layer": "B"} for x in cl]
    bt = _bt_line("VC01")
    return {"layer": "B", "id": "VC01", "title": "VC01 Daily · NIFTY + Nifty 500", "market": "NIFTY / NSE stocks",
            "status": f"{len(new)} QUALIFIED" if new else "NO NEW SIGNALS",
            "note": f"Scan {S.get('scanned_at') or '–'} IST · entries at the {S.get('scan_day') or 'next'} open. "
                    "Nifty 500 stocks use the NIFTY rule but were not backtested - a live paper test.",
            "chips": chips, "proof": (bt + " · " if bt else "") + paper, "tab": "vcscan"}, log, cl


# ------------------------------------------------------------------ context (layer C)
def _context(S, now):
    reg = S.get("regime_now") or {}
    G = _j(os.path.join(LD, "gexpro", "state.json"), {})
    ev = G.get("evening") or {}
    eday = sorted(ev)[-1] if ev else None
    gam = {}
    for sym in ("NIFTY", "BANKNIFTY"):
        e = (ev.get(eday) or {}).get(sym) if eday else None
        live = None
        try:
            import optlab as O
            L = O.gex(sym)
            if not L.get("err"):
                live = {k: L.get(k) for k in ("regime", "flip", "call_wall", "put_wall", "spot", "at", "day", "dealer_total")}
        except Exception:
            pass
        ee = None
        if e:
            ee = {k: e.get(k) for k in ("regime", "flip", "call_wall", "put_wall", "spot", "near_zero", "gex_cr")}
            ee["day"] = eday
        gam[sym] = {"evening": ee, "live": live}
    chip3 = lambda r, fl: [{"t": f"flip {r['flip']:,.0f}" if r.get("flip") else f"no flip within {fl}", "ok": None},
                           {"t": f"call wall {r['call_wall']:,.0f}" if r.get("call_wall") else "call wall –", "ok": None},
                           {"t": f"put wall {r['put_wall']:,.0f}" if r.get("put_wall") else "put wall –", "ok": None}]
    cards = []
    ne = gam["NIFTY"]["evening"] or {}
    if ne.get("regime"):
        m = GMEANT.get(("NIFTY", ne["regime"])) or {}
        cards.append({"layer": "C", "id": "ctx-nifty-gex", "title": f"Nifty evening gamma: {ne['regime']}" + (" (near zero)" if ne.get("near_zero") else ""),
                      "market": "NIFTY", "status": "CONTEXT", "note": m.get("t", ""), "chips": chip3(ne, "±10%"),
                      "proof": f"Reading: NSE bhavcopy {ne.get('day')}, classic sign (the tested method) · source: {m.get('src', '–')}", "tab": "fno"})
    bl = gam["BANKNIFTY"]["live"] or {}
    if bl.get("regime") and bl.get("day") == now.strftime("%Y-%m-%d"):
        m = GMEANT.get(("BANKNIFTY", bl["regime"])) or {}
        cards.append({"layer": "C", "id": "ctx-bn-gex", "title": f"Bank Nifty live gamma: {bl['regime']}", "market": "BANKNIFTY", "status": "CONTEXT",
                      "note": m.get("t", "") + f" The tested reading is at 09:29; this one is from {bl.get('at')}.", "chips": chip3(bl, "±4%"),
                      "proof": f"Live 3-minute option-chain snapshots, dealer model · source: {m.get('src', '–')}", "tab": "fno"})
    strip = [{"k": "Regime · Nifty", "v": reg.get("NIFTY") or "–"}, {"k": "Regime · BTC", "v": reg.get("BTC") or "–"},
             {"k": f"Nifty gamma (evening {ne.get('day') or '–'})", "v": (ne.get("regime") or "–").capitalize(),
              "tone": "neg" if ne.get("regime") == "negative" else "pos" if ne.get("regime") else None},
             {"k": "Nifty gamma flip", "v": f"{ne['flip']:,.0f}" if ne.get("flip") else "–"},
             {"k": "Regime · Gold", "v": reg.get("GOLD") or "–"}, {"k": "Regime · Crude", "v": reg.get("CRUDE") or "–"}]
    return {"regime": reg, "gamma": gam, "strip": strip}, cards


# ------------------------------------------------------------------ page
def build():
    now = _now(); today = now.strftime("%Y-%m-%d"); month = today[:7]
    S = _j(os.path.join(LD, "fwdlab", "summary.json"), {})
    gt = gate(S) if S else {}
    recs = _trades(S, gt) if gt else []
    # paper record per setup from its own closed trades (summary metrics can lag the trade store), then the A / B layer
    per = {}
    for t in recs:
        if t.get("status") == "closed":
            per.setdefault(t["sid"], []).append(_res(t)[1])
    for sid, g in gt.items():
        st = _rec_stats(per.get(sid, []))
        g["n"], g["pf"], g["won"] = st["n"], st["pf"], st["won"]
        g["layer"] = "A" if st["n"] >= A_MIN_N and st["pf"] is not None and st["pf"] >= A_MIN_PF else "B"
    opens = sorted([t for t in recs if t.get("status") == "open"], key=lambda t: str(t.get("entry_time")), reverse=True)
    closed = [t for t in recs if t.get("status") == "closed"]
    cards = []
    for t in opens:
        g = gt[t["sid"]]
        txt, v = _res(t)
        bt = _bt_line(g.get("key")) if g.get("key") else ""
        cards.append({"layer": g["layer"], "id": t.get("sid"), "title": g["name"], "market": t.get("market") or ", ".join(g["markets"][:3]),
                      "status": "IN TRADE", "side": t.get("side"), "since": t.get("entry_time"), "open_res": txt,
                      "note": f"Paper position open since {str(t.get('entry_time'))[:16]} · now {txt}",
                      "chips": [{"t": f"regime {t.get('trend')} · {t.get('vol')}", "ok": None}] if t.get("trend") else [],
                      "proof": (bt or f"Backtest page: Passed ({g.get('key') or '–'})")
                               + f" · this setup's paper record: {g['n']} closed, {g.get('won', 0)} won, PF {_pf(g['pf'])}"
                               + ("" if g["layer"] == "A" else f" (a Live Signal needs {A_MIN_N}+ with PF ≥ {A_MIN_PF})"),
                      "tab": "lab"})
    log = []
    for t in closed:
        g = gt[t["sid"]]; txt, v = _res(t)
        log.append({"at": str(t.get("exit_time") or "")[:16], "name": g["name"], "market": t.get("market"), "side": t.get("side"),
                    "res": txt, "v": v, "layer": g["layer"]})
    og, oglog, ogcl = _og01(today)
    vc, vclog, vccl = _vc01()
    ctx, ccards = _context(S, now)
    log_all = sorted(log + oglog + vclog, key=lambda x: x["at"], reverse=True)
    A = [c for c in cards if c["layer"] == "A"]
    Bf = [c for c in cards if c["layer"] == "B"]
    B = [og] + ([vc] if vc else []) + Bf[:MAX_CARDS]
    tod = [x for x in log_all if x["at"].startswith(today)]
    mon = [x for x in log_all if x["at"].startswith(month)]
    score = {"today_closed": len(tod), "today_won": sum(1 for x in tod if x["v"] > 0),
             "month_closed": len(mon), "month_won": sum(1 for x in mon if x["v"] > 0),
             "open_paper": len(opens) + len((_j(os.path.join(LD, "vcscan", "state.json"), {}) or {}).get("open") or [])
                           + sum(1 for t in ((_j(os.path.join(LD, "og01", "state.json"), {}) or {}).get("trades") or []) if t.get("status") != "closed"),
             "open_lab": len(opens), "cards_hidden": max(0, len(Bf) - MAX_CARDS),
             "a_setups": sum(1 for g in gt.values() if g["layer"] == "A"), "b_setups": sum(1 for g in gt.values() if g["layer"] == "B"),
             "strategies": len({g.get("key") for g in gt.values()}), "max_fwd_n": max([g["n"] for g in gt.values()] or [0]),
             "lab_start": S.get("lab_start")}
    return {"ok": True, "at": now.strftime("%Y-%m-%d %H:%M:%S"), "lab_at": S.get("at"), "mode": mode(),
            "gate": {"min_n": A_MIN_N, "min_pf": A_MIN_PF}, "context": ctx,
            "layers": {"A": A, "B": B, "C": ccards}, "log": log_all[:40], "score": score}


def api(q=None):
    q = q or {}
    if q.get("mode"):
        set_mode(q["mode"] if isinstance(q["mode"], str) else q["mode"][0])
        _C.pop(("page",), None)
    return _cached(("page",), 30, build)
