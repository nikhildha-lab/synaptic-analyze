"""
ORDER BOOK ZONES - the engine behind the revamped Research -> Order Books page (2026-12-06, Nikhil: "order book page need a revamp with
more useful info .. add to the planning with other pages and proceed"; plan: "Synaptic Research Pages: Revamp Plan", Order Book section).

Crypto (top 50 coins): fed once a pass by app/xbooks.py with every venue's raw book. For each coin it builds:
  * zones: resting size added up across exchanges in 0.1 % price buckets (spot + perp), after dropping
      - broken feeds (a venue whose own mid is > 0.5 % away from the consensus mid, or a crossed book),
      - market-maker grids (4+ levels of the same size on one venue, each >= 3x that venue's usual level),
    a zone = a bucket >= 4x the normal bucket size on its side, on 2+ venues, within 2 % of price;
    tracked while it stays >= 2x normal: standing time, status Holding / Absorbing / Thinning, and when it goes: Pulled / Filled / Broken;
  * pulled vs executed: every drop in a big zone's size is "executed" if price traded into the zone in that minute (Binance 1-minute
    high / low), otherwise "pulled". Ratios per side over 5, 15 and 60 minutes, and a lean (Buyers Real / Sellers Real / Neutral /
    Too Few). UNTESTED: shown as context; logged to data_store/livedesk/obzones/ for the test;
  * cost to trade $100k / $1M (walking the healthy spot books from mid), liquidity vs its own last 24 h,
  * book balance at 0.5 / 1 / 3 % (spot and perp), its history, spot vs perp agreement,
  * icebergs: a zone traded into 3+ times that keeps its size,
  * a heatmap (minute frames of the buckets within 2 %), a verdict line, and an overview row for every coin.
Commodities (Hyperliquid perps, app/bookwalls.py) and India (Nifty / Bank Nifty futures book, app/bigwalls.py) are shown through the
same page from those engines' own outputs.

Read-only public data. Nothing here places an order. Context only - not a signal, not advice.
"""
from __future__ import annotations

import json
import math
import os
import statistics
import threading
import time
import urllib.request
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
OUT = os.path.join(ROOT, "data_store", "livedesk", "obzones")
IST = timezone(timedelta(hours=5, minutes=30))
STEP = 0.001          # bucket = 0.1 % of the day's reference price
BAND = 0.02           # zones and heatmap within +/- 2 %
BIG, KEEP = 4.0, 2.0  # a zone starts at 4x normal, is tracked while >= 2x normal
MIN_VENUES = 2
STAND_MIN = 10        # minutes before a zone counts as standing
HEAT_N = 120          # heatmap frames kept (one a pass, ~2 h)
HIST_N = 240          # balance / cost history kept (~4 h)
WINDOWS = (5, 15, 60)
MIN_GONE = 10         # big-order removals needed in a window for a lean
LEAN_PTS = 20         # executed-share gap (points) for a lean
UNI_V = 4              # bump to rebuild the cached coin list
UA = {"User-Agent": "Mozilla/5.0 (MarketPulse paper desk)", "Accept": "application/json"}

STABLE = {"USDT", "USDC", "DAI", "FDUSD", "USDE", "TUSD", "PYUSD", "USDS", "USD1", "BUSD", "USDD", "FRAX", "GHO", "RLUSD", "USDG", "USDP",
          "USDY", "USDX", "SUSDE", "SUSDS", "BFUSD", "USD0", "EURC", "EURT", "LUSD", "CRVUSD", "USTC", "USDB", "XUSD", "USDF", "USDTB"}
WRAPPED = {"WBTC", "WETH", "STETH", "WSTETH", "WEETH", "CBBTC", "WBETH", "RETH", "JITOSOL", "LBTC", "BETH", "METH", "MSOL", "BSOL", "EZETH",
           "RSETH", "SOLVBTC", "TBTC", "CBETH", "OSETH", "SWETH", "WBNB", "WTRX", "WHYPE", "XAUT", "PAXG", "BTCB", "CLBTC", "SAVAX", "JUPSOL",
           "BNSOL", "LSETH", "STHYPE", "KHYPE", "WEETHS", "PUFETH", "SFRXETH", "FRXETH", "EETH", "UNIBTC", "PUMPBTC", "ENZOBTC"}

