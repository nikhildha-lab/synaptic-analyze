"""Kairos Lab - evidence view (2026-11-22, Nikhil: "build Kairos Lab - Deep UI Audit & Design Options", option A + D + C + F).

Read-only. Turns Kairos Lab's summary (data_store/livedesk/fwdlab/summary.json, written by app/fwdlab.py) into what the new
screen needs: strategies with 10+ forward trades grouped into tiers, capped profit factors, today's regime result,
progress against the Lab's own graduation rule, and counts for everything else. detail(sid) adds the full trade list,
an equity line (in R when every trade has one, else in the strategy's own unit) and results by regime.
Lab rules (fwdlab.lifecycle): Graduate = 30+ trades, PF >= 1.2, both halves PF > 1, In Line with the Backtest (24 Nov). Retired = 30+ trades PF < 0.8 or 60+ PF < 1.0."""
from __future__ import annotations

import csv
import json
import os
import time

APP = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(os.path.dirname(APP), "data_store", "livedesk", "fwdlab")
_C = globals().get("_C") or {"mt": None, "v": None}
LIVE = ("Forward", "Watch", "Graduate")
CRYPTO = {"BTC", "ETH", "SOL", "BNB", "XRP", "ADA", "AVAX", "DOGE", "LINK", "LTC", "DOT", "UNI", "ZEC", "DASH", "SUI", "HYPE", "BCH",
          "TRX", "XMR", "XLM", "NEAR", "TON", "AAVE", "ENA", "TAO", "CC", "GRAM", "PAXG", "ATOM", "APT", "ARB", "OP", "FIL", "ETC"}


def _j(p, d):
    try:
        return json.load(open(p, encoding="utf-8"))
    except Exception:
        return d


def _key(m: str) -> str:
    m = str(m or "").upper()
    for p in ("PERP_", "US_", "ETF_", "SPRD_"):
        if m.startswith(p):
            m = m[len(p):]
    m = m.split("_")[0]
    return m[:-4] if m.endswith("USDT") and len(m) > 4 else m


def group_of(markets) -> str:
    gs = set()
    for m in markets or []:
        k = _key(m)
        if k in CRYPTO or "USDT" in str(m).upper():
            gs.add("Crypto")
        elif k in ("NIFTY", "BANKNIFTY", "FINNIFTY") or str(m).upper().startswith("NSE") or k.endswith(".NS"):
            gs.add("India")
        elif k in ("GOLD", "SILVER", "XAU", "XAG", "GC", "SI", "COPPER", "HG", "MGC"):
            gs.add("Metals")
        elif k in ("CRUDE", "NATGAS", "CL", "NG", "WTI"):
            gs.add("Energy")
        elif k in ("ES", "NQ", "SPX", "NDX", "DJI", "RUT", "SPY", "QQQ", "MES", "MNQ") or str(m).upper().startswith(("US_", "ETF_")):
            gs.add("US")
        else:
            gs.add("Other")
    gs.discard("Other") if len(gs) > 1 else None
    return gs.pop() if len(gs) == 1 else ("Mixed" if gs else "Other")


def regime_key(markets) -> str | None:
    for m in markets or []:
        k = _key(m)
        if k in ("BTC", "ETH", "SOL", "NIFTY", "BANKNIFTY", "ES", "NQ", "GOLD", "SILVER", "CRUDE"):
            return k
        if k in ("XAU", "GC", "MGC", "PAXG"): return "GOLD"
        if k in ("XAG", "SI"): return "SILVER"
        if k in ("CL", "WTI"): return "CRUDE"
        if k in ("SPX", "SPY", "MES"): return "ES"
        if k in ("NDX", "QQQ", "MNQ"): return "NQ"
        if k in CRYPTO or "USDT" in str(m).upper(): return "BTC"
    return None


def _pf(v):
    if v is None:
        return None, False
    return (None, True) if v >= 99 else (round(min(v, 10.0), 2), False)


