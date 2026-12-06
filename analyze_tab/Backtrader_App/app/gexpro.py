"""GEX PRO - gamma exposure rebuilt on what we tested (2026-11-30, Nikhil: "build a new section with latest concept of GEX .. I did have a
section for GEX but I doubt it's accurate or useful"). The old Gamma section (app/optlab.gex) is left as it is. Context only, not a signal
on its own - the one tested use is OG01 (Nifty ORB on negative-GEX days, Backtest PASSED).

1. EVENING GEX (the TESTED reading) - NIFTY and BANKNIFTY, every weekday from the NSE F&O bhavcopy (~18:00-19:00 IST), the exact method of
   MASTER_BACKTESTER/experiments/scout/2026-11-24/gex_india.py: every option 1-90 days to expiry, strikes within +-15 %, OI > 0,
   price = close if traded else settle, above intrinsic; IV by Black-Scholes (r 6.5 %); GEX = sum(sign x gamma x OI x S^2 x 1 %), calls +,
   puts -. Spot = the LAST TRADED price at 15:29:57 IST (captured live here, as OG01 does; the test's spot was the 15:29 close - NSE's
   official close differs by ~10 points and can flip the sign near zero), else Dhan's last bar, else NSE's close (marked "not exact").
   Also: gamma flip (zero-crossing within +-10 %), call / put wall (largest gamma x OI), next-expiry share of gamma, a "near zero" flag.
2. THREE SIGN MODELS - public OI does not say who is short. Classic (dealers long calls / short puts = the tested one); Writer (every
   option is written by a hedger, so all gamma is short - the common Indian view); Participant (NSE participant OI: the share of index
   calls / puts that FII + Pro hold SHORT, applied per side - untested).
3. VANNA / CHARM (classic sign, untested context): how the hedge would change for +1 vol point (vanna) and for one day passing (charm).
4. LIVE (intraday, 3-minute option-chain snapshots, the 2 nearest expiries only): classic GEX, flip, walls, by expiry. Our 24 Nov test:
   the intraday 09:29 reading did NOT predict Nifty's range (Bank Nifty: +31 % range on negative readings) - shown as context.
5. CHECKS - why the old Gamma section can mislead, and live health checks (data age, exact spot, lot sizes, method = test).
State: data_store/livedesk/gexpro/state.json; chains: data_store/livedesk/gexpro/chain_<day>.csv.gz. Started from app/tradelog.tick."""
from __future__ import annotations

import json
import math
import os
import threading
import time
from datetime import date, datetime, timedelta, timezone

import numpy as np
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
OUT = os.path.join(ROOT, "data_store", "livedesk", "gexpro")
STATE = os.path.join(OUT, "state.json")
MB = os.environ.get("MASTER_BACKTESTER") or os.path.expanduser("~/Documents/MASTER_BACKTESTER")
GEXF = os.path.join(MB, "experiments", "scout", "2026-11-24", "out", "gex_{}.csv")
PART = os.path.join(ROOT, "data_store", "market_data", "nse_participant_oi_2023_2026.csv")
OC = os.path.join(ROOT, "data_store", "flow", "option_chain")
SYMS = ("NIFTY", "BANKNIFTY")
IDX = {"NIFTY": "nifty", "BANKNIFTY": "banknifty"}
LOTS = {"NIFTY": 65, "BANKNIFTY": 30}
FROM = "2026-11-17"
IST = timezone(timedelta(hours=5, minutes=30))
R = 0.065
NEAR0 = 0.05            # |GEX / gross gamma| below this = "near zero": the sign can flip on a few points of spot
S: dict = globals().get("S") or {"t": 0.0, "busy": False, "err": None, "try": {}}
_LOCK = threading.Lock()
_C: dict = {}