S: dict = globals().get("S") or {"coins": {}, "uni": {"t": 0, "list": [], "err": None}, "err": None, "at": None}
_LOCK = globals().get("_LOCK") or threading.Lock()


def _get(url, timeout=8):
    with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=timeout) as r:
        return json.loads(r.read().decode())


# ------------------------------------------------------------------ universe: top 50 coins by market cap (CoinGecko, once a day)
def universe(fallback):
    """Top 50 by market cap (stablecoins included; wrapped / staked coins left out; must trade on Binance vs USDT); GOLD (PAXG) at the end. Cached a day."""
    U = S["uni"]
    if U["list"] and time.time() - U["t"] < 86400 and U.get("v") == UNI_V:
        return list(U["list"])
    path = os.path.join(OUT, "universe.json")
    try:
        d = json.load(open(path))
        if time.time() - d.get("t", 0) < 86400 and len(d.get("list") or []) >= 30 and d.get("v") == UNI_V:
            U.update(t=d["t"], list=d["list"], v=UNI_V); return list(U["list"])
    except Exception:
        pass
    try:
        rows = _get("https://api.coingecko.com/api/v3/coins/markets?vs_currency=usd&order=market_cap_desc&per_page=250&page=1", timeout=15)
        listed = set()                               # tradeable = a Binance spot or futures USDT pair (fund / loan / fiat tokens drop out)
        for url in ("https://api.binance.com/api/v3/ticker/price", "https://fapi.binance.com/fapi/v1/ticker/price"):
            try:
                listed |= {x["symbol"][:-4] for x in _get(url, timeout=15) if x.get("symbol", "").endswith("USDT")}
            except Exception:
                pass
        out = []
        for r in rows:
            s = str(r.get("symbol") or "").upper()
            if not s or s in WRAPPED or "_" in s or s in out:          # 2026-12-06 (Nikhil: "should be with stable coins also"): stablecoins kept
                continue
            if listed and s not in listed and s not in fallback:       # must trade on Binance vs USDT (fund / loan tokens and USDT itself drop out)
                continue
            out.append(s)
            if len(out) >= 50:
                break
        if len(out) >= 30:
            if "GOLD" not in out:
                out.append("GOLD")
            U.update(t=time.time(), list=out, err=None, v=UNI_V)
            os.makedirs(OUT, exist_ok=True)
            json.dump({"t": U["t"], "v": UNI_V, "list": out, "at": datetime.now(IST).strftime("%Y-%m-%d %H:%M")}, open(path, "w"))
            return list(out)
    except Exception as e:
        U["err"] = f"{type(e).__name__}: {e}"[:120]
        U["t"] = time.time() - 86400 + 1800          # retry in 30 min
    return list(U["list"] or fallback)


# ------------------------------------------------------------------ helpers
def _vmid(b, a):
    if not b or not a:
        return None
    bb, aa = max(p for p, _ in b), min(p for p, _ in a)
    return (bb + aa) / 2 if 0 < bb < aa else None


def _grid_drop(rows):
    """rows [(price, coins)] one venue one side within the band -> the same rows without market-maker grid levels:
    4+ levels of the same size (to 4 significant figures), each >= 3x that venue's usual level, evenly spaced in price (gaps within 25 %)."""
    if len(rows) < 8:
        return rows, 0
    usd = [p * q for p, q in rows]
    med = statistics.median(usd)
    if med <= 0:
        return rows, 0
    groups = {}
    for i, (p, q) in enumerate(rows):
        if usd[i] >= 3 * med and q > 0:
            groups.setdefault(f"{q:.4g}", []).append(i)
    drop = set()
    for idx in groups.values():
        if len(idx) < 4:
            continue
        idx = sorted(idx, key=lambda i: rows[i][0])
        run = [idx[0]]
        for j in range(1, len(idx)):
            gap = rows[idx[j]][0] - rows[run[-1]][0]
            if len(run) == 1:
                run.append(idx[j]); g0 = gap; continue
            if g0 > 0 and 0.75 * g0 <= gap <= 1.25 * g0:
                run.append(idx[j])
            else:
                if len(run) >= 4:
                    drop.update(run)
                run = [run[-1], idx[j]]; g0 = gap
        if len(run) >= 4:
            drop.update(run)
    return [r for i, r in enumerate(rows) if i not in drop], len(drop)