def tier(status, n, pf):
    """2026-11-24 (Nikhil: "define who is graduated, earning trust, fading"). Forward Test tiers, for setups with 10+ forward trades:
    Graduated     passed every check: 30+ trades, PF 1.2+, both halves PF > 1, In Line with a Passed / Watch backtest -> Kairos Book
    Earning Trust PF 1.2+ but not every check yet (usually fewer than 30 trades)
    Flat          PF 1.0 - 1.2: not proven either way
    Fading        PF below 1.0 (retires at 30+ trades with PF < 0.8, or 60+ trades with PF < 1.0)
    Fewer than 10 trades = Starting; 0 = No Trades Yet."""
    if status == "Graduate":
        return "Graduated"
    if pf is None:
        return "Earning Trust"
    return "Earning Trust" if pf >= 1.2 else "Flat" if pf >= 1.0 else "Fading"


def _progress(m, status, sid=None):
    n, pf = m.get("n", 0), m.get("pf") or 0
    if status == "Graduate":
        return "graduated"
    need = []
    if n < 30: need.append(f"{30 - n} more trade" + ("" if 30 - n == 1 else "s"))
    if pf < 1.2: need.append("PF to 1.2")
    if (m.get("pf_h1") or 0) <= 1 or (m.get("pf_h2") or 0) <= 1: need.append("both halves above 1")
    b = _bt(sid) if sid else None                  # 2026-11-24 (Nikhil): graduation also needs "In Line" with the Backtest
    if not b or b.get("pf") is None:
        need.append("a Backtest result")
    elif b.get("result") != "Passed":
        return f"cannot graduate: Backtest badge is {b.get('result')} (needs Passed)"
    elif pf < max(1.0, 0.7 * b["pf"]):
        need.append(f"PF to {max(1.0, 0.7 * b['pf']):.2f} (In Line with Backtest PF {b['pf']:.2f})")
    if n >= 30 and pf < 0.8 or n >= 60 and pf < 1.0:
        return "meets the retire rule"
    return "to graduate: " + ", ".join(need) if need else "graduates at the next Lab run"


def _bt(sid):
    try:
        import importlib, sys
        fp = sys.modules.get("fwdpause") or importlib.import_module("fwdpause")   # never "from app import" per row: a failed import costs ~1 s on the Mac
        if _C.get("fp_mt") != os.path.getmtime(fp.__file__) or not hasattr(fp, "backtest_stats"):
            importlib.reload(fp); _C["fp_mt"] = os.path.getmtime(fp.__file__)
        return fp.backtest_stats(sid)
    except Exception:
        return None


def _passed(sid):
    b = _bt(sid)                                   # strategy badge Passed AND (if one market) that market Passed - same as fwdpause.forward_ok
    import sys
    fp = sys.modules.get("fwdpause")
    if fp and hasattr(fp, "forward_ok"):
        return fp.forward_ok(sid)                  # Passed strategy on a Passed market, or a near miss (24 Nov)
    return bool(b and b.get("idea_result") == "Passed" and b.get("result") == "Passed")


def _ap(sid):
    import sys
    fp = sys.modules.get("fwdpause")
    try:
        return fp.approved(sid) if fp and hasattr(fp, "approved") else None
    except Exception:
        return None


def _nm(sid):
    import sys
    fp = sys.modules.get("fwdpause")
    try:
        return bool(fp and hasattr(fp, "near_miss") and fp.near_miss(sid))
    except Exception:
        return False


def _passed_total():
    try:
        import sys
        fp = sys.modules.get("fwdpause")
        return sum(1 for v in ((fp._load() or {}).get("S") or {}).values() if v.get("status") == "Passed") if fp else None
    except Exception:
        return None


def _sc_mt():
    try:
        import sys
        fp = sys.modules.get("fwdpause")
        mb = fp._mb() if fp else None
        return os.path.getmtime(os.path.join(mb, "experiments", "market_scorecard", "scorecard.json")) if mb else None
    except Exception:
        return None