# ------------------------------------------------------------------ Black-Scholes pieces (vectorised; same as the test)
def _N(x):
    x = np.asarray(x, float); z = np.abs(x) / math.sqrt(2); t = 1 / (1 + 0.3275911 * z)
    y = 1 - (((((1.061405429 * t - 1.453152027) * t) + 1.421413741) * t - 0.284496736) * t + 0.254829592) * t * np.exp(-z * z)
    return 0.5 * (1 + np.sign(x) * y)


def _n(x):
    return np.exp(-0.5 * x * x) / math.sqrt(2 * math.pi)


def _price(Sx, K, T, v, call):
    d1 = (np.log(Sx / K) + (R + 0.5 * v * v) * T) / (v * np.sqrt(T)); d2 = d1 - v * np.sqrt(T)
    c = Sx * _N(d1) - K * np.exp(-R * T) * _N(d2)
    return np.where(call, c, c - Sx + K * np.exp(-R * T))


def _iv(Sx, K, T, P, call):
    lo, hi = np.full(len(P), 0.01), np.full(len(P), 3.0)
    for _ in range(40):
        mid = (lo + hi) / 2; pm = _price(Sx, K, T, mid, call)
        hi = np.where(pm > P, mid, hi); lo = np.where(pm > P, lo, mid)
    iv = (lo + hi) / 2
    return np.where((iv > 0.02) & (iv < 2.9), iv, np.nan)


def _greeks(Sx, K, T, v, call):
    """gamma, vanna (d delta / d vol, per 1.00 vol), charm (d delta / d time, per year; calls and puts differ only by r terms)."""
    sq = np.sqrt(T); d1 = (np.log(Sx / K) + (R + 0.5 * v * v) * T) / (v * sq); d2 = d1 - v * sq
    g = _n(d1) / (Sx * v * sq)
    vanna = -_n(d1) * d2 / v
    charm_c = -_n(d1) * (2 * R * T - d2 * v * sq) / (2 * T * v * sq)
    charm = np.where(call, charm_c, charm_c)          # no dividend: put charm = call charm
    return g, vanna, charm


# ------------------------------------------------------------------ one evening, one index
def _clean(g: pd.DataFrame, Sx: float):
    T = (pd.to_datetime(g.expiry) - pd.to_datetime(g.date)).dt.days.values / 365.0
    K = g.strike.values.astype(float); call = (g.type.values == "CE"); oi = g.oi.values.astype(float)
    P = np.where(g.volume.values > 0, g.close.values, g.settle.values).astype(float)
    keep = (T >= 1 / 365) & (T <= 90 / 365) & (np.abs(K / Sx - 1) < 0.15) & (oi > 0) & (P > 0.05)
    intrinsic = np.where(call, np.maximum(Sx - K * np.exp(-R * T), 0), np.maximum(K * np.exp(-R * T) - Sx, 0))
    keep &= P > intrinsic + 0.01
    if keep.sum() < 10:
        return None
    T, K, call, oi, P = T[keep], K[keep], call[keep], oi[keep], P[keep]
    exp = pd.to_datetime(g.expiry).values[keep]
    iv = _iv(Sx, K, T, P, call); ok = ~np.isnan(iv)
    if ok.sum() < 10:
        return None
    return T[ok], K[ok], call[ok], oi[ok], iv[ok], exp[ok]