def _walk(levels, usd_target, mid, side):
    """average fill vs mid in bps for a market order of usd_target through levels [(price, coins)] (asks for a buy, bids for a sell)."""
    rows = sorted(levels, key=lambda x: x[0], reverse=(side == "sell"))
    got_usd = got_q = 0.0
    for p, q in rows:
        take = min(q, (usd_target - got_usd) / p)
        got_usd += take * p; got_q += take
        if got_usd >= usd_target - 1e-6:
            avg = got_usd / got_q
            return round(abs(avg / mid - 1) * 1e4, 1)
    return None                                       # book (within +/-3 %) too thin


def _kline_range(coin):
    """last ~2 minutes' high / low from Binance (perp first, spot next) - used to tell executed from pulled."""
    base = "PAXG" if coin == "GOLD" else coin
    for url in (f"https://fapi.binance.com/fapi/v1/klines?symbol={base}USDT&interval=1m&limit=2",
                f"https://api.binance.com/api/v3/klines?symbol={base}USDT&interval=1m&limit=2"):
        try:
            k = _get(url, timeout=5)
            if k:
                return min(float(x[3]) for x in k), max(float(x[2]) for x in k)
        except Exception:
            continue
    return None


def ranges(coins):
    with ThreadPoolExecutor(max_workers=8) as ex:
        return dict(zip(coins, ex.map(_kline_range, coins)))


# ------------------------------------------------------------------ one coin, one pass
def _state(c):
    return S["coins"].setdefault(c, {"ref": None, "day": None, "normal": {"bid": deque(maxlen=60), "ask": deque(maxlen=60)},
                                      "zones": {}, "events": deque(maxlen=400), "gone": deque(maxlen=3000), "heat": deque(maxlen=HEAT_N),
                                      "hist": deque(maxlen=HIST_N), "cost24": deque(maxlen=1440), "last": None})


def feed(c, books, labels, now_ts=None, rng=None):
    with _LOCK:
        return _feed(c, books, labels, now_ts, rng)