def _row(x, now):
    m = x.get("metrics") or {}
    pf, nl = _pf(m.get("pf")); l20, nl20 = _pf(m.get("pf_last20"))
    rk = regime_key(x.get("markets")); nowr = now.get(rk) if rk else None
    br = x.get("by_regime") or {}
    rn = br.get(nowr) if nowr else None
    regs = {k: {"n": v.get("n"), "pf": _pf(v.get("pf"))[0], "no_losses": _pf(v.get("pf"))[1], "win": v.get("win")}
            for k, v in br.items() if (v.get("n") or 0) >= 3}
    return {"sid": x["sid"], "src": x.get("src"), "name": x.get("name") or x["sid"], "status": x.get("status"),
            "tier": tier(x.get("status"), m.get("n", 0), pf if not nl else 10), "group": group_of(x.get("markets")),
            "markets": (x.get("markets") or [])[:12], "n_markets": len(x.get("markets") or []),
            "n": m.get("n", 0), "win": m.get("win"), "pf": pf, "no_losses": nl, "l20": l20, "l20_no_losses": nl20,
            "pf_h1": _pf(m.get("pf_h1"))[0], "pf_h2": _pf(m.get("pf_h2"))[0], "net": m.get("net"), "max_dd": m.get("max_dd"),
            "unit": x.get("unit"), "open": x.get("open", 0), "regime_key": rk, "regime_now": nowr,
            "now_n": (rn or {}).get("n", 0), "now_pf": _pf((rn or {}).get("pf"))[0] if rn else None,
            "by_regime": regs, "progress": _progress(m, x.get("status"), x["sid"]), "post_mortem": x.get("post_mortem"),
            "backtest": x.get("backtest"), "backtest_why": x.get("backtest_why"),
            "kairos": (x.get("kairos") or {}).get("tier"),
            "bt": _bt(x["sid"]), "near_miss": _nm(x["sid"]), "approved": _ap(x["sid"])}   # 2026-11-24: the Backtest numbers for the same idea / market, shown beside the forward ones   # 2026-11-24: in the Kairos Book (Qualified / Shortlist) - a tag, not a section


def _winners(T):
    """2026-11-22: every backtest winner must be forward-tested - app/winnercheck.py."""
    try:
        import importlib, winnercheck
        mt = os.path.getmtime(winnercheck.__file__)
        if _C.get("wc_mt") != mt:                  # reload when the checker file changes (the server runs for days)
            importlib.reload(winnercheck); _C["wc_mt"] = mt
        return winnercheck.check(T)
    except Exception as e:
        return {"ok": False, "error": f"{type(e).__name__}: {e}"[:200]}


def _kairos(T, now):
    """2026-11-24 (Nikhil: "whatever is in Kairos should be shown in Forward Test also"): one line per Kairos Book rule,
    its Lab rows summed (fwdlab marks them with "kairos"). Shown at the top of the Evidence Ladder whatever the trade count."""
    by = {}
    for x in T:
        k = x.get("kairos")
        if k:
            by.setdefault(k["rule"], {"k": k, "xs": []})["xs"].append(x)
    out = []
    for rule, g in by.items():
        xs = g["xs"]; k = g["k"]
        n = sum((x.get("metrics") or {}).get("n", 0) for x in xs)
        one = xs[0] if len(xs) == 1 else None
        m = (one.get("metrics") or {}) if one else {}
        pf, nl = _pf(m.get("pf")) if one else (None, False)
        mk = sorted({str(z) for x in xs for z in (x.get("markets") or [])})
        out.append({"rule": rule, "label": k.get("label") or rule, "tier": k.get("tier"), "sid": xs[0]["sid"], "n_rows": len(xs),
                    "n": n, "open": sum(x.get("open", 0) or 0 for x in xs), "pf": pf if n >= 1 else None, "no_losses": nl,
                    "group": group_of(mk) if mk else "", "markets": mk[:6], "n_markets": len(mk),
                    "status": "Graduate" if any(x.get("status") == "Graduate" for x in xs) else (one or xs[0]).get("status"),
                    "progress": "no trades yet - waiting for a signal" if n == 0 else (_progress(m, one.get("status")) if one else f"{n} trades across {len(xs)} markets")})
    out.sort(key=lambda r: (r["tier"] != "Qualified", -r["n"], r["label"]))
    return out


def _slim(r):
    return {k: r.get(k) for k in ("sid", "name", "market", "side", "entry_time", "exit_time", "ret", "src", "ccy")}