def evening(g: pd.DataFrame, Sx: float, part: dict | None = None) -> dict | None:
    c = _clean(g, Sx)
    if c is None:
        return None
    T, K, call, oi, iv, exp = c
    sign = np.where(call, 1.0, -1.0)
    gam, van, cha = _greeks(Sx, K, T, iv, call)
    unit = Sx * Sx * 0.01
    g0 = float(np.sum(sign * gam * oi * unit))                       # = the test's GEX (rupees per 1 % move)
    gross = float(np.sum(np.abs(gam * oi * unit)))
    grid = Sx * np.linspace(0.90, 1.10, 81)
    G = np.array([np.sum(sign * _greeks(s, K, T, iv, call)[0] * oi * s * s * 0.01) for s in grid])
    flip = None; cross = np.where(np.sign(G[:-1]) != np.sign(G[1:]))[0]
    if len(cross):
        i = cross[np.argmin(np.abs(grid[cross] - Sx))]
        flip = float(grid[i] - G[i] * (grid[i + 1] - grid[i]) / (G[i + 1] - G[i]))
    gk = gam * oi
    cg = pd.Series(gk[call]).groupby(K[call]).sum(); pg = pd.Series(gk[~call]).groupby(K[~call]).sum()
    nexp = exp.min(); nx = exp == nexp
    out = {"gex": g0, "gex_cr": round(g0 / 1e7, 1), "gex_norm": round(g0 / gross, 4) if gross else None, "gross_cr": round(gross / 1e7, 1),
           "regime": "negative" if g0 < 0 else "positive", "near_zero": bool(gross and abs(g0 / gross) < NEAR0),
           "flip": round(flip, 1) if flip else None, "call_wall": float(cg.idxmax()) if len(cg) else None,
           "put_wall": float(pg.idxmax()) if len(pg) else None, "spot": float(Sx), "n_opts": int(len(K)),
           "next_expiry": str(pd.Timestamp(nexp).date()), "next_expiry_share": round(float(np.sum(np.abs(gk[nx])) / np.sum(np.abs(gk))), 3),
           # second-order context (classic sign): dealer delta change in Rs Cr for +1 vol point / one day passing; hedge trade = the opposite
           "vanna_cr": round(float(np.sum(sign * van * oi * Sx * 0.01)) / 1e7, 1),
           "charm_cr": round(float(np.sum(sign * cha * oi * Sx / 365)) / 1e7, 1),
           "curve": [[round(float(s), 1), round(float(v) / 1e7, 1)] for s, v in zip(grid[::4], G[::4])]}
    # sign models
    out["models"] = {"classic": out["gex_cr"], "writer": round(-gross / 1e7, 1)}
    if part:
        nc, npu = part.get("net_call_share"), part.get("net_put_share")
        if nc is not None and npu is not None:   # hedgers hold net share n of every call / put (long gamma if n > 0, short if n < 0)
            gc = float(np.sum(gam[call] * oi[call] * unit)); gp = float(np.sum(gam[~call] * oi[~call] * unit))
            out["models"]["participant"] = round((nc * gc + npu * gp) / 1e7, 1)
    strikes = sorted(set(cg.index) | set(pg.index))
    out["by_strike"] = [[float(k), round(float(cg.get(k, 0)) * unit / 1e7, 2), round(float(pg.get(k, 0)) * unit / 1e7, 2)]
                        for k in strikes if abs(k / Sx - 1) <= 0.05]
    return out


# ------------------------------------------------------------------ participants (NSE, index options, all indices together)
def participants(day: str | None = None) -> dict | None:
    try:
        d = pd.read_csv(PART)
    except Exception:
        return None
    d = d[d.date <= day] if day else d
    if not len(d):
        return None
    last = d.date.max(); x = d[d.date == last].set_index("client_type")
    groups = {}
    for gname in x.index:
        r = x.loc[gname]
        groups[gname] = {"call_long": int(r.opt_idx_call_long), "call_short": int(r.opt_idx_call_short),
                         "put_long": int(r.opt_idx_put_long), "put_short": int(r.opt_idx_put_short),
                         "net_calls": int(r.opt_idx_call_long - r.opt_idx_call_short), "net_puts": int(r.opt_idx_put_long - r.opt_idx_put_short)}
    tc = sum(v["call_short"] for v in groups.values()); tp = sum(v["put_short"] for v in groups.values())
    big = [g for g in ("FII", "Pro") if g in groups]
    # FII + Pro taken as the hedgers ("dealers"): their NET share of all index calls / puts (long - short) / total open
    nc = sum(groups[g]["net_calls"] for g in big) / tc if tc else None
    npu = sum(groups[g]["net_puts"] for g in big) / tp if tp else None
    return {"date": last, "groups": groups, "hedgers": big,
            "net_call_share": round(nc, 3) if nc is not None else None, "net_put_share": round(npu, 3) if npu is not None else None,
            "note": "NSE participant OI covers ALL index options (Nifty, Bank Nifty, Fin Nifty ...) together, in contracts."}