def _feed(c, books, labels, now_ts=None, rng=None):
    """books {venue_key: (bids, asks)} raw [(price, coins)]; labels {venue_key: 'Binance Perp'}; rng (low, high) of the last minutes."""
    now_ts = now_ts or time.time()
    st = _state(c)
    mids = [m for m in (_vmid(b, a) for b, a in books.values()) if m]
    if not mids:
        return None
    mid = statistics.median(mids)
    day = datetime.fromtimestamp(now_ts, IST).strftime("%Y-%m-%d")
    if st["ref"] is None or st["day"] != day or abs(mid / st["ref"] - 1) > 0.05:
        st["ref"], st["day"], st["zones"] = mid, day, {}
    step = st["ref"] * STEP
    lo, hi = mid * (1 - 0.03), mid * (1 + 0.03)

    health, grid_n = {}, 0
    buckets = {}                                     # (side, b) -> {"usd", "spot", "perp", "venues": set}
    spot_bids, spot_asks = [], []
    bal = {"spot": {}, "perp": {}}
    for k, (b, a) in books.items():
        vm = _vmid(b, a)
        typ = "perp" if k.endswith("_p") else "spot"
        bad = vm is None or abs(vm / mid - 1) > 0.005
        health[k] = {"label": labels.get(k, k), "ok": not bad, "why": None if not bad else ("crossed or empty book" if vm is None else f"price {100*(vm/mid-1):+.2f}% off")}
        if bad:
            continue
        vb = [(p, q) for p, q in b if lo <= p < mid]
        va = [(p, q) for p, q in a if mid < p <= hi]
        if typ == "spot":
            spot_bids += vb; spot_asks += va          # cost to trade: every real level, grids included
        for side, rows in (("bid", vb), ("ask", va)):
            kept, n = (rows, 0) if k == "hyperliquid_p" else _grid_drop(rows)
            grid_n += n
            for lim in (0.5, 1, 3):
                bal[typ].setdefault((side, lim), 0.0)
                bal[typ][(side, lim)] += sum(p * q for p, q in kept if abs(p / mid - 1) * 100 <= lim)
            if k == "hyperliquid_p":                  # bucketed venue: counted in balance, not in zones
                continue
            for p, q in kept:
                if abs(p / mid - 1) > BAND:
                    continue
                bi = int(math.floor(p / step))
                z = buckets.setdefault((side, bi), {"usd": 0.0, "spot": 0.0, "perp": 0.0, "venues": set()})
                u = p * q
                z["usd"] += u; z[typ] += u; z["venues"].add(k)

    # normal bucket size per side (median of non-empty buckets within 1 %), smoothed over the last hour
    for side in ("bid", "ask"):
        vals = [z["usd"] for (s_, bi), z in buckets.items() if s_ == side and abs((bi + 0.5) * step / mid - 1) <= 0.01]
        if len(vals) >= 5:
            st["normal"][side].append(statistics.median(vals))
    normal = {s_: (statistics.median(st["normal"][s_]) if st["normal"][s_] else None) for s_ in ("bid", "ask")}

    # ---- zone tracking
    touched = lambda bi: rng is not None and rng[0] <= (bi + 1) * step and rng[1] >= bi * step
    zones = st["zones"]
    tnow = now_ts
    for (side, bi), z in buckets.items():
        n = normal[side]
        if not n:
            continue
        key = f"{side}|{bi}"
        if key not in zones and z["usd"] >= BIG * n and len(z["venues"]) >= MIN_VENUES:
            zones[key] = {"side": side, "b": bi, "first": tnow, "max": z["usd"], "usd": z["usd"], "touch": 0, "kept_touch": 0, "status": "Holding",
                          "venues": sorted(z["venues"]), "spot": z["spot"], "perp": z["perp"], "exec": 0.0, "pulled": 0.0}
    for key, Z in list(zones.items()):
        side, bi = Z["side"], Z["b"]
        cur = buckets.get((side, bi))
        n = normal[side] or 1.0
        px_lo, px_hi = bi * step, (bi + 1) * step
        hit = touched(bi)
        beyond = (side == "bid" and mid < px_lo) or (side == "ask" and mid > px_hi)
        far = abs(((px_lo + px_hi) / 2) / mid - 1) > BAND
        prev = Z["usd"]
        if cur is None or cur["usd"] < KEEP * n or far:
            if far and not hit and not beyond:
                zones.pop(key); continue          # out of view: stop tracking, count nothing
            kind = "Broken" if beyond else ("Filled" if hit else "Pulled")
            gone = prev - (cur["usd"] if cur else 0.0)
            st["gone"].append((tnow, side, "exec" if hit or beyond else "pull", max(gone, 0.0)))
            if tnow - Z["first"] >= STAND_MIN * 60 or kind != "Pulled":
                st["events"].append({"t": tnow, "kind": kind, "side": side, "p": round((px_lo + px_hi) / 2, 8), "usd": round(prev),
                                     "stood": int((tnow - Z["first"]) / 60), "venues": len(Z["venues"])})
            zones.pop(key); continue
        usd = cur["usd"]
        drop = prev - usd
        if drop > 0.1 * prev:
            st["gone"].append((tnow, side, "exec" if hit else "pull", drop))
        if hit:
            Z["touch"] += 1
            if usd >= 0.8 * prev:
                Z["kept_touch"] += 1
        Z["max"] = max(Z["max"], usd)
        Z["usd"], Z["venues"], Z["spot"], Z["perp"] = usd, sorted(cur["venues"]), cur["spot"], cur["perp"]
        Z["status"] = "Absorbing" if hit else ("Thinning" if usd < 0.6 * Z["max"] else "Holding")
        Z["iceberg"] = Z["kept_touch"] >= 3

    # ---- heatmap frame (buckets within 2 %, both sides; grid levels already out)
    st["heat"].append([round(tnow), round(mid, 10), [[bi, round(z["usd"])] for (s_, bi), z in buckets.items()]])

    # ---- readings
    tot = lambda typ, side, lim: bal[typ].get((side, lim), 0.0)
    def imb(typ, lim):
        b_, a_ = tot(typ, "bid", lim), tot(typ, "ask", lim)
        return round((b_ - a_) / (b_ + a_) * 100) if b_ + a_ else None
    def imb_all(lim):
        b_ = tot("spot", "bid", lim) + tot("perp", "bid", lim); a_ = tot("spot", "ask", lim) + tot("perp", "ask", lim)
        return round((b_ - a_) / (b_ + a_) * 100) if b_ + a_ else None
    balance = {"b05": imb_all(0.5), "b1": imb_all(1), "b3": imb_all(3), "spot1": imb("spot", 1), "perp1": imb("perp", 1)}
    cost = {"buy100k": _walk(spot_asks, 1e5, mid, "buy"), "sell100k": _walk(spot_bids, 1e5, mid, "sell"),
            "buy1m": _walk(spot_asks, 1e6, mid, "buy"), "sell1m": _walk(spot_bids, 1e6, mid, "sell")}
    c100 = [x for x in (cost["buy100k"], cost["sell100k"]) if x is not None]
    if c100:
        st["cost24"].append(sum(c100) / len(c100))
    st["hist"].append([round(tnow), round(mid, 10), balance["b05"], balance["b1"], balance["b3"], balance["spot1"], balance["perp1"]])
    st["last"] = {"t": tnow, "mid": mid, "step": step, "normal": normal, "balance": balance, "cost": cost, "health": health, "grid_levels": grid_n,
                  "rng": rng}
    return st["last"]