def build():
    p = os.path.join(OUT, "summary.json")
    mt = os.path.getmtime(p) if os.path.exists(p) else None
    mt = (mt, os.path.getmtime(__file__), _sc_mt())       # 2026-11-24: a code change or a new Backtest result also rebuilds
    if _C["v"] is not None and _C["mt"] == mt:
        return _C["v"]
    s = _j(p, {})
    T = s.get("table") or []
    now = s.get("regime_now") or {}
    live = [x for x in T if x.get("status") in LIVE]
    # 2026-11-24 (Nikhil: "if backtest didn't have pass badge then keep them in backtesting for watch.. don't move it in forward test"):
    # the Forward Test page shows only setups whose Backtest badge is PASSED; Watch setups keep paper-trading, shown on the Backtest page
    n_all = len(live)
    live = [x for x in live if _passed(x["sid"])]
    keep = {x["sid"] for x in live}
    nb = lambda a, b: sum(1 for x in live if a <= (x.get("metrics") or {}).get("n", 0) <= b)
    rows = [_row(x, now) for x in live if (x.get("metrics") or {}).get("n", 0) >= 10]
    rows.sort(key=lambda r: (-(r["pf"] if r["pf"] is not None else 10) * min(1.5, (r["n"] / 30) ** 0.5)))
    cnt = s.get("counts") or {}
    v = {"ok": True, "at": s.get("at"), "lab_start": s.get("lab_start"), "regime_now": now, "rows": rows,
         "counts": {"running": len(live), "zero": nb(0, 0), "starting": nb(1, 9), "evidence": len(rows),
                    "graduate": sum(1 for x in live if x.get("status") == "Graduate"), "watch": sum(1 for x in live if x.get("status") == "Watch"),
                    "retired": cnt.get("Retired", 0), "failed": cnt.get("Failed Backtest", 0),
                    "paused": sum(1 for x in T if x.get("status") == "Paused"), "strategies": cnt.get("strategies", len(T)),
                    "in_backtest": n_all - len(live),
                    "strategies_fwd": len({(_bt(x["sid"]) or {}).get("key") for x in live} - {None}),
                    "strategies_nm": len({(_bt(x["sid"]) or {}).get("key") for x in live if _nm(x["sid"]) and (_bt(x["sid"]) or {}).get("idea_result") != "Passed"} - {None}),
                    "setups_nm": sum(1 for x in live if _nm(x["sid"])),
                    "strategies_ap": len({(_bt(x["sid"]) or {}).get("key") for x in live if _ap(x["sid"])} - {None}),
                    "passed_total": _passed_total(),
                    "trades_closed": sum((x.get("metrics") or {}).get("n", 0) or 0 for x in live),
                    "trades_open": sum(x.get("open", 0) or 0 for x in live)},
         "tiers": {t: sum(1 for r in rows if r["tier"] == t) for t in ("Graduated", "Earning Trust", "Flat", "Fading")},
         "winners": _winners(T),
         # 2026-11-24 (Nikhil: "remove Classic View from everywhere, get the data in the latest views"): what only the old screen showed
         "starting": [dict(_row(x, now), tier="Starting") for x in live if 1 <= (x.get("metrics") or {}).get("n", 0) <= 9],
         "zero": [{"sid": x["sid"], "name": x.get("name") or x["sid"], "group": group_of(x.get("markets")), "kairos": (x.get("kairos") or {}).get("tier"), "near_miss": _nm(x["sid"]), "approved": _ap(x["sid"])} for x in sorted(live, key=lambda x: not x.get("kairos")) if not (x.get("metrics") or {}).get("n", 0)],
         "open_trades": [_slim(r) for r in (s.get("open") or []) if r.get("sid") in keep][::-1][:200],
         "closed_trades": [_slim(r) for r in (s.get("closed") or []) if r.get("sid") in keep][::-1][:200],
         "busy": s.get("busy"), "rules": "Forward Test holds only strategies with the Backtest badge PASSED (Watch ones paper-trade on the Backtest page). Graduate (ready for the Kairos Book) = 30+ trades, PF >= 1.2, both halves PF > 1 and In Line with the Backtest (forward PF >= 70% of Backtest PF). Retire = 30+ trades PF < 0.8, or 60+ PF < 1.0."}
    # 24 Nov: approved strategies whose live paper rule has not traded yet do not have a Lab row - list them under No Trades Yet
    try:
        import sys
        fp = sys.modules.get("fwdpause")
        have = {x["sid"] for x in T}
        for key, why in (getattr(fp, "APPROVED", {}) or {}).items():
            rid = key[5:] if key.startswith("rule:") else key.lower()
            sid = "dash:" + rid
            if sid not in have:
                lab = ((fp._load() or {}).get("S", {}).get(key) or {}).get("label") or rid
                v["zero"].insert(0, {"sid": sid, "name": lab + " (live paper rule - no trade yet)", "group": "Crypto + Gold" if "emapb" in rid else "", "kairos": None, "near_miss": False, "approved": why})
                v["counts"]["zero"] += 1; v["counts"]["running"] += 1
                v["counts"]["strategies_ap"] = v["counts"].get("strategies_ap", 0) + 1
                v["counts"]["strategies_fwd"] = v["counts"].get("strategies_fwd", 0) + 1
    except Exception:
        pass
    _C["v"], _C["mt"] = v, mt
    return v