# ------------------------------------------------------------------ state + fetching
def _now():
    return datetime.now(IST)


def _load():
    try:
        return json.load(open(STATE))
    except FileNotFoundError:
        return {"evening": {}, "ltp_close": {}}


def _save(st):
    os.makedirs(OUT, exist_ok=True); tmp = STATE + f".{os.getpid()}.tmp"
    with open(tmp, "w") as f:
        json.dump(st, f, default=str)
    os.replace(tmp, STATE)


def _chain(d: date) -> pd.DataFrame | None:
    p = os.path.join(OUT, f"chain_{d}.csv.gz")
    if os.path.exists(p):
        return pd.read_csv(p)
    import updater as U
    raw = U.http_get(f"{U.NSE}/fo/BhavCopy_NSE_FO_0_0_0_{d:%Y%m%d}_F_0000.csv.zip", U.NSE_HEADERS, timeout=30, tries=2)
    df = U._unzip_csv(raw); cols = {c.upper().strip(): c for c in df.columns}
    sub = df[df[cols["TCKRSYMB"]].isin(SYMS) & df[cols["FININSTRMTP"]].astype(str).str.contains("IDO|OPT", na=False)]
    vol = cols.get("TTLTRADGVOL") or cols.get("TTLTRDGVOL")
    g = pd.DataFrame({"sym": sub[cols["TCKRSYMB"]].values, "date": str(d),
                      "expiry": pd.to_datetime(sub[cols["XPRYDT"]].astype(str), errors="coerce").dt.strftime("%Y-%m-%d").values,
                      "strike": pd.to_numeric(sub[cols["STRKPRIC"]], errors="coerce").values,
                      "type": sub[cols["OPTNTP"]].astype(str).str.upper().str[:2].replace({"CA": "CE", "PU": "PE"}).values,
                      "close": pd.to_numeric(sub[cols["CLSPRIC"]], errors="coerce").values,
                      "settle": pd.to_numeric(sub[cols["STTLMPRIC"]], errors="coerce").values,
                      "volume": (pd.to_numeric(sub[vol], errors="coerce").fillna(0).values if vol else 0.0),
                      "oi": pd.to_numeric(sub[cols["OPNINTRST"]], errors="coerce").fillna(0).values,
                      "und": (pd.to_numeric(sub[cols["UNDRLYGPRIC"]], errors="coerce").values if "UNDRLYGPRIC" in cols else np.nan)})
    g = g.dropna(subset=["expiry", "strike", "close"])
    os.makedirs(OUT, exist_ok=True); g.to_csv(p, index=False, compression="gzip")
    return g


def _bars(d: date, sym: str):
    import dhan_live as DL
    sid = DL.ids_index(IDX[sym])
    raw = DL.intraday("IDX_I", sid, "INDEX", d, d, mins=1, oi=False) if sid else []
    return [b for b in raw if b["ts"].date() == d and (b["ts"].hour, b["ts"].minute) <= (15, 29)]


def capture_close():
    now = _now(); k = str(now.date()); tgt = now.replace(hour=15, minute=29, second=57, microsecond=0)
    if (tgt - now).total_seconds() > 0:
        time.sleep((tgt - now).total_seconds())
    try:
        import dhan_live as DL
        ids = {s: DL.ids_index(IDX[s]) for s in SYMS}
        q = DL.quote({"IDX_I": [i for i in ids.values() if i]}).get("IDX_I") or {}
        got = {s: float((q.get(str(i)) or {}).get("last_price")) for s, i in ids.items() if i and (q.get(str(i)) or {}).get("last_price")}
        if got:
            with _LOCK:
                st = _load(); st.setdefault("ltp_close", {})[k] = {**got, "at": _now().strftime("%H:%M:%S")}; _save(st)
    except Exception as e:
        S["err"] = f"close capture: {type(e).__name__}: {str(e)[:120]}"


