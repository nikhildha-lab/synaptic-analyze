"""KAIROS OPEN BOOK - Qualified and Shortlisted strategies whose Forward Test has GRADUATED are paper-traded by Kairos.
24 Nov 2026 (Nikhil: "when forward test clears the criteria then it moves to Kairos Book") - strict funnel; this replaces the
22 Nov rule that sent every Qualified / Shortlisted strategy straight to Kairos.

ONE CODE: no strategy is rewritten. Each strategy runs from its own tested research batch (its specs file + the shared engine
MASTER_BACKTESTER/engine/rb.py) - exactly what the backtest and Kairos Lab run - on live Binance / Yahoo bars.

What goes in (re-checked every hour, written to books.json "add" as lab_<id>, tier Qualified or Shortlist):
  - the strategy is a running winner (app/winnercheck.py) whose Strategy Library status is Qualified / Confirmed (tier Qualified)
    or Shortlist (tier Shortlist);
  - MARKET BY MARKET: the market passed the strategy's own full gauntlet in its backtest (n >= 30, both 70/30 halves > 1, 3x costs,
    best 3 out, 2/3 of years, half of quarters, beats 95 % of random entries, neighbours > 1 - the researchers' judge.py rule), or,
    for a Qualified strategy, it was one of the coins of its out-of-sample confirmation with its own PF > 1 on 10+ trades;
  - Kairos can trade the market: crypto perps (Crypto desk) or gold / silver / crude / copper / natgas (Metals desk).
  Strategies on US indices / ETFs, India baskets (BOOK_*), spreads or batch-built bars stay in Kairos Lab (no Kairos desk for them).

Timing (why this file exists instead of reading Kairos Lab's record): the Lab only sees a trade after its ENTRY bar has closed
(the engine needs that bar), i.e. 4 hours (4H) or a day (1D) after the real entry - far too late for Kairos (it takes signals up to
90 min old). Here the bars include the bar that is forming now, so a trade appears at its real entry (the bar's open) within
minutes of the signal close. A trade that would exit on the forming bar is kept OPEN until that bar has closed (no exit is final
before its bar closes). Paper only - nothing is sent to any broker.
"""
from __future__ import annotations

import glob
import json
import os
import re
import sys
import threading
import time
import urllib.request
from datetime import datetime, timedelta, timezone

import pandas as pd

APP = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(APP)
OUT = os.path.join(ROOT, "data_store", "livedesk", "labrules")
BOOKS = os.path.join(ROOT, "data_store", "livedesk", "aidesk", "books.json")
LIB = os.path.join(ROOT, "data_store", "strategy_library", "library.json")
IST = timezone(timedelta(hours=5, minutes=30))
GO_LIVE = "2026-11-22 17:40"                         # IST - trades entered before this are history, not paper trades
NOTIONAL = 500.0                                     # 100 USDT at 5x, the desk standard
EVERY, ELIG_EVERY = 300, 3600
METALS = {"US_GOLD_COMEX": "GOLD", "US_SILVER": "SILVER", "US_CRUDE_WTI": "CRUDE", "US_COPPER": "COPPER", "US_NATGAS": "NATGAS"}
FADE_WORDS = ("fade", "revers", "bounce", "mean", "flush", "trap")
S: dict = globals().get("S") or {"t": 0.0, "busy": False, "err": None, "elig_t": 0.0}


def _j(p, d):
    try:
        return json.load(open(p))
    except Exception:
        return d


def _w(p, obj):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    tmp = p + ".tmp"
    json.dump(obj, open(tmp, "w"), indent=1, default=str)
    os.replace(tmp, p)


def _now():
    return datetime.now(IST)


def _L():
    import importlib
    import fwdlab
    return sys.modules.get("fwdlab") or importlib.import_module("fwdlab")