# ------------------------------------------------------------------ reading out
def _lean(st, now_ts):
    out = {}
    for w in WINDOWS:
        rows = [g for g in st["gone"] if g[0] >= now_ts - w * 60 and g[3] > 0]
        r = {"n": len(rows)}
        for side in ("bid", "ask"):
            ex = sum(g[3] for g in rows if g[1] == side and g[2] == "exec")
            pu = sum(g[3] for g in rows if g[1] == side and g[2] == "pull")
            r[side] = {"exec_usd": round(ex), "pull_usd": round(pu), "exec_pct": round(100 * ex / (ex + pu)) if ex + pu else None,
                       "n": sum(1 for g in rows if g[1] == side)}
        if r["n"] < MIN_GONE or r["bid"]["exec_pct"] is None or r["ask"]["exec_pct"] is None:
            r["lean"] = "Too Few"
        else:
            gap = r["bid"]["exec_pct"] - r["ask"]["exec_pct"]
            r["gap"] = gap
            r["lean"] = "Buyers Real" if gap >= LEAN_PTS else "Sellers Real" if gap <= -LEAN_PTS else "Neutral"
        out[str(w)] = r
    ls = [out[str(w)]["lean"] for w in WINDOWS]
    if ls[0] == ls[1] == ls[2] and ls[0] in ("Buyers Real", "Sellers Real"):
        out["overall"], out["strength"] = ls[0], "Strong"
    elif "Too Few" in ls[:2]:
        out["overall"], out["strength"] = "Too Few", ""
    else:
        votes = [x for x in ls if x in ("Buyers Real", "Sellers Real")]
        out["overall"] = votes[0] if votes and all(v == votes[0] for v in votes) and len(votes) >= 2 else "Neutral"
        out["strength"] = "Mild" if out["overall"] != "Neutral" else ""
    return out