def _evening_fill(st, now) -> bool:
    d = date.fromisoformat(max([FROM] + list(st["evening"].keys())))
    changed = False
    while d <= now.date():
        k = str(d)
        if d.weekday() < 5 and k not in st["evening"] and not (d == now.date() and now.hour * 60 + now.minute < 18 * 60):
            if time.time() - S["try"].get(k, 0) > (1200 if d == now.date() else 3600):
                S["try"][k] = time.time()
                try:
                    ch = _chain(d); P = participants(k); res = {}
                    cap = (st.get("ltp_close") or {}).get(k) or {}
                    for s in SYMS:
                        g = ch[ch.sym == s]
                        if not len(g):
                            continue
                        und = g.und.dropna(); official = float(und.median()) if len(und) else None
                        try:
                            lb = _bars(d, s)
                        except Exception:
                            lb = []
                        bar = float(lb[-1]["close"]) if lb and lb[-1]["ts"].hour * 60 + lb[-1]["ts"].minute >= 15 * 60 + 25 else None
                        Sx, how = (cap[s], "live price " + cap.get("at", "")) if s in cap else (bar, "Dhan last bar") if bar else (official, "NSE official close")
                        if not Sx:
                            continue
                        r = evening(g, Sx, P)
                        if r:
                            r.update(spot_used=how, exact=s in cap, spot_official=official, participants_date=(P or {}).get("date"))
                            res[s] = r
                    if res:
                        st["evening"][k] = {**res, "fetched": now.strftime("%Y-%m-%d %H:%M")}
                        changed = True
                except Exception as e:
                    S["err"] = f"bhavcopy {k}: {str(e)[:120]}"      # not published yet / holiday
        d += timedelta(days=1)
    return changed


def _work():
    with _LOCK:
        st = _load(); now = _now()
        if _evening_fill(st, now):
            _save(st)


def tick():
    n = _now(); m = n.hour * 60 + n.minute
    if n.weekday() < 5 and 15 * 60 + 24 <= m <= 15 * 60 + 29 and getattr(threading, "_gexpro_cap", None) != str(n.date()):
        threading._gexpro_cap = str(n.date())
        threading.Thread(target=capture_close, name="gexpro-close", daemon=True).start()
    if S["busy"] or time.time() - S["t"] < 60:
        return
    S["t"] = time.time(); S["busy"] = True

    def run():
        try:
            _work()
        except Exception as e:
            S["err"] = f"{type(e).__name__}: {str(e)[:160]}"
        finally:
            S["busy"] = False
    threading.Thread(target=run, name="gexpro", daemon=True).start()