# ---------------------------------------------------------------- markets Kairos can trade
def kairos_market(m):
    """Lab market name -> (key, group, desk, source, tf) or None."""
    m = str(m)
    x = re.match(r"^([A-Z0-9]+)USDT_(\d+[mhd])$", m)
    if x:
        return x.group(1), "crypto", "Crypto", "binance", x.group(2)
    if m.endswith("_1d") and m[:-3] in METALS:
        return METALS[m[:-3]], "metals", "Metals", "yahoo", "1d"
    return None


# ---------------------------------------------------------------- eligibility (market by market)
def _judge(m, nb):
    if not m or not m.get("n"):
        return False, "no trades"
    try:
        y = str(m.get("yrs", "0/1")).split("/"); q = str(m.get("qs", "0/1")).split("/")
        chk = dict(n30=m["n"] >= 30, halves=(m.get("tr") or 0) > 1 and (m.get("te") or 0) > 1, x3=(m.get("x3") or 0) > 1,
                   b3=(m.get("b3") or 0) > 1, yrs=int(y[0]) * 3 >= 2 * int(y[1]), qs=int(q[0]) * 2 >= int(q[1]),
                   rnd=(m.get("beats_pct") or 0) >= 95, nb=all((x or 0) > 1 for x in nb))
    except Exception as e:
        return False, f"unreadable ({e})"
    f = [k for k, v in chk.items() if not v]
    return not f, ("passed every check" if not f else "failed: " + ", ".join(f))


def _outs(dirs):
    acc = {}
    for d in dirs:
        for f in glob.glob(os.path.join(_L().MB, d, "out", "*.json")):
            try:
                j = json.load(open(f))
            except Exception:
                continue
            if isinstance(j, dict):
                for k, v in j.items():
                    if isinstance(v, dict) and "range" in v:
                        acc.setdefault(k, v)
    return acc


_CF: dict = {}


def _conf_coin(num, mk):
    """Per-coin result of a strategy's out-of-sample confirmation run (experiments/*/out/C<num>*_trades.csv or CX<num>*_trades.csv):
    (n, PF) of that coin's trades, or None."""
    import numpy as np
    if num not in _CF:
        frames = []
        for f in glob.glob(os.path.join(_L().MB, "experiments", "*", "out", "*_trades.csv")):
            if re.match(rf"^C(X)?{num}(?!\d)", os.path.basename(f)):
                try:
                    frames.append(pd.read_csv(f, usecols=lambda c: c in ("market", "gross", "costpart", "fund")))
                except Exception:
                    pass
        _CF[num] = pd.concat(frames) if frames else None
    d = _CF[num]
    if d is None:
        return None
    coin = re.match(r"^([A-Z0-9]+USDT)", str(mk))
    if not coin:
        return None
    x = d[d.market.astype(str).str.contains(rf"(?:^|_){coin.group(1)}", regex=True)]
    if not len(x):
        return None
    r = (x.gross - x.costpart - (x.fund if "fund" in x else 0)).to_numpy()
    lo = -r[r < 0].sum()
    return len(r), round(float(r[r > 0].sum() / lo), 3) if lo > 0 else 99.0


def _tiers():
    L = _j(LIB, {}).get("strategies") or []
    L = list(L.values()) if isinstance(L, dict) else L
    out = {}
    for s in L:
        st = s.get("status")
        t = "Qualified" if st in ("Qualified", "Confirmed · Needs Live Rule") else "Shortlist" if st == "Shortlist" else None
        if t:
            out[str(s.get("id", "")).replace("sl_", "").upper()] = (t, s.get("name") or s.get("id"))
    return out