def _zone_rows(st, now_ts):
    L = st["last"]; mid = L["mid"]; step = L["step"]
    rows = []
    for Z in st["zones"].values():
        p_lo, p_hi = Z["b"] * step, (Z["b"] + 1) * step
        n = L["normal"][Z["side"]] or 1.0
        stood = (now_ts - Z["first"]) / 60
        rows.append({"side": "Buy" if Z["side"] == "bid" else "Sell", "lo": p_lo, "hi": p_hi, "usd": round(Z["usd"]), "x": round(Z["usd"] / n, 1),
                     "venues": len(Z["venues"]), "venue_list": Z["venues"], "stood_min": int(stood), "standing": stood >= STAND_MIN,
                     "status": Z["status"], "iceberg": bool(Z.get("iceberg")), "touches": Z["touch"],
                     "dist": round(((p_lo + p_hi) / 2 / mid - 1) * 100, 2), "spot_usd": round(Z["spot"]), "perp_usd": round(Z["perp"])})
    rows.sort(key=lambda r: abs(r["dist"]))
    return rows


def _verdict(st, zones, lean, now_ts):
    L = st["last"]; b = L["balance"]
    old = next((h for h in st["hist"] if h[0] >= now_ts - 31 * 60), None)
    chg = (b["b1"] - old[3]) if old and b["b1"] is not None and old[3] is not None else None
    sup = max((z for z in zones if z["side"] == "Buy" and z["standing"]), key=lambda z: z["usd"], default=None)
    res = max((z for z in zones if z["side"] == "Sell" and z["standing"]), key=lambda z: z["usd"], default=None)
    cnow = [x for x in (L["cost"]["buy100k"], L["cost"]["sell100k"]) if x is not None]
    liq = None
    if cnow and len(st["cost24"]) >= 30:
        med = statistics.median(st["cost24"]); c = sum(cnow) / len(cnow)
        liq = {"now_bps": round(c, 1), "usual_bps": round(med, 1), "label": "Deep" if c < 0.7 * med else "Thin" if c > 1.5 * med else "Normal"}
    ok = sum(1 for h in L["health"].values() if h["ok"]); tot = len(L["health"])
    bal_word = None if b["b1"] is None else ("More Bids" if b["b1"] >= 10 else "More Asks" if b["b1"] <= -10 else "Even")
    sp, pp = b["spot1"], b["perp1"]
    agree = None
    if sp is not None and pp is not None:
        agree = "Agree" if (sp >= 0) == (pp >= 0) or abs(sp - pp) < 15 else ("Perp Bids Only" if pp > sp else "Spot Bids Only")
    return {"balance": b["b1"], "balance_word": bal_word, "balance_chg30": chg, "support": sup, "resistance": res, "liquidity": liq,
            "lean": lean["overall"], "lean_strength": lean["strength"], "health": {"ok": ok, "total": tot}, "spot_perp": agree}


def _plain(v):
    """one-line meaning for the readings, in plain words"""
    out = []
    b = v.get("balance")
    if b is not None:
        out.append(f"Within 1% of price there is {abs(b)}% more {'buying' if b >= 0 else 'selling'} interest waiting." if abs(b) >= 10
                   else "Buy and sell orders near price are roughly even.")
    if v.get("spot_perp") == "Perp Bids Only":
        out.append("The extra bids are mostly on perps (leveraged); those are often pulled fast.")
    elif v.get("spot_perp") == "Spot Bids Only":
        out.append("Spot buyers are bidding more than perp traders: steadier support.")
    L = v.get("liquidity")
    if L and L["label"] != "Normal":
        out.append("The book is thinner than usual: moves can be faster." if L["label"] == "Thin" else "The book is deeper than usual: moves may be slower.")
    return out