# ------------------------------------------------------------------ live intraday (3-minute snapshots, 2 nearest expiries)
def live(sym: str) -> dict:
    fs = sorted(f for f in os.listdir(OC) if f.endswith(".csv.gz")) if os.path.isdir(OC) else []
    if not fs:
        return {"err": "no option-chain snapshots"}
    p = os.path.join(OC, fs[-1]); mt = os.path.getmtime(p)
    key = (sym, p, mt)
    if _C.get("live_k") == key:
        return _C["live"]
    D = pd.read_csv(p); D = D[(D.symbol == sym) & (D.oi > 0) & (D.iv > 0)].dropna(subset=["expiry"])
    if not len(D):
        return {"err": f"no {sym} rows in {fs[-1]}"}
    t = D.ts.max(); X = D[D.ts == t]; Sx = float(X.underlying.iloc[0])
    lot = _lot(sym)
    T = np.maximum((pd.to_datetime(X.expiry + " 15:30:00") - pd.Timestamp(t)).dt.total_seconds().values / 86400 / 365, 1 / 365 / 24)
    K = X.strike.values.astype(float); call = (X.side.values == "CE"); iv = X.iv.values / 100
    oi = X.oi.values.astype(float)          # 30 Nov check: the snapshot's OI is in UNITS (19 Nov 15:31 = the bhavcopy's OI), not lots
    gam, van, cha = _greeks(Sx, K, T, iv, call); sign = np.where(call, 1.0, -1.0); unit = Sx * Sx * 0.01
    tot = float(np.sum(sign * gam * oi * unit))
    grid = Sx * np.linspace(0.96, 1.04, 33)
    G = [float(np.sum(sign * _greeks(s, K, T, iv, call)[0] * oi * s * s * 0.01)) for s in grid]
    flip = None
    for (s1, g1), (s2, g2) in zip(zip(grid, G), zip(grid[1:], G[1:])):
        if (g1 < 0) != (g2 < 0):
            f = s1 + (s2 - s1) * (0 - g1) / (g2 - g1)
            flip = f if flip is None or abs(f - Sx) < abs(flip - Sx) else flip
    by_exp = {}
    for e in sorted(X.expiry.unique()):
        m_ = X.expiry.values == e
        by_exp[e] = {"gex_cr": round(float(np.sum(sign[m_] * gam[m_] * oi[m_] * unit)) / 1e7, 1),
                     "gross_cr": round(float(np.sum(gam[m_] * oi[m_] * unit)) / 1e7, 1)}
    gk = pd.DataFrame({"k": K, "c": np.where(call, gam * oi * unit, 0), "p": np.where(~call, gam * oi * unit, 0)}).groupby("k").sum()
    near = gk[(gk.index / Sx - 1).__abs__() <= 0.05]
    out = {"sym": sym, "day": fs[-1][:10], "at": str(t)[11:16], "spot": Sx, "lot": lot, "gex_cr": round(tot / 1e7, 1),
           "regime": "negative" if tot < 0 else "positive", "flip": round(flip, 1) if flip else None,
           "call_wall": float(gk.c.idxmax()) if len(gk) else None, "put_wall": float(gk.p.idxmax()) if len(gk) else None,
           "by_expiry": by_exp, "vanna_cr": round(float(np.sum(sign * van * oi * Sx * 0.01)) / 1e7, 1),
           "charm_cr": round(float(np.sum(sign * cha * oi * Sx / 365)) / 1e7, 1),
           "curve": [[round(float(s), 1), round(v / 1e7, 1)] for s, v in zip(grid, G)],
           "by_strike": [[float(k), round(float(r.c) / 1e7, 2), round(float(r.p) / 1e7, 2)] for k, r in near.iterrows()],
           "age_min": round((time.time() - mt) / 60, 1)}
    _C["live_k"], _C["live"] = key, out
    return out


def _lot(sym):
    try:
        import fnoflow as FF
        f = (FF.universe().get(sym) or {}).get("futs") or []
        if f and f[0][2]:
            return int(f[0][2])
    except Exception:
        pass
    return LOTS[sym]


# ------------------------------------------------------------------ history + checks + api
def history(sym: str, st: dict, n: int = 90) -> list:
    rows = {}
    try:
        h = pd.read_csv(GEXF.format(sym))
        for r in h.tail(n).itertuples():
            rows[str(r.date)[:10]] = {"gex_cr": round(r.gex / 1e7, 1), "norm": round(r.gex_norm, 4), "spot": r.spot, "src": "test file"}
    except Exception:
        pass
    for k, v in st.get("evening", {}).items():
        if sym in v:
            rows[k] = {"gex_cr": v[sym]["gex_cr"], "norm": v[sym]["gex_norm"], "spot": v[sym]["spot"], "src": "live" + ("" if v[sym].get("exact") else " (spot not exact)")}
    return [{"day": k, **rows[k]} for k in sorted(rows)[-n:]]