def eligible():
    """[{rule, k, tier, name, group, desk, family, markets: {key: {sid, eid, setting, market, why}}}] + skipped list."""
    import importlib
    import winnercheck as W
    importlib.reload(W)
    T = _L()
    S_ = _j(os.path.join(T.OUT, "summary.json"), {}).get("table") or []
    reg = T._registry().get("batches", [])
    R = _outs([b.get("dir", "") for b in reg])
    tiers = _tiers()
    excl = (_j(os.path.join(OUT, "exclude.json"), {}) or {}).get("rules") or {}   # 23 Nov: failed confirmations stay out (Nikhil)
    out, skipped = {}, []
    for w in W.check().get("rows") or []:
        if w.get("state") != "running" or str(w.get("k", "")).startswith("M:"):
            continue
        k = w["k"]
        if k in excl:
            skipped.append({"k": k, "sid": k, "market": "-", "why": "excluded: " + str(excl[k])[:160]}); continue
        tier = (tiers.get(k) or (None,))[0]
        if tier is None:
            v = str(w.get("verdict") or "").upper()
            tier = "Qualified" if ("PASS" in v and "PROVISIONAL" not in v) or "CONFIRMED" in v else "Shortlist"
        num = re.match(r"^X?(\d+)", k)
        cpre = re.compile(rf"^C(X)?{num.group(1)}[A-Z]") if (num and tier == "Qualified") else None
        for r in S_:
            sid = r.get("sid", "")
            own = sid.startswith(k)
            conf = bool(cpre and cpre.match(sid))
            if not (own or conf) or not r.get("main") or r.get("src") != "lab" or r.get("status") in ("Failed Backtest", "Retired"):
                continue
            for mk in r.get("markets") or []:
                km = kairos_market(mk)
                if km is None:
                    skipped.append({"k": k, "sid": sid, "market": mk, "why": "no Kairos desk for this market (stays in Kairos Lab)"}); continue
                eid, st = sid.split("@", 1)
                m = None
                if own:
                    RR = R.get(eid)
                    if RR is None:
                        skipped.append({"k": k, "sid": sid, "market": mk, "why": "backtest numbers not found"}); continue
                    ks = [x for x in RR if x != "range"]
                    m = RR.get(st) or (RR.get(ks[0]) if ks else None)
                    ok, why = _judge(m, [RR[x].get("pf") for x in ks if x != st and isinstance(RR.get(x), dict)])
                else:
                    c = _conf_coin(num.group(1), mk)
                    ok = bool(c and c[0] >= 10 and c[1] > 1)
                    why = f"out-of-sample confirmation coin: PF {c[1]} on {c[0]} trades" if c else "no confirmation trades for this coin"
                if not ok:
                    skipped.append({"k": k, "sid": sid, "market": mk, "why": "backtest on this market " + why}); continue
                key, group, desk, src, tf = km
                rule = f"lab_{k.lower()}" + ("_m" if group == "metals" else "")
                name = (tiers.get(k) or (None, w.get("name")))[1] or w.get("name") or k
                e = out.setdefault(rule, {"rule": rule, "k": k, "tier": tier, "name": name, "group": group, "desk": desk,
                                          "family": "fade" if any(x in str(name).lower() for x in FADE_WORDS) else "trend", "markets": {}})
                if key not in e["markets"]:
                    e["markets"][key] = {"sid": sid, "eid": eid, "setting": st, "market": mk, "src": src, "tf": tf,
                                         "why": why + (f" (PF {m.get('pf')} on {m.get('n')})" if own and m else "")}
    # 22 Nov: strategies added by hand after their own test (data_store/livedesk/labrules/extra.json) - same shape as above
    for e in (_j(os.path.join(OUT, "extra.json"), {}).get("rules") or []):
        out.setdefault(e["rule"], e)
    # 2026-11-24 (Nikhil: "when forward test clears the criteria then it moves to Kairos Book"): STRICT FUNNEL. A market goes to
    # Kairos only when its Forward Test (Kairos Lab) status is Graduate = 30+ trades, PF >= 1.2, both halves > 1, In Line with the
    # Backtest (fwdlab.lifecycle). A market that is not graduated but has an open paper trade stays only until that trade closes by
    # its own exits - Kairos takes no new entries on it ("no_new").
    stat = {r.get("sid"): r for r in S_}
    held = set()
    try:
        import csv
        for r in csv.DictReader(open(os.path.join(ROOT, "data_store", "livedesk", "trade_log.csv"), newline="", encoding="utf-8")):
            if str(r.get("rule") or "").startswith("lab_") and r.get("status") == "open":
                held.add((r["rule"], str(r.get("market") or r.get("key") or "").upper()))
    except Exception:
        pass
    for rule, e in list(out.items()):
        keep, nonew = {}, []
        for key, m in (e.get("markets") or {}).items():
            x = stat.get(m.get("sid")) or {}
            if x.get("status") == "Graduate":
                keep[key] = m; continue
            mt = x.get("metrics") or {}
            skipped.append({"k": e.get("k"), "sid": m.get("sid"), "market": m.get("market", key),
                            "why": f"Forward Test not graduated yet ({mt.get('n', 0)} forward trades, PF {mt.get('pf')}) - needs 30+ trades, "
                                   "PF 1.2+, both halves above 1 and In Line with the Backtest"})
            # 2026-11-24 14:05 (Nikhil: "move them to forward test"): no carve-out any more - a not-graduated market leaves Kairos at
            # once, even with an open trade; that trade keeps running in the Forward Test (Kairos Lab), not in the Kairos Book.
        if keep:
            e["markets"], e["no_new"] = keep, sorted(nonew)
        else:
            out.pop(rule)
    return list(out.values()), skipped