def api_crypto(coin, coins_list):
    c = (coin or "BTC").upper()
    with _LOCK:
        st = S["coins"].get(c)
        if not st or not st["last"]:
            return {"market": "crypto", "sym": c, "err": "warming up - the first readings arrive after one or two passes (about 2 minutes)",
                    "overview": overview(coins_list)}
        now_ts = st["last"]["t"]
        zones = _zone_rows(st, now_ts)
        lean = _lean(st, now_ts)
        v = _verdict(st, zones, lean, now_ts)
        heat = list(st["heat"])
        hist = list(st["hist"])
        ev = sorted(st["events"], key=lambda e: -e["t"])[:30]
        L = st["last"]
    step = L["step"]
    return {"market": "crypto", "sym": c, "at": datetime.fromtimestamp(now_ts, IST).strftime("%Y-%m-%d %H:%M:%S"), "mid": L["mid"], "step": step,
            "verdict": v, "plain": _plain(v), "zones": zones, "lean": lean, "cost": L["cost"], "balance": L["balance"],
            "health": L["health"], "grid_levels": L["grid_levels"], "normal": L["normal"],
            "heat": {"step": step, "frames": heat}, "hist": hist,
            "events": [dict(e, at=datetime.fromtimestamp(e["t"], IST).strftime("%H:%M")) for e in ev],
            "overview": overview(coins_list),
            "rules": {"zone": f"a 0.1% price bucket with >= {BIG:g}x the normal resting size on its side, on {MIN_VENUES}+ exchanges, within {100*BAND:g}% of price; "
                              f"standing after {STAND_MIN} min; market-maker grids and broken feeds left out",
                      "lean": f"big-order size that left the book: executed if price traded into it that minute, else pulled; "
                              f"lean when bid and ask executed shares differ by {LEAN_PTS}+ points, needs {MIN_GONE}+ removals in a window",
                      "tested": "Untested - context only, logged for a test"}}


def overview(coins_list):
    rows = []
    with _LOCK:
        for c in coins_list:
            st = S["coins"].get(c)
            if not st or not st["last"]:
                continue
            L = st["last"]; now_ts = L["t"]
            zs = _zone_rows(st, now_ts)
            sup = next((z for z in zs if z["side"] == "Buy" and z["standing"]), None)
            res = next((z for z in zs if z["side"] == "Sell" and z["standing"]), None)
            lean = _lean(st, now_ts)
            ok = sum(1 for h in L["health"].values() if h["ok"])
            rows.append({"sym": c, "mid": L["mid"], "b1": L["balance"]["b1"], "sup": sup and sup["dist"], "sup_usd": sup and sup["usd"],
                         "res": res and res["dist"], "res_usd": res and res["usd"], "lean": lean["overall"], "ok": ok, "tot": len(L["health"]),
                         "cost": L["cost"]["buy100k"]})
    return rows


# ------------------------------------------------------------------ commodities and India: same page, from the existing engines
def api_commodity(key, _mod):
    W = _mod("bookwalls")
    try:
        W.tick()
    except Exception:
        pass
    k = (key or "GOLD").upper()
    w = W.walls(k)
    mid = w.get("price")
    zones = []
    for x in (w.get("walls") or [])[:20]:
        if mid is None:
            continue
        zones.append({"side": "Buy" if x["side"] == "buy" else "Sell", "lo": x["price"], "hi": x["price"], "usd": x["usd"], "x": x.get("x"),
                      "venues": x.get("n_ex"), "venue_list": x.get("exchanges"), "stood_min": x.get("age_min"), "standing": (x.get("age_min") or 0) >= STAND_MIN,
                      "status": {"growing": "Holding", "steady": "Holding", "shrinking": "Thinning"}.get(x.get("trend"), x.get("trend")),
                      "iceberg": False, "dist": x.get("dist_pct")})
    zones.sort(key=lambda z: abs(z["dist"] or 0))
    bal = None
    if mid:
        r = W.resting(k, mid * 0.99, mid * 1.01)
        if r and (r["bid_usd"] + r["ask_usd"]):
            bal = round((r["bid_usd"] - r["ask_usd"]) / (r["bid_usd"] + r["ask_usd"]) * 100)
    heat = W.heat(k, minutes=120)
    sup = max((z for z in zones if z["side"] == "Buy" and z["standing"]), key=lambda z: z["usd"], default=None)
    res = max((z for z in zones if z["side"] == "Sell" and z["standing"]), key=lambda z: z["usd"], default=None)
    v = {"balance": bal, "balance_word": None if bal is None else ("More Bids" if bal >= 10 else "More Asks" if bal <= -10 else "Even"),
         "support": sup, "resistance": res, "lean": "Not Available", "health": {"ok": len(w.get("exchanges") or []), "total": len(w.get("exchanges") or [])}}
    return {"market": "commodity", "sym": k, "at": w.get("at"), "mid": mid, "verdict": v, "plain": _plain(v), "zones": zones,
            "heat": {"cells": heat}, "note": "Global perp books (Hyperliquid, one thin venue). MCX gives only 5 price levels, so the Indian book is not shown here. "
                                             "Pulled vs executed needs a deeper book: not available for commodities yet.",
            "err": w.get("note") if not zones and not mid else None}