def _trades(row_sid, row_unit):
    """Every closed forward trade of one strategy, oldest first: (exit_time, market, side, value, r)."""
    out = []
    if row_sid.startswith("dash:"):
        rid = row_sid[5:].split(" (")[0]
        try:
            import fwdlab as L
            tlog = L.TLOG
        except Exception:
            tlog = None
        if tlog and os.path.exists(tlog):
            for r in csv.DictReader(open(tlog, newline="", encoding="utf-8")):
                if r.get("rule") != rid or r.get("status") != "closed":
                    continue
                if row_unit and r.get("ccy") and row_unit in ("₹", "$") and r.get("ccy") != row_unit:
                    continue
                try:
                    val = float(r["pnl"]) if r.get("pnl") not in (None, "") else None
                except Exception:
                    val = None
                try:
                    rr = float(r["r"]) if r.get("r") not in (None, "") else None
                except Exception:
                    rr = None
                out.append({"t": r.get("closed_ist") or "", "entry": r.get("opened_ist") or "", "market": r.get("key") or r.get("market"),
                            "side": r.get("side"), "v": val, "r": rr})
    else:
        store = _j(os.path.join(OUT, "forward_trades.json"), {})
        for k, r in store.items():
            if r.get("sid") != row_sid or r.get("status") != "closed":
                continue
            out.append({"t": r.get("exit_time") or "", "entry": r.get("entry_time") or "", "market": r.get("market"), "side": r.get("side"),
                        "v": r.get("ret"), "r": r.get("r") if isinstance(r.get("r"), (int, float)) else None})
    out = [x for x in out if x["v"] is not None]
    out.sort(key=lambda x: str(x["t"]))
    return out


def detail(sid: str) -> dict:
    v = build()
    row = next((r for r in v["rows"] if r["sid"] == sid), None)
    if row is None:
        s = _j(os.path.join(OUT, "summary.json"), {})
        x = next((x for x in (s.get("table") or []) if x.get("sid") == sid), None)
        if x is None:
            return {"ok": False, "error": "unknown strategy"}
        row = _row(x, s.get("regime_now") or {})
    tr = _trades(row["sid"], row.get("unit"))
    use_r = bool(tr) and all(t["r"] is not None for t in tr)
    eq, acc = [], 0.0
    for t in tr:
        acc += t["r"] if use_r else t["v"]
        eq.append(round(acc, 4))
    return {"ok": True, "row": row, "unit": "R" if use_r else (row.get("unit") or ""), "equity": eq,
            "trades": [{**t, "v": round(t["v"], 4)} for t in tr[-25:]][::-1], "n_trades": len(tr),
            "note": "Equity in R (multiples of risk)" if use_r else f"Equity in {row.get('unit') or 'the strategy unit'} - R is not recorded for these trades"}