def sync_books(E):
    """books.json: one add entry per lab_ rule (Kairos re-reads it every cycle). Other books are never touched."""
    b = _j(BOOKS, {}) or {}
    add = b.setdefault("add", {}); log = b.setdefault("log", [])
    want = {e["rule"]: e for e in E}
    now = _now().strftime("%Y-%m-%d %H:%M")
    changed = []
    for rule in [r for r in add if r.startswith("lab_") and r not in want]:
        add.pop(rule); changed.append(f"-{rule}")
    for rule, e in want.items():
        mk = sorted(e["markets"])
        old = add.get(rule) or {}
        new = {"desk": e["desk"], "family": e["family"], "group": e["group"], "mode": "futures", "markets": mk, "tier": e["tier"],
               "no_new": e.get("no_new") or [],   # 24 Nov: not graduated - open trades finish, no new entries
               "why": f"{e['tier']} - {e['name']}. Markets that passed their own backtest: " +
                      "; ".join(f"{k}: {v['why']}" for k, v in sorted(e["markets"].items())),
               "live_rule": "app/labrules.py (the strategy's own research batch + shared engine on live bars)",
               "at": old.get("at") or now}
        if {k: old.get(k) for k in ("markets", "tier", "family", "desk", "no_new")} != {k: new[k] for k in ("markets", "tier", "family", "desk", "no_new")}:
            changed.append(f"+{rule}")
        add[rule] = new
    if changed:
        log.append({"at": now, "what": "sync", "rules": changed, "by": "app/labrules.py (Nikhil 24 Nov: strict funnel - Kairos only after Forward Test graduation)"})
        b["policy"] = (b.get("policy") or "").split(" | 22 Nov")[0] + (
            " | 24 Nov 2026 (Nikhil: \"when forward test clears the criteria then it moves to Kairos Book\"): a Qualified or Shortlisted "
            "strategy goes to Backtest and Forward Test; Kairos trades a market only after its Forward Test graduates (30+ trades, PF 1.2+, "
            "both halves above 1, In Line with the Backtest). Not-graduated markets with an open trade keep running until it closes, with no "
            "new entries (no_new). lab_<id> entries kept in sync by app/labrules.py.")
        _w(BOOKS, b)
    return changed