def api_india(sym, _mod):
    W = _mod("bigwalls")
    s = (sym or "NIFTY").upper()
    w = W.api(s)
    if w.get("err"):
        return {"market": "india", "sym": s, "err": w["err"]}
    px = w.get("price")
    zones = []
    for x in (w.get("below") or []) + (w.get("above") or []):
        zones.append({"side": "Buy" if x["side"] == "buy" else "Sell", "lo": x["price"], "hi": x["price"], "usd": None, "qty": x.get("qty_now"),
                      "x": x.get("x"), "venues": 1, "stood_min": x.get("age_min"), "standing": (x.get("age_min") or 0) >= STAND_MIN,
                      "status": {"growing": "Holding", "steady": "Holding", "shrinking": "Thinning"}.get(x.get("trend"), x.get("trend")),
                      "iceberg": False, "dist": x.get("dist_pct")})
    zones.sort(key=lambda z: abs(z["dist"] or 0))
    sup = max((z for z in zones if z["side"] == "Buy" and z["standing"]), key=lambda z: z.get("qty") or 0, default=None)
    res = max((z for z in zones if z["side"] == "Sell" and z["standing"]), key=lambda z: z.get("qty") or 0, default=None)
    ev = [{"at": p.get("at"), "kind": "Pulled", "side": "bid" if p["side"] == "buy" else "ask", "p": p["price"], "stood": p.get("stood_min")} for p in (w.get("pulled") or [])]
    v = {"balance": None, "support": sup, "resistance": res, "lean": "Not Available", "health": {"ok": 1, "total": 1}}
    return {"market": "india", "sym": s, "at": f"{w.get('day')} {w.get('as_of')}", "mid": px, "verdict": v, "plain": [], "zones": zones, "events": ev,
            "note": (w.get("note") or "") + " Source: Dhan futures book (200 levels Nifty, Bank Nifty). Pulled vs executed needs a finer depth stream: "
                    "15 min and 1 hour windows come later.", "rule": w.get("rule")}


def api(market="crypto", sym=None, coins_list=None, _mod=None):
    m = (market or "crypto").lower()
    try:
        if m == "commodity":
            return api_commodity(sym, _mod)
        if m == "india":
            return api_india(sym, _mod)
        return api_crypto(sym, coins_list or [])
    except Exception as e:
        return {"market": m, "sym": sym, "err": f"{type(e).__name__}: {e}"[:200]}


# ------------------------------------------------------------------ log for the later test (one line per coin per pass, events)
def log_pass(coins_list):
    try:
        os.makedirs(OUT, exist_ok=True)
        now = datetime.now(IST)
        path = os.path.join(OUT, f"pass_{now:%Y-%m-%d}.jsonl")
        with _LOCK, open(path, "a") as f:
            for c in coins_list:
                st = S["coins"].get(c)
                if not st or not st["last"] or time.time() - st["last"]["t"] > 300:
                    continue
                lean = _lean(st, st["last"]["t"])
                f.write(json.dumps({"t": round(st["last"]["t"]), "c": c, "mid": st["last"]["mid"], "bal": st["last"]["balance"],
                                    "lean": {w: lean[str(w)].get("gap") for w in WINDOWS}, "lean_word": lean["overall"],
                                    "cost": st["last"]["cost"], "zones": len(st["zones"])}) + "\n")
    except Exception as e:
        S["err"] = "log: " + str(e)[:120]