def api(sym: str = "", name: str = "") -> dict:
    if sym == "detail" and name:
        return detail(name)
    if sym == "topup":                             # 2026-11-22: daily stock data top-up (app/stocktopup.py); name="run" = start now
        import importlib, stocktopup
        if _C.get("st_mt") != os.path.getmtime(stocktopup.__file__):
            importlib.reload(stocktopup); _C["st_mt"] = os.path.getmtime(stocktopup.__file__)
        r = stocktopup.start(force=True) if name == "run" else stocktopup.start(force=True, part=name[4:]) if name.startswith("run_") else stocktopup.stop() if name == "stop" else None
        return {"ok": True, "start": r, **stocktopup.status()}
    if sym == "yfetch":                            # 2026-11-22: research data - Yahoo daily history saved for MASTER_BACKTESTER (name = symbols, comma separated)
        import updater as U
        out = {}
        d0 = os.path.join(os.environ.get("MASTER_BACKTESTER") or os.path.expanduser("~/Documents/MASTER_BACKTESTER"), "data", "external", "yahoo_daily")
        os.makedirs(d0, exist_ok=True)
        for s_ in [x.strip() for x in (name or "").split(",") if x.strip()][:10]:
            try:
                df, tz = U.yahoo_chart(s_, "1d", "10y")
                f = os.path.join(d0, s_.replace("^", "").replace("=", "_") + ".csv")
                df.to_csv(f, index=False)
                out[s_] = {"rows": len(df), "first": str(df.ts.iloc[0])[:10], "last": str(df.ts.iloc[-1])[:10], "file": f}
            except Exception as e:
                out[s_] = {"err": f"{type(e).__name__}: {e}"[:160]}
        return {"ok": True, "fetched": out}
    if sym == "labrules":                          # 2026-11-22: every Qualified / Shortlisted strategy to Kairos (app/labrules.py)
        import importlib, labrules
        if _C.get("lr_mt") != os.path.getmtime(labrules.__file__):
            importlib.reload(labrules); _C["lr_mt"] = os.path.getmtime(labrules.__file__)
        if name == "selftest":
            return {"ok": True, "selftest": labrules.selftest()}
        if name == "preview":
            return {"ok": True, "preview": labrules.preview()}
        if name == "run":
            labrules.S["elig_t"] = 0.0; labrules.tick(force=True)
        return {"ok": True, "busy": labrules.S.get("busy"), **labrules.status(), "n_trades": len(labrules.trades())}
    if sym == "unify":                             # 2026-11-22: one shared engine (app/engine_unify.py); name verify / verify_migrate / migrate
        import importlib, engine_unify
        if _C.get("eu_mt") != os.path.getmtime(engine_unify.__file__):
            importlib.reload(engine_unify); _C["eu_mt"] = os.path.getmtime(engine_unify.__file__)
        r = engine_unify.start(name) if name in ("verify", "verify_migrate") else engine_unify.migrate(verbose=False) if name == "migrate" else None
        st = engine_unify.status()
        R = engine_unify._report()
        import collections
        return {"ok": True, "start": r if name != "migrate" else {"switched": len(r[0]), "kept": len(r[1])},
                "running": bool(engine_unify._T.get("thread") and engine_unify._T["thread"].is_alive()),
                "states": dict(collections.Counter(x.get("state") for x in R.get("batches", {}).values())),
                "copies_left": len(st["copies_left"]), "different": st["different"][:5], "thread_err": R.get("thread_err")}
    if sym == "fds":                               # 2026-11-29: open-file check ("Too many open files" on 27-28 Nov hung the app); read only
        import subprocess, collections, resource
        pid = os.getpid()
        try:
            out = subprocess.run(["lsof", "-n", "-P", "-p", str(pid)], capture_output=True, text=True, timeout=20).stdout.splitlines()[1:]
        except Exception as e:
            return {"ok": False, "error": str(e)[:160]}
        kinds, names = collections.Counter(), collections.Counter()
        for ln in out:
            f = ln.split(None, 8)
            if len(f) < 9 or not f[3][:1].isdigit():
                continue                                # cwd / txt / mem lines are not file descriptors
            kinds[f[4]] += 1
            nm = f[8]
            if f[4] in ("REG", "DIR"):
                nm = "/".join(nm.split("/")[-3:])
            elif f[4] in ("IPv4", "IPv6"):
                nm = nm.split("->")[-1].split(" ")[0] if "->" in nm else nm
            names[(f[4], nm)] += 1
        soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
        return {"ok": True, "pid": pid, "open": sum(kinds.values()), "limit": soft, "kinds": dict(kinds),
                "top": [[k, n, c] for (k, n), c in names.most_common(40)]}
    if sym == "audit":                             # 2026-11-22: strategy leak audit (app/leakaudit.py); name="run" = run it now
        import importlib, leakaudit
        if _C.get("la_mt") != os.path.getmtime(leakaudit.__file__):
            importlib.reload(leakaudit); _C["la_mt"] = os.path.getmtime(leakaudit.__file__)
        if name == "run":
            leakaudit.run()
        return leakaudit.latest()
    return build()
