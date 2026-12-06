"""KAIROS DESK - BOOK COCKPIT data (22 Nov 2026, Nikhil: "Option A" of the Kairos Desk review).

One question first: is the QUALIFIED book working? Everything here is read from what the Desk already computes
(app/aidesk.py api(), app/kairoswatch.py api()) plus the trade log and Kairos Lab - nothing is recomputed differently.
  strip    the qualified book since its start date: agent trades, net, PF, open risk, days since the last trade / signal
  book     one row per qualified rule: live signals, agent takes / skips, gate now (long / short), Lab forward record, Learning x/30
  reasons  why no trade, grouped by reason (one line per reason, the rules it blocks)
  legacy   the removed books' record (before the book change), shown as one grey line
Display only - it never changes what Kairos trades. Paper only.
"""
from __future__ import annotations

import csv
import json
import os

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
DS = os.path.join(ROOT, "data_store", "livedesk")
TLOG = os.path.join(DS, "trade_log.csv")
BOOKS = os.path.join(DS, "aidesk", "books.json")
LAB = os.path.join(DS, "fwdlab")
LAB_SID = {"s02": "book:S02", "s07": "book:S07", "ras": "ft:ReinforcedAverage", "emapb_cs": "dash:emapb_cs",
           "emapb_1h_cs": "dash:emapb_1h_cs", "emapbv3_4h": "dash:emapbv3_4h", "t55": "dash:t55",
           "n5m": "dash:n5m", "s04": "book:S04", "s261123_1_bnf": "dash:s261123_1_bnf", "og01": "dash:og01"}   # 2026-11-24: every Kairos rule has a Forward Test row
SIDES = {"s02": ("long", "short"), "s07": ("long", "short"), "ras": ("long",), "emapb_cs": ("short",), "emapb_1h_cs": ("short",),
         "emapbv3_4h": ("long", "short"), "t55": ("long",), "lab_x191e": ("short",), "lab_x10": ("long",), "lab_qph": ("long",), "s04": ("long", "short"), "og01": ("long", "short")}
TIER = {}   # 23 Nov: n5m Qualified after its survivor-free full gauntlet (FINDINGS_n5m_pit_gauntlet.md); was {"n5m": "Shortlist"}                                      # base-book rules that are Shortlist (others in the base book are Qualified)            # sides each rule trades (its own rules)
LABEL = {"s02": "Momentum Expansion 4H", "s07": "Donchian 20 Breakout 1D", "ras": "ReinforcedAverage 4H (longs)",
         "emapb_cs": "EMA Pullback Calm Shorts 4H", "emapb_1h_cs": "EMA Pullback Calm Shorts 1H", "emapbv3_4h": "EMA Pullback v3 4H",
         "t55": "Trend 55 (metals, longs)", "s04": "Trend Resumption After Squeeze 4H", "n5m": "Nifty 500 Momentum 12-1 (monthly basket)",
         "lab_x191e": "X191 Coppock Roll-Over Short 4H (alt coins)", "lab_x192e": "X192 Williams Alligator Daily (ETH, SOL, alts)", "lab_qph": "Crypto 30-Day High + 3 ATR stop (BTC, SOL)",
         "s261123_1_bnf": "BNF 25-Day Average Dip Buy (NSE stocks, daily)",
         "og01": "OG01 Nifty ORB On Negative-GEX Days (hedged synthetic)",
         "emapb": "EMA Pullback v1 4H", "emapb_1h": "EMA Pullback v1 1H", "emapb_15m": "EMA Pullback v1 15M",   # 2026-11-24 (Nikhil: "proper strategy name ... align everywhere")
         "emapbv3_1h": "EMA Pullback v3 1H", "emapbv3_15m": "EMA Pullback v3 15M"}   # 2026-11-24: proper name


def name(rule) -> str:
    """2026-11-24 (Nikhil: "align everywhere"): THE plain strategy name for a rule ID - Kairos Book, AI Desk, Fund Manager, Lab, Ideas."""
    r = str(rule or "")
    return LABEL.get(r) or ((_book_meta().get(r) or {}).get("label") if r.startswith("lab_") else None) or r


def _j(p, d):
    try:
        return json.load(open(p))
    except Exception:
        return d


def _f(x):
    try:
        return float(x)
    except Exception:
        return None