# ---------------------------------------------------------------- live bars incl. the forming bar
def _bars_live(src, key, tf, mk):
    if src == "binance":
        url = f"https://fapi.binance.com/fapi/v1/klines?symbol={key}USDT&interval={tf}&limit=1000"
        with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "KairosLabRules"}), timeout=20) as r:
            rows = json.loads(r.read())
        d = pd.DataFrame(rows).iloc[:, :6]
        d.columns = ["t", "open", "high", "low", "close", "volume"]
        d["t"] = pd.to_datetime(d.t, unit="ms")
        return d.set_index("t").astype(float)                    # last row = the bar forming now
    import updater as U
    T = _L()
    df, _tz = U.yahoo_chart(T.YAHOO[key], "1d", "5y")
    df = df.copy(); df["ts"] = pd.to_datetime(df.ts, utc=True)
    df.index = df.ts.dt.tz_localize(None).dt.normalize()
    df = df[["open", "high", "low", "close", "volume"]].astype(float)
    return df[~df.index.duplicated(keep="last")]


def _spec_index():
    """eid -> (batch path, entry) for every registered batch (cached per batch file times)."""
    T = _L(); idx = {}
    for b in T._registry().get("batches", []):
        path = os.path.join(T.MB, b["dir"])
        try:
            sp = T._mod(path, b["specs"])
            for e in getattr(sp, b.get("list", "E")):
                idx.setdefault(e[0], (path, b, e))
        except Exception:
            continue
    return idx


def _work(go_live=None, save=True):
    try:
        T = _L()
        st = _j(os.path.join(OUT, "state.json"), {"trades": {}})
        if not save:
            st["trades"] = {}
        if time.time() - S["elig_t"] >= ELIG_EVERY or not st.get("eligible"):
            S["elig_t"] = time.time()
            E, skipped = eligible()
            st["eligible"], st["skipped"], st["books_changed"] = E, skipped, sync_books(E)
            st["eligible_at"] = _now().strftime("%Y-%m-%d %H:%M")
        E = st.get("eligible") or []
        import engine_unify
        eng = engine_unify.shared()
        idx = _spec_index()
        go = pd.Timestamp(go_live or GO_LIVE) - pd.Timedelta(hours=5, minutes=30)      # UTC
        TR = st.setdefault("trades", {}); errs = []
        for e in E:
            for key, m in e["markets"].items():
                try:
                    path, b, ent = idx[m["eid"]]
                    eid, name, kind, mk, fn, p, nbrs, ex = ent
                    setting = next((s for s in (p,) + tuple(nbrs) if str(s) == m["setting"]), p)
                    df = _bars_live(m["src"], key, m["tf"], m["market"])
                    kw = {kk: vv for kk, vv in ex.items() if kk in ("sides", "time")}
                    if "ctx" in ex:
                        kw.update(T._ctx(ex["ctx"]))
                    if "market" in T._params(fn):
                        kw["market"] = m["market"]
                    bh = {"1h": 1, "4h": 4, "1d": 24, "15m": 0.25}.get(m["tf"], 24)
                    t = eng.sim(df, fn(df, setting, **kw), key, crypto=e["group"] == "crypto", bar_hours=bh)
                except Exception as x:
                    errs.append(f"{e['rule']} {key}: {type(x).__name__}: {x}"[:200]); continue
                last = df.index[-1]; now_px = float(df.close.iloc[-1])
                for _, r in (t.iterrows() if len(t) else []):
                    if pd.Timestamp(r.entry_time) < go:
                        continue
                    k_ = f"{e['rule']}|{key}|{pd.Timestamp(r.entry_time):%Y-%m-%d %H:%M}"
                    if (TR.get(k_) or {}).get("status") == "closed":
                        continue                                    # a closed paper trade is final
                    sg = 1 if r.side == "L" else -1
                    final = r.why != "end" and pd.Timestamp(r.exit_time) < last   # exits on the forming bar are not final yet
                    stop = float(r.stop) if "stop" in r and pd.notna(r.stop) else None
                    risk = abs(float(r.entry) - stop) / float(r.entry) if stop else None
                    x = {"rule": e["rule"], "key": key, "side": "long" if sg > 0 else "short", "tier": e["tier"],
                         "entry_time": f"{pd.Timestamp(r.entry_time):%Y-%m-%d %H:%M}", "entry": float(r.entry), "stop": stop,
                         "status": "closed" if final else "open", "sid": m["sid"], "market": m["market"]}
                    if final:
                        net = float(r.gross - r.costpart - (r.fund if "fund" in r else 0.0))
                        x.update(exit=float(r.exit), exit_time=f"{pd.Timestamp(r.exit_time):%Y-%m-%d %H:%M}", exit_reason=r.why,
                                 pnl=round(NOTIONAL * net, 2), ret=net, r=round(net / risk, 2) if risk else None)
                    else:
                        pct = (now_px / float(r.entry) - 1) * sg - 0.001
                        x.update(now=now_px, pnl_open=round(NOTIONAL * pct, 2))
                    TR[k_] = x
        st["errors"] = errs[:30]; st["at"] = _now().strftime("%Y-%m-%d %H:%M:%S")
        if not save:
            return st
        _w(os.path.join(OUT, "state.json"), st); S["err"] = None
    except Exception as e:
        S["err"] = f"{type(e).__name__}: {str(e)[:200]}"
    finally:
        if save:
            S["busy"] = False