def checks(sym: str, st: dict, L: dict, E: dict | None) -> list:
    out = []
    def add(ok, what, why):
        out.append({"ok": ok, "what": what, "why": why})
    ks = sorted(st.get("evening", {}))
    last = ks[-1] if ks else None
    add(bool(last) and (date.today() - date.fromisoformat(last)).days <= 4, "Evening GEX is fresh",
        f"latest evening {last or 'none yet'} (NSE posts the bhavcopy ~18:00-19:00 IST)")
    if E:
        add(E.get("exact", False), "Spot is the live 15:29:57 price (as tested)", E.get("spot_used", ""))
        add(not E.get("near_zero"), "Reading is clear of zero", f"GEX / gross gamma = {E.get('gex_norm')} (near zero below {NEAR0}: a few points of spot can flip the sign)")
    add(True, "Open interest read in units (no lot multiplier)", "snapshot OI = bhavcopy OI (checked 30 Nov); the old Gamma section multiplies by the lot again")
    add(bool(L) and not L.get("err") and (L.get("age_min") or 999) < 30, "Live snapshot is recent",
        f"{L.get('day')} {L.get('at')} ({L.get('age_min')} min old)" if L and not L.get("err") else (L or {}).get("err", "no snapshot"))
    return out


OLD_ISSUES = [
    "It reads only the NEAREST expiry of the latest intraday snapshot. Our 24 Nov test: that intraday reading did not predict Nifty's range "
    "(1.05x); the reading that did (1.22x, and OG01's edge) is the EVENING one across all expiries 1-90 days.",
    "It says 'Positive gamma: expect ranges / Negative: expect bigger moves' for Bank Nifty too - on Bank Nifty the evening reading pointed "
    "the OTHER way (0.89x, 2 of 13 years).",
    "It assumes dealers are long calls and short puts. In India most options are written by FII / prop desks and bought by clients, so the "
    "sign itself is a model - shown here next to the writer and participant models.",
    "It multiplies the snapshot's OI by the lot size, but that OI is already in units (checked 30 Nov: the 19 Nov 15:31 snapshot equals the "
    "bhavcopy's OI strike by strike) - so every rupee figure it shows is ~65x too big (Nifty) / ~30x (Bank Nifty). Signs are unaffected.",
    "Its flip is searched only within +-4 % of spot; the tested flip uses +-10 %.",
]
EVIDENCE = [
    {"what": "Nifty: next-day range after a NEGATIVE evening GEX", "result": "1.22x the range after a positive one (2014-2026, 9 of 13 years; 1.40x when already volatile, 1.04x when calm)", "verdict": "holds"},
    {"what": "Bank Nifty: the same", "result": "0.89x - the opposite (2 of 13 years)", "verdict": "fails"},
    {"what": "OG01 Nifty ORB only on negative-GEX days (hedged synthetic)", "result": "120 trades, PF 1.58, every year > 1; same rule on positive days PF 0.97", "verdict": "Backtest PASSED - paper since 30 Nov"},
    {"what": "Plain ORB on negative days / wall fade on positive days", "result": "PF 0.22-0.79 on both indices", "verdict": "fails"},
    {"what": "Intraday GEX at 09:29 (Dhan 1-min chains)", "result": "Nifty 1.05x range; Bank Nifty 1.31x (all 3 years)", "verdict": "Bank Nifty context only"},
]


def api(sym: str = "NIFTY") -> dict:
    sym = sym if sym in SYMS else "NIFTY"
    st = _load()
    ks = [k for k in sorted(st.get("evening", {})) if sym in st["evening"][k]]
    E = st["evening"][ks[-1]][sym] | {"day": ks[-1]} if ks else None
    try:
        L = live(sym)
    except Exception as e:
        L = {"err": f"{type(e).__name__}: {str(e)[:120]}"}
    P = participants()
    return {"ok": True, "sym": sym, "evening": E, "live": L, "participants": P, "history": history(sym, st),
            "checks": checks(sym, st, L if isinstance(L, dict) else {}, E), "old_issues": OLD_ISSUES, "evidence": EVIDENCE,
            "tested_use": "Nifty evening GEX < 0 -> OG01 trades the next session (Forward Test). Everything else here is context.",
            "err": S.get("err")}