def _pf(xs):
    w = sum(x for x in xs if x > 0); l = -sum(x for x in xs if x < 0)
    return round(w / l, 2) if l > 0 else (None if not xs else 99.0 if w > 0 else None)


def book_start():
    """The day Kairos became a tested-strategies-only book (18 Nov 09:05: the 16 untested books removed). Later additions
    (qualified + shortlisted strategies, 22 Nov) extend the same book, so the record keeps counting from 18 Nov."""
    return "2026-11-18 09:05"


def _tlog(rules):
    out = {r: [] for r in rules}
    try:
        with open(TLOG, newline="", encoding="utf-8") as f:
            for r in csv.DictReader(f):
                if r.get("rule") in out:
                    out[r["rule"]].append(r)
    except Exception:
        pass
    return out


def _money(rows, key="pnl"):
    m = {}
    for r in rows:
        v = _f(r.get(key))
        if v is not None:
            c = r.get("ccy") or "₹"; m[c] = round(m.get(c, 0.0) + v, 2)
    return m


def _pending(rule):
    """Signals waiting for the next session's open (Trend 55 records them before the trade exists in the trade log)."""
    if rule != "t55":
        return []
    st = _j(os.path.join(DS, "trend55", "state.json"), {})
    return [f"{t.get('mkt')} long - signal {t.get('signal_day')}, enters at the next session's open"
            for t in st.get("trades") or [] if t.get("status") == "pending"]


def _book_meta():
    """tier / label / Lab sids per rule: books.json add entries (lab_* from app/labrules.py) + the base book (Qualified)."""
    bk = (_j(BOOKS, {}) or {}).get("add") or {}
    lr = _j(os.path.join(DS, "labrules", "state.json"), {}).get("eligible") or []
    meta = {e["rule"]: {"tier": e.get("tier"), "label": e.get("name"), "sids": {k: v.get("sid") for k, v in (e.get("markets") or {}).items()}} for e in lr}
    for r, x in bk.items():
        meta.setdefault(r, {}).setdefault("tier", x.get("tier"))
    return meta