def preview(since="2026-11-15 00:00"):
    """Dry run (nothing saved): what the trade log would hold if paper trading had started at `since` - a check of the plumbing."""
    st = _work(go_live=since, save=False) or {}
    tr = list((st.get("trades") or {}).values())
    return {"n": len(tr), "open": sum(1 for t in tr if t["status"] == "open"), "errors": st.get("errors"), "sample": tr[-6:]}


def tick(force=False):
    if S["busy"] or (not force and time.time() - S["t"] < EVERY):
        return False
    S["t"] = time.time(); S["busy"] = True
    threading.Thread(target=_work, name="labrules", daemon=True).start()
    return True


def trades():
    return list((_j(os.path.join(OUT, "state.json"), {}).get("trades") or {}).values())


def status():
    st = _j(os.path.join(OUT, "state.json"), {})
    return {"at": st.get("at"), "eligible_at": st.get("eligible_at"), "err": S.get("err"), "errors": st.get("errors"),
            "rules": [{"rule": e["rule"], "tier": e["tier"], "name": e["name"], "desk": e["desk"], "markets": sorted(e["markets"])}
                      for e in st.get("eligible") or []],
            "skipped": st.get("skipped") or [], "books_changed": st.get("books_changed")}


def selftest():
    """22 Nov: app/passbooks.py now keeps the forming bar. Same code on closed bars only vs with the forming bar: every closed trade
    that exits before the forming bar must be identical; the only difference allowed is a trade opening / staying open earlier."""
    import importlib
    import passbooks as P
    importlib.reload(P)
    out = {}
    for book in P.BOOKS:
        b = P.BOOKS[book]
        for coin in b["coins"]:
            df, live = P._bars(coin, b["tf"], b["n"])
            old = P._rows(book, coin, df.iloc[:-1]); new = P._rows(book, coin, df)
            oc = [r for r in old if r[5] == "closed" and pd.Timestamp(r[7]) < df.index[-1]]
            nc = [r for r in new if r[5] == "closed" and pd.Timestamp(r[7]) < df.index[-1]]
            out[f"{book} {coin}"] = {"closed_old": len(oc), "closed_new": len(nc), "identical": [tuple(map(str, r)) for r in oc] == [tuple(map(str, r)) for r in nc],
                                     "open_old": [str(r[0]) for r in old if r[5] == "open"], "open_new": [str(r[0]) for r in new if r[5] == "open"],
                                     "forming_bar": str(df.index[-1])}
    return out
