"""
KAIROS ORDER-FLOW READ (v1, 13 Nov 2026, Nikhil: "orderflow concepts getting recorded under research ... which orderflow events
overlap and or sequentially fit in .. start getting those over here for kairos to make a decision to trade or not").

For one signal (market + side), read the live order-flow event log (app/ofpatterns.py -> data_store/livedesk/ofpatterns/events)
and find the order-flow study's scenarios (app/ofstudy.py) that fired in the last 2 closed bars on each timeframe:
  singles, singles by context (with / against a trend day, rotation day, at yesterday's value edge), the 8 overlaps
  (two patterns, same side, within 2 bars) and 2 of the 4 sequences (Absorb And Turn, Trap Flip).
Each scenario is looked up in the study's latest verdicts (data_store/research/ofstudy/latest.json) for that market's scope.

Decision rule, fixed before use (docs/kairos/research-queue-2026-11-13.md):
  Strong for 2+ study runs in a row AGAINST the trade -> Kairos skips. Strong WITH the trade -> confirmation note.
  Promising -> context only. Anything else -> recorded, no effect. Stale events (> 30 min) -> no effect.
Not matched live: Failed Auction and Trend Continuation sequences (need bar-by-bar value data, not just event rows).
Read only. Nothing here trades.
"""
from __future__ import annotations

import json
import os
from datetime import datetime, timedelta

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
EV_DIR = os.path.join(ROOT, "data_store", "livedesk", "ofpatterns", "events")
STUDY = os.path.join(ROOT, "data_store", "research", "ofstudy", "latest.json")
BARS = 2              # scenario must complete in the last 2 closed bars of its timeframe
STALE_MIN = 30
STRONG_STREAK = 2
MAJORS, ALTS = {"BTC", "ETH", "SOL"}, {"BNB", "XRP", "LINK", "AVAX", "UNI", "ZEC", "DASH"}
METALS, INDEX = {"GOLD", "SILVER", "COPPER", "CRUDE", "NATGAS"}, {"NIFTY", "BANKNIFTY"}
ALIAS = {"PAXG": "GOLD", "XAU": "GOLD"}
PNAME = {"stack": "Stacked Imbalances", "absorb": "Absorption", "exhaust": "Exhaustion", "unfinished": "Unfinished Auction",
         "finished": "Finished Auction", "trapped": "Trapped Traders", "div": "Delta Divergence"}
OVERLAPS = [("absorb", "trapped"), ("exhaust", "finished"), ("stack", "unfinished"), ("div", "absorb"),
            ("exhaust", "div"), ("trapped", "stack"), ("absorb", "exhaust"), ("finished", "trapped")]   # same list as ofstudy.OVERLAPS
_C: dict = {"study": (None, None), "ev": {}}


def scope(mkt):
    if mkt in MAJORS:
        return "Crypto Majors · 12 Mo"
    if mkt in ALTS:
        return "Crypto Alts · Live"
    if mkt in METALS:
        return "Metals & Energy · Live"
    if mkt in INDEX:
        return "India Index · Live"
    return "India Stocks · Live"


def _study():
    try:
        mt = os.path.getmtime(STUDY)
    except OSError:
        return {}, None
    if _C["study"][0] != mt:
        d = json.load(open(STUDY))
        _C["study"] = (mt, ({t["id"]: t for t in d.get("tests", [])}, d.get("at")))
    return _C["study"][1]


def _events(day):
    p = os.path.join(EV_DIR, f"{day}.jsonl")
    try:
        mt = os.path.getmtime(p)
    except OSError:
        return [], None
    c = _C["ev"].get(day)
    if not c or c[0] != mt:
        rs = []
        with open(p) as f:
            for ln in f:
                try:
                    rs.append(json.loads(ln))
                except Exception:
                    pass
        _C["ev"][day] = c = (mt, rs)
        for k in sorted(_C["ev"])[:-3]:
            _C["ev"].pop(k, None)
    return c[1], c[0]


def _label(sc):
    kind, rest = sc.split("|", 1)
    if kind == "single":
        return PNAME.get(rest, rest)
    if kind.startswith("ctx_"):
        return PNAME.get(rest, rest) + " · " + {"ctx_withtrend": "With Trend Day", "ctx_againsttrend": "Against Trend Day",
                                                 "ctx_rotation": "Rotation Day", "ctx_valueedge": "At Value Edge"}[kind]
    if kind == "ovl":
        a, b = rest.split("+")
        return f"{PNAME.get(a, a)} + {PNAME.get(b, b)}"
    return {"seq_turn": "Absorb And Turn (absorption → stacked)", "seq_flip": "Trap Flip (trapped → stacked)"}.get(rest, rest)