def build(D: dict, W: dict) -> dict:
    start = book_start()
    META = _book_meta()
    desks = D.get("desks") or []
    rules = sorted({r for d in desks for r in (d.get("rules") or [])})
    desk_of = {r: d.get("desk") for d in desks for r in (d.get("rules") or [])}
    empty = [d.get("desk") for d in desks if not d.get("rules")]
    closed = D.get("closed") or []; opn = D.get("open") or []
    a_cl = [c for c in closed if c.get("rule") in rules and str(c.get("closed") or "") >= start]
    legacy = [c for c in closed if c not in a_cl]
    a_op = [o for o in opn if o.get("rule") in rules]
    dec = [x for x in (D.get("decisions") or []) if x.get("rule") in rules and str(x.get("t") or "") >= start]
    TL = _tlog(rules)
    W_by = {w.get("rule"): w for w in (W.get("rows") or [])}
    S = {r["sid"]: r for r in (_j(os.path.join(LAB, "summary.json"), {}).get("table") or [])}
    FT = _j(os.path.join(LAB, "forward_trades.json"), {})
    lab_open = {}
    for v in FT.values():
        if v.get("status") == "open":
            lab_open[v.get("sid")] = lab_open.get(v.get("sid"), 0) + 1

    book = []
    for r in rules:
        rows = [x for x in TL.get(r, []) if str(x.get("opened_ist") or "") >= start]
        cl = [x for x in rows if x.get("status") == "closed"]
        took = [x for x in dec if x.get("rule") == r and x.get("verdict") == "TAKE"]
        skip = [x for x in dec if x.get("rule") == r and x.get("verdict") == "SKIP"]
        ag = [c for c in a_cl if c.get("rule") == r]
        w = W_by.get(r) or {}
        g = w.get("gate_now") or {}
        mt = META.get(r) or {}
        sid = LAB_SID.get(r)
        if sid is None and mt.get("sids"):                       # a lab_ rule: its Lab rows, one per market - sum them
            rows_ = [S.get(x) for x in mt["sids"].values() if S.get(x)]
            ls = {"status": "Forward", "metrics": {"n": sum(((x.get("metrics") or {}).get("n") or 0) for x in rows_), "pf": None},
                  "data_last": min((x.get("data_last") for x in rows_ if x.get("data_last")), default=None)}
            lab_open[f"lab:{r}"] = sum(lab_open.get(x, 0) for x in mt["sids"].values()); sid = f"lab:{r}"
        else:
            ls = S.get(sid) or {}
        m = ls.get("metrics") or {}
        stale = sum(1 for x in skip if any((not c.get("ok")) and c.get("name") == "Fresh signal" for c in (x.get("checks") or [])))
        book.append({
            "rule": r, "label": LABEL.get(r) or mt.get("label") or (w.get("label") or r), "desk": desk_of.get(r), "fires": w.get("fires"),
            "tier": mt.get("tier") or TIER.get(r) or "Qualified", "markets": sorted((mt.get("sids") or {}).keys()) or None,
            "signals": len(rows), "live_open": sum(1 for x in rows if x.get("status") != "closed"), "live_closed": len(cl),
            "live_net": _money(cl), "live_pf": _pf([_f(x.get("pnl")) for x in cl if _f(x.get("pnl")) is not None]),
            "last_signal": max((str(x.get("opened_ist") or "") for x in TL.get(r, [])), default="") or None,
            "taken": len(took), "skipped": len(skip), "skipped_late": stale,
            "last_skip": (skip[0].get("reason") if skip else None),
            "pending": _pending(r),
            "agent_closed": len(ag), "agent_net": _money(ag), "learning": f"{len(ag)}/30",
            "sides": list(SIDES.get(r, ("long", "short"))),
            "long_ok": not g.get("long"), "short_ok": not g.get("short"),
            "long_why": "; ".join(g.get("long") or []), "short_why": "; ".join(g.get("short") or []),
            "lab": {"sid": sid, "status": ls.get("status"), "n": m.get("n"), "pf": m.get("pf"), "open": lab_open.get(sid, 0),
                    "data_last": ls.get("data_last")} if sid else None})

    reasons = {}
    for b in book:
        g = (W_by.get(b["rule"]) or {}).get("gate_now") or {}
        for side in b["sides"]:
            for why in g.get(side) or []:
                reasons.setdefault(why, []).append(f"{b['rule']} {side}s")
    reasons = [{"why": k, "blocks": v} for k, v in sorted(reasons.items(), key=lambda kv: -len(kv[1]))]

    last_trade = max((str(c.get("taken_at") or c.get("closed") or "") for c in a_cl + a_op), default="") or None
    last_sig = max((b["last_signal"] or "" for b in book), default="") or None
    nets = [_f(c.get("pnl")) for c in a_cl if _f(c.get("pnl")) is not None]
    risk = D.get("risk") or {}
    strip = {"start": start, "rules": len(rules), "agent_trades": len(a_cl) + len(a_op), "closed": len(a_cl), "open": len(a_op),
             "net": _money(a_cl), "pf": _pf(nets), "risk_used": risk.get("used"), "risk_cap": risk.get("cap"),
             "last_trade": last_trade, "last_signal": last_sig, "signals": sum(b["signals"] for b in book),
             "taken": sum(b["taken"] for b in book), "skipped": sum(b["skipped"] for b in book),
             "skipped_late": sum(b["skipped_late"] for b in book)}
    leg = {"n": len(legacy), "net": _money(legacy), "rules": sorted({c.get("rule") for c in legacy if c.get("rule")}),
           "wins": sum(1 for c in legacy if (_f(c.get("pnl")) or 0) > 0)}
    status = []
    for d in desks:
        if d.get("rules"):
            status.append({"desk": d.get("desk"), "status": d.get("status"), "why": d.get("why"), "rules": d.get("rules")})
    return {"at": D.get("at"), "now": D.get("now_ist"), "strip": strip, "book": book, "reasons": reasons, "legacy": leg,
            "desks": status, "empty_desks": empty, "open": a_op, "flags": D.get("flags"), "markets": D.get("markets"),
            "decisions": [{"t": x.get("t"), "verdict": x.get("verdict"), "rule": x.get("rule"), "market": x.get("market"),
                           "side": x.get("side"), "reason": x.get("reason")} for x in dec[:12]],
            "brief": D.get("brief"), "version": D.get("version")}