def scenarios(recs, recent):
    """recs: one market, one timeframe, one session, sorted by bar. recent(rec) -> True if its bar is in the window.
    Returns [(scenario_id, side, rec)] for scenarios completing on a recent bar - the same definitions as app/ofstudy.py."""
    out = []
    at = {}
    for r in recs:
        at.setdefault((r["pattern"], r["side"]), []).append(r)
    for r in recs:
        if not recent(r):
            continue
        p, cx = r["pattern"], r.get("ctx") or {}
        out.append(("single|" + p, r["side"], r))
        dt = cx.get("day_type") or ""
        if dt.startswith("Trend"):
            withd = (dt == "Trend Up") == (r["side"] == "long")
            out.append((("ctx_withtrend|" if withd else "ctx_againsttrend|") + p, r["side"], r))
        elif dt == "Rotation":
            out.append(("ctx_rotation|" + p, r["side"], r))
        if cx.get("atr") and r.get("close") and cx.get("prior_vah_pct") is not None:
            atr_pct = cx["atr"] / r["close"] * 100
            e = min(abs(cx.get("prior_vah_pct") or 99), abs(cx.get("prior_val_pct") or 99))
            if e <= 0.5 * atr_pct:
                out.append(("ctx_valueedge|" + p, r["side"], r))
    bar = lambda r: (r.get("ctx") or {}).get("bar", -99)
    for side in ("long", "short"):
        for a, b in OVERLAPS:
            seen = set()
            for ra in at.get((a, side), []):
                for rb in at.get((b, side), []):
                    if abs(bar(rb) - bar(ra)) <= 2:
                        last = ra if bar(ra) >= bar(rb) else rb
                        if recent(last) and bar(last) not in seen:
                            seen.add(bar(last)); out.append((f"ovl|{a}+{b}", side, last))
        st = at.get(("stack", side), [])
        for first, code in (("absorb", "seq_turn"), ("trapped", "seq_flip")):
            seen = set()
            for r0 in at.get((first, side), []):
                j = next((s for s in st if bar(r0) < bar(s) <= bar(r0) + 3), None)
                if j is not None and recent(j) and bar(j) not in seen:
                    seen.add(bar(j)); out.append((f"seq|{code}", side, j))
    return out


def read(mkt, side, now=None, tfs=(15, 30, 60, 240)) -> dict:
    """Order-flow read for a signal. now = IST datetime (naive)."""
    mkt = ALIAS.get(str(mkt).upper(), str(mkt).upper())
    now = now or datetime.now()
    tests, study_at = _study()
    recs, newest = [], None
    for dd in (now.date() - timedelta(days=1), now.date()):
        rs, mt = _events(dd.strftime("%Y-%m-%d"))
        recs += [r for r in rs if r.get("mkt") == mkt]
        newest = max(newest or 0, mt or 0) or newest
    age = None if not newest else (datetime.now().timestamp() - newest) / 60
    sc = scope(mkt)
    out = {"mkt": mkt, "scope": sc, "study_at": study_at, "events_age_min": None if age is None else round(age, 1), "items": []}
    if not recs:
        out.update(tag="none", note="no order-flow events recorded for this market", gate=False)
        return out
    seen = set()
    for tf in tfs:
        byday = {}
        for r in recs:
            if r.get("tf") == tf:
                byday.setdefault(r["d"], []).append(r)

        def recent(r, tf=tf):
            try:
                t = datetime.strptime(r["t_ist"], "%Y-%m-%d %H:%M") + timedelta(minutes=tf)   # bar close
            except Exception:
                return False
            return now - timedelta(minutes=BARS * tf) <= t <= now + timedelta(minutes=1)

        for d, rs in byday.items():
            rs.sort(key=lambda r: (r.get("ctx") or {}).get("bar", 0))
            for sid, sd, r in scenarios(rs, recent):
                k = (tf, sid, sd)
                if k in seen:
                    continue
                seen.add(k)
                t = tests.get(f"{sc}|{tf}|{sid}") or {}
                out["items"].append({"tf": tf, "sc": sid, "label": _label(sid), "side": sd, "rel": "for" if sd == side else "against",
                                     "at": r.get("t_ist"), "verdict": t.get("verdict") or "Not tested", "streak": t.get("streak") or 0,
                                     "n": t.get("n"), "net_bp": t.get("net1"), "test_bp": t.get("test")})
    rank = {"Strong": 0, "Promising": 1, "Mixed": 2, "No Edge": 3, "Too Few": 4, "Not tested": 5}
    out["items"].sort(key=lambda x: (rank.get(x["verdict"], 5), x["tf"]))
    strong = lambda rel: [x for x in out["items"] if x["rel"] == rel and x["verdict"] == "Strong" and x["streak"] >= STRONG_STREAK]
    prom = lambda rel: [x for x in out["items"] if x["rel"] == rel and x["verdict"] == "Promising"]
    sa, sf, pa, pf = strong("against"), strong("for"), prom("against"), prom("for")
    stale = age is None or age > STALE_MIN
    out.update(strong_against=sa, strong_for=sf, promising_against=pa, promising_for=pf, stale=stale,
               gate=bool(sa) and not stale)
    nf = sum(1 for x in out["items"] if x["rel"] == "for"); na = len(out["items"]) - nf
    out["tag"] = "none" if not out["items"] else "for" if na == 0 else "against" if nf == 0 else "mixed"
    fmt = lambda xs: "; ".join(f"{x['label']} {x['tf']}M ({x['verdict']})" for x in xs[:3])
    if not out["items"]:
        note = "no order-flow scenario in the last 2 bars"
    elif sa:
        note = "STRONG flow against the trade: " + fmt(sa)
    elif sf:
        note = "strong flow with the trade: " + fmt(sf)
    elif pa or pf:
        note = (f"promising against: {fmt(pa)}" if pa else "") + (" · " if pa and pf else "") + (f"promising with: {fmt(pf)}" if pf else "")
    else:
        note = f"{nf} with / {na} against, none tested Strong or Promising: " + fmt(out["items"])
    if stale:
        note += f" · events {('%.0f' % age) if age is not None else '?'} min old - not used"
    out["note"] = note
    return out
