"""
EXCHANGE ORDER BOOKS - the biggest resting limit orders across exchanges (2026-11-13, Nikhil: "Can we get all exchange (atleast top 10)
limit order info also on our dashboard .. get in research tab"; chose: top 20 + Gold, spot and perp shown apart, +/-3 % every 60 s).

Every 60 s, for each coin of the EMA PB universe (top 20 by market cap + Gold as PAXG), the public REST order book of:
  Spot (11): Binance, OKX, Bybit, Coinbase (USD), Kraken (USD), Bitget, KuCoin, Gate, HTX, MEXC, Crypto.com
  Perp (6):  Binance USD-M, Bybit linear, OKX swap, Bitget USDT-futures, Gate USDT futures, Hyperliquid (bucketed at 3 significant figures:
            counted in the totals and the ladder, left out of the single-wall lists)
Contract sizes are turned into coins (OKX ctVal, Gate quanto multiplier). Only levels within +/-3 % of the mid are kept.

Output per coin: the biggest single levels (walls) per side for spot and for perp, cross-exchange clusters (0.1 % buckets), a depth ladder
(0.25 % buckets), bid / ask dollars within 1 % and 3 %, each venue's status and depth reach, and wall changes (new / grew / shrank /
pulled) with the time each wall was first seen. A wall that disappears while price never reached it is "pulled".

Read-only public data. Nothing here places an order. Not financial advice.
"""
from __future__ import annotations

import json
import math
import os
import threading
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
OUT = os.path.join(ROOT, "data_store", "livedesk", "xbooks")
EPB_STATE = os.path.join(ROOT, "data_store", "livedesk", "emapb", "state.json")
IST = timezone(timedelta(hours=5, minutes=30))
EVERY = 60
BAND = 0.03                       # +/- 3 % of mid
TOP_N = 12                        # walls listed per side and market type
FALLBACK = ["BTC", "ETH", "XRP", "BNB", "SOL", "TRX", "HYPE", "ZEC", "DOGE", "XMR", "LINK", "ADA", "XLM", "BCH", "NEAR", "LTC",
            "AVAX", "UNI", "CC", "SUI", "GOLD"]
DEEP = {"BTC", "ETH", "SOL"}      # Binance spot limit 5000 for these (weight 250), 1000 for the rest (weight 50)
UA = {"User-Agent": "Mozilla/5.0 (MarketPulse paper desk)", "Accept": "application/json"}
S: dict = globals().get("S") or {"t": 0.0, "busy": False, "err": None, "at": None, "coins": {}, "venues": {}, "meta": {}, "seen": {}, "changes": {}}
_LOCK = threading.Lock()


def _get(url, timeout=8, data=None):
    req = urllib.request.Request(url, headers=dict(UA, **({"Content-Type": "application/json"} if data else {})),
                                 data=json.dumps(data).encode() if data else None)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode())


def _lv(rows, i=0, j=1):
    out = []
    for r in rows or []:
        try:
            out.append((float(r[i]), float(r[j])))
        except Exception:
            continue
    return out


# ------------------------------------------------------------------ venues: base coin -> (bids, asks) as [(price, coins)]
def _base(c):
    return "PAXG" if c == "GOLD" else c


def sp_binance(c):
    j = _get(f"https://api.binance.com/api/v3/depth?symbol={_base(c)}USDT&limit={5000 if c in DEEP else 1000}")
    return _lv(j["bids"]), _lv(j["asks"])


def sp_okx(c):
    d = _get(f"https://www.okx.com/api/v5/market/books-full?instId={_base(c)}-USDT&sz=5000")["data"][0]
    return _lv(d["bids"]), _lv(d["asks"])


def sp_bybit(c):
    d = _get(f"https://api.bybit.com/v5/market/orderbook?category=spot&symbol={_base(c)}USDT&limit=200")["result"]
    return _lv(d.get("b")), _lv(d.get("a"))


def sp_coinbase(c):
    j = _get(f"https://api.exchange.coinbase.com/products/{_base(c)}-USD/book?level=2", timeout=12)
    return _lv(j["bids"]), _lv(j["asks"])


def sp_kraken(c):
    b = {"BTC": "XBT", "DOGE": "XDG"}.get(_base(c), _base(c))
    j = _get(f"https://api.kraken.com/0/public/Depth?pair={b}USD&count=500")
    if j.get("error"):
        raise ValueError(str(j["error"])[:80])
    d = next(iter(j["result"].values()))
    return _lv(d["bids"]), _lv(d["asks"])


def sp_bitget(c):
    d = _get(f"https://api.bitget.com/api/v2/spot/market/orderbook?symbol={_base(c)}USDT&type=step0&limit=150")["data"]
    return _lv(d["bids"]), _lv(d["asks"])


def sp_kucoin(c):
    d = _get(f"https://api.kucoin.com/api/v1/market/orderbook/level2_100?symbol={_base(c)}-USDT")["data"]
    return _lv(d["bids"]), _lv(d["asks"])


def sp_gate(c):
    j = _get(f"https://api.gateio.ws/api/v4/spot/order_book?currency_pair={_base(c)}_USDT&limit=1000")
    return _lv(j["bids"]), _lv(j["asks"])


def sp_htx(c):
    j = _get(f"https://api.huobi.pro/market/depth?symbol={_base(c).lower()}usdt&type=step0")
    if j.get("status") != "ok":
        raise ValueError(str(j.get("err-msg") or j)[:80])
    return _lv(j["tick"]["bids"]), _lv(j["tick"]["asks"])


def sp_mexc(c):
    j = _get(f"https://api.mexc.com/api/v3/depth?symbol={_base(c)}USDT&limit=5000")
    return _lv(j["bids"]), _lv(j["asks"])


def sp_cryptocom(c):
    d = _get(f"https://api.crypto.com/exchange/v1/public/get-book?instrument_name={_base(c)}_USDT&depth=150")["result"]["data"][0]
    return _lv(d["bids"]), _lv(d["asks"])


def pp_binance(c):
    j = _get(f"https://fapi.binance.com/fapi/v1/depth?symbol={_base(c)}USDT&limit=1000")
    return _lv(j["bids"]), _lv(j["asks"])


def pp_bybit(c):
    d = _get(f"https://api.bybit.com/v5/market/orderbook?category=linear&symbol={_base(c)}USDT&limit=500")["result"]
    return _lv(d.get("b")), _lv(d.get("a"))


def _okx_ct():
    m = S["meta"].get("okx_ct")
    if not m or time.time() - m[0] > 86400:
        rows = _get("https://www.okx.com/api/v5/public/instruments?instType=SWAP", timeout=12)["data"]
        S["meta"]["okx_ct"] = (time.time(), {r["instId"]: float(r["ctVal"]) for r in rows if r.get("ctValCcy") and r["instId"].endswith("-USDT-SWAP")})
    return S["meta"]["okx_ct"][1]


def pp_okx(c):
    inst = f"{_base(c)}-USDT-SWAP"
    cv = _okx_ct().get(inst)
    if not cv:
        raise ValueError("not listed")
    d = _get(f"https://www.okx.com/api/v5/market/books-full?instId={inst}&sz=5000")["data"][0]
    return [(p, q * cv) for p, q in _lv(d["bids"])], [(p, q * cv) for p, q in _lv(d["asks"])]


def pp_bitget(c):
    d = _get(f"https://api.bitget.com/api/v2/mix/market/merge-depth?symbol={_base(c)}USDT&productType=usdt-futures&limit=max")["data"]
    return _lv(d["bids"]), _lv(d["asks"])


def _gate_qm():
    m = S["meta"].get("gate_qm")
    if not m or time.time() - m[0] > 86400:
        rows = _get("https://api.gateio.ws/api/v4/futures/usdt/contracts", timeout=12)
        S["meta"]["gate_qm"] = (time.time(), {r["name"]: float(r["quanto_multiplier"]) for r in rows})
    return S["meta"]["gate_qm"][1]


def pp_gate(c):
    name = f"{_base(c)}_USDT"
    qm = _gate_qm().get(name)
    if not qm:
        raise ValueError("not listed")
    j = _get(f"https://api.gateio.ws/api/v4/futures/usdt/order_book?contract={name}&limit=300")
    f = lambda rows: [(float(r["p"]), float(r["s"]) * qm) for r in rows or []]
    return f(j.get("bids")), f(j.get("asks"))


def pp_hyperliquid(c):
    j = _get("https://api.hyperliquid.xyz/info", data={"type": "l2Book", "coin": _base(c), "nSigFigs": 3})
    if not j or not j.get("levels"):
        raise ValueError("not listed")
    f = lambda rows: [(float(r["px"]), float(r["sz"])) for r in rows]
    return f(j["levels"][0]), f(j["levels"][1])


VENUES = [  # key, label, market type, function   (2026-12-06, Nikhil: "Remove those 3 exchanges": OKX spot, OKX perp, Hyperliquid perp - unreachable from here)
    ("binance", "Binance", "spot", sp_binance), ("bybit", "Bybit", "spot", sp_bybit),
    ("coinbase", "Coinbase", "spot", sp_coinbase), ("kraken", "Kraken", "spot", sp_kraken), ("bitget", "Bitget", "spot", sp_bitget),
    ("kucoin", "KuCoin", "spot", sp_kucoin), ("gate", "Gate", "spot", sp_gate), ("htx", "HTX", "spot", sp_htx), ("mexc", "MEXC", "spot", sp_mexc),
    ("cryptocom", "Crypto.com", "spot", sp_cryptocom),
    ("binance_p", "Binance", "perp", pp_binance), ("bybit_p", "Bybit", "perp", pp_bybit),
    ("bitget_p", "Bitget", "perp", pp_bitget), ("gate_p", "Gate", "perp", pp_gate),
]
BUCKETED = {"hyperliquid_p"}      # 3 significant figures: each level is a price bucket, not one order


def _ob():
    """app/obzones.py (2026-12-06 Order Book revamp), reloaded when its file changes."""
    import importlib, sys
    m = sys.modules.get("obzones")
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "obzones.py")
    mt = os.path.getmtime(path)
    if m is None:
        m = importlib.import_module("obzones"); m.__mt = mt
    elif getattr(m, "__mt", None) != mt:
        m = importlib.reload(m); m.__mt = mt
    return m


def _old_coins():
    try:
        u = (json.load(open(EPB_STATE)).get("universe") or {}).get("list") or []
        out = [k for k, _ in u]
        if len(out) >= 10:
            return out
    except Exception:
        pass
    return list(FALLBACK)


def coins():
    """2026-12-06: top 50 coins by market cap (no stablecoins / wrapped coins) + Gold, from app/obzones.py; the old top-20 list if that fails."""
    old = _old_coins()
    try:
        out = _ob().universe(old)
        if len(out) >= 20:
            return out
    except Exception:
        pass
    return old


# ------------------------------------------------------------------ one venue over every coin (sequential, gentle on rate limits)
def _venue_pass(v, cl):
    key, lab, typ, fn = v
    res, errs = {}, {}
    t0 = time.time()
    off = S["meta"].setdefault("off", {})
    if off.get(key, 0) > time.time():               # unreachable earlier (e.g. blocked in this region): retry every 10 min
        return key, res, {c: "unreachable - retry in a few minutes" for c in cl}, 0.0
    hard = 0
    for c in cl:
        if hard >= 2:                                 # two network failures in a row: skip the rest this pass, back off 10 min
            errs[c] = "unreachable - retry in a few minutes"
            continue
        try:
            b, a = fn(c)
            hard = 0
            if b and a:
                res[c] = (b, a)
            else:
                errs[c] = "not listed"
        except (KeyError, IndexError, TypeError):
            errs[c] = "not listed"
        except Exception as e:
            msg = str(e)
            if any(x in msg for x in ("timed out", "URLError", "Connection", "Name or service", "nodename", "SSL", "403", "451")) or isinstance(e, (TimeoutError, OSError)) and "HTTP Error 4" not in msg:
                hard += 1
                if hard >= 2:
                    off[key] = time.time() + 600
            else:
                hard = 0
            errs[c] = "not listed" if any(x in msg for x in ("400", "404", "not listed", "Invalid symbol", "invalid", "51001")) else f"{type(e).__name__}: {msg}"[:90]
        time.sleep(0.15)
    return key, res, errs, round(time.time() - t0, 1)


def _mid(books):
    for k in ("binance_p", "binance", "bybit_p", "bybit", "okx", "coinbase"):
        if k in books:
            b, a = books[k]
            bb, aa = max(p for p, _ in b), min(p for p, _ in a)
            if 0 < bb < aa * 1.01:
                return (bb + aa) / 2
    for b, a in books.values():
        return (max(p for p, _ in b) + min(p for p, _ in a)) / 2
    return None


def _coin(c, books, now_s):
    mid = _mid(books)
    if not mid:
        return None
    lo, hi = mid * (1 - BAND), mid * (1 + BAND)
    levels = {"spot": {"bid": [], "ask": []}, "perp": {"bid": [], "ask": []}}
    venues = {}
    for k, (b, a) in books.items():
        typ = "perp" if k.endswith("_p") else "spot"
        vb = [(p, q) for p, q in b if lo <= p <= mid]
        va = [(p, q) for p, q in a if mid <= p <= hi]
        reach_b = (min(p for p, _ in b) / mid - 1) * 100 if b else None
        reach_a = (max(p for p, _ in a) / mid - 1) * 100 if a else None
        venues[k] = {"bid_usd": round(sum(p * q for p, q in vb)), "ask_usd": round(sum(p * q for p, q in va)),
                     "reach_bid": round(reach_b, 2) if reach_b is not None else None, "reach_ask": round(reach_a, 2) if reach_a is not None else None,
                     "levels": len(b) + len(a)}
        for side, rows in (("bid", vb), ("ask", va)):
            for p, q in rows:
                levels[typ][side].append({"v": k, "p": p, "q": q, "usd": p * q, "d": (p / mid - 1) * 100})
    out = {"coin": c, "mid": mid, "at": now_s, "venues": venues}
    for typ in ("spot", "perp"):
        for side in ("bid", "ask"):
            rows = sorted((r for r in levels[typ][side] if r["v"] not in BUCKETED), key=lambda x: -x["usd"])[:TOP_N]   # zones are not single walls
            out[f"{typ}_{side}"] = [{"v": r["v"], "p": r["p"], "q": round(r["q"], 6), "usd": round(r["usd"]), "d": round(r["d"], 3),
                                     "bucket": r["v"] in BUCKETED} for r in rows]
        # cross-exchange clusters: 0.1 % price buckets, every venue summed
        cl = {}
        for side in ("bid", "ask"):
            for r in levels[typ][side]:
                if r["v"] in BUCKETED:
                    continue
                k = round(r["d"] / 0.1)
                z = cl.setdefault((side, k), {"usd": 0.0, "v": set()})
                z["usd"] += r["usd"]; z["v"].add(r["v"])
        for side in ("bid", "ask"):
            zz = sorted(((k, z) for (s_, k), z in cl.items() if s_ == side), key=lambda x: -x[1]["usd"])[:8]
            out[f"{typ}_{side}_clusters"] = [{"d": round(k * 0.1, 2), "p": round(mid * (1 + k * 0.001), 6), "usd": round(z["usd"]), "venues": sorted(z["v"])} for k, z in zz]
        # ladder: 0.25 % buckets from -3 % to +3 %
        lad = {}
        for side in ("bid", "ask"):
            for r in levels[typ][side]:
                k = max(-12, min(11, int(math.floor(r["d"] / 0.25))))
                lad[k] = lad.get(k, 0.0) + r["usd"]
        out[f"{typ}_ladder"] = [{"k": k, "from": round(k * 0.25, 2), "usd": round(lad.get(k, 0.0))} for k in range(-12, 12)]
    tot = lambda typ, side, lim: round(sum(r["usd"] for r in levels[typ][side] if abs(r["d"]) <= lim))
    out["sum"] = {typ: {"bid1": tot(typ, "bid", 1), "ask1": tot(typ, "ask", 1), "bid3": tot(typ, "bid", 3), "ask3": tot(typ, "ask", 3)} for typ in ("spot", "perp")}
    for typ in ("spot", "perp"):
        s_ = out["sum"][typ]
        s_["imb1"] = round((s_["bid1"] - s_["ask1"]) / (s_["bid1"] + s_["ask1"]) * 100) if (s_["bid1"] + s_["ask1"]) else None
        s_["imb3"] = round((s_["bid3"] - s_["ask3"]) / (s_["bid3"] + s_["ask3"]) * 100) if (s_["bid3"] + s_["ask3"]) else None
    return out


def _track(c, cur, prev_mid, books, now_s):
    """Wall life: first seen, size now vs first / max; changes against the last pass."""
    seen = S["seen"].setdefault(c, {})
    ch = S["changes"].setdefault(c, [])
    now_keys = set()
    for typ in ("spot", "perp"):
        for side in ("bid", "ask"):
            top = max([w["usd"] for w in cur[f"{typ}_{side}"]] or [0])
            big = lambda u, t=top: u >= max(50_000, 0.3 * t)          # only walls near the top size raise change events
            for w in cur[f"{typ}_{side}"]:
                if w["bucket"]:
                    continue
                k = f"{w['v']}|{side}|{w['p']}"
                now_keys.add(k)
                z = seen.get(k)
                if z is None:
                    z = seen[k] = {"first": now_s, "usd0": w["usd"], "max": w["usd"], "last_usd": w["usd"], "typ": typ, "listed": True, "big": big(w["usd"])}
                    if prev_mid is not None and big(w["usd"]):
                        ch.append({"t": now_s, "kind": "new", "v": w["v"], "side": side, "p": w["p"], "usd": w["usd"], "d": w["d"]})
                else:
                    if w["usd"] >= 1.25 * z["last_usd"] and big(w["usd"]):
                        ch.append({"t": now_s, "kind": "grew", "v": w["v"], "side": side, "p": w["p"], "usd": w["usd"], "was": z["last_usd"], "d": w["d"]})
                    elif w["usd"] <= 0.75 * z["last_usd"] and big(z["last_usd"]):
                        ch.append({"t": now_s, "kind": "shrank", "v": w["v"], "side": side, "p": w["p"], "usd": w["usd"], "was": z["last_usd"], "d": w["d"]})
                    z["max"] = max(z["max"], w["usd"]); z["last_usd"] = w["usd"]; z["listed"] = True; z["big"] = big(w["usd"])
                w["since"] = z["first"]; w["usd0"] = z["usd0"]
    lo_hi = (min(prev_mid, cur["mid"]), max(prev_mid, cur["mid"])) if prev_mid else None
    for k, z in list(seen.items()):
        if k in now_keys or not z.get("listed"):
            continue
        v, side, p = k.split("|"); p = float(p)
        z["listed"] = False
        if v not in books or not z.get("big"):
            continue                               # venue failed this pass - say nothing
        b, a = books[v]
        still = any(abs(pp - p) < 1e-12 for pp, _ in (b if side == "bid" else a))
        crossed = lo_hi is not None and lo_hi[0] <= p <= lo_hi[1]
        if not still and not crossed:
            ch.append({"t": now_s, "kind": "pulled", "v": v, "side": side, "p": p, "usd": z["last_usd"], "d": round((p / cur["mid"] - 1) * 100, 3)})
        elif crossed:
            ch.append({"t": now_s, "kind": "traded", "v": v, "side": side, "p": p, "usd": z["last_usd"], "d": round((p / cur["mid"] - 1) * 100, 3)})
    for k in [k for k, z in seen.items() if not z.get("listed") and k not in now_keys][:-200]:
        seen.pop(k, None)
    S["changes"][c] = ch[-80:]
    return [x for x in ch if x["t"] == now_s]


def run_pass():
    allc = coins()
    S["n"] = S.get("n", 0) + 1                    # 2026-12-06: coins 21-50 every other pass (rate limits); top 20 + Gold every pass
    cl = [c for i, c in enumerate(allc) if i < 20 or c == "GOLD" or S["n"] % 2 == 0]
    now = datetime.now(IST); now_s = now.strftime("%Y-%m-%d %H:%M:%S")
    try:
        OB = _ob(); rng = OB.ranges(cl)              # last ~2 minutes' high / low per coin: tells executed from pulled
    except Exception as e:
        OB, rng = None, {}; S["ob_err"] = f"{type(e).__name__}: {e}"[:160]
    with ThreadPoolExecutor(max_workers=len(VENUES)) as ex:
        res = list(ex.map(lambda v: _venue_pass(v, cl), VENUES))
    per = {c: {} for c in cl}
    vstat = {}
    for key, ok, errs, secs in res:
        for c, bk in ok.items():
            per[c][key] = bk
        lab, typ = next((v[1], v[2]) for v in VENUES if v[0] == key)
        real = {c: e for c, e in errs.items() if e != "not listed"}
        vstat[key] = {"label": lab, "type": typ, "ok": len(ok), "not_listed": sum(1 for e in errs.values() if e == "not listed"),
                      "errors": len(real), "err": next(iter(real.values()), None), "secs": secs, "bucketed": key in BUCKETED}
    new_changes = []
    for c in cl:
        prev = S["coins"].get(c)
        cur = _coin(c, per[c], now_s)
        if not cur:
            continue
        nc = _track(c, cur, prev["mid"] if prev else None, per[c], now_s)
        if OB is not None:                           # 2026-12-06: order book zones engine (app/obzones.py)
            try:
                OB.feed(c, per[c], {v[0]: v[1] + (" Perp" if v[2] == "perp" else "") for v in VENUES}, now.timestamp(), rng.get(c))
            except Exception as e:
                S["ob_err"] = f"{c}: {type(e).__name__}: {e}"[:160]
        cur["changes"] = S["changes"].get(c, [])[-40:][::-1]
        S["coins"][c] = cur
        new_changes += [dict(x, coin=c) for x in nc]
    S["venues"] = vstat
    S["at"] = now_s
    if OB is not None:
        OB.log_pass(cl)
    try:
        os.makedirs(OUT, exist_ok=True)
        if new_changes:
            with open(os.path.join(OUT, f"changes_{now:%Y-%m-%d}.jsonl"), "a") as f:
                for x in new_changes:
                    f.write(json.dumps(x) + "\n")
        if now.minute % 5 == 0 or not os.path.exists(os.path.join(OUT, "latest.json")):
            tmp = os.path.join(OUT, "latest.json.tmp")
            json.dump({"at": now_s, "venues": vstat, "coins": {c: {k: v for k, v in d.items() if k != "changes"} for c, d in S["coins"].items()}}, open(tmp, "w"))
            os.replace(tmp, os.path.join(OUT, "latest.json"))
    except Exception as e:
        S["err"] = "save: " + str(e)[:120]


def _work():
    try:
        run_pass(); S["err"] = None
    except Exception as e:
        S["err"] = f"{type(e).__name__}: {e}"[:200]
    finally:
        S["busy"] = False


def tick(force=False):
    """From the regime board loop: a background pass at most every 60 s."""
    if S["busy"] or (not force and time.time() - S["t"] < EVERY):
        return False
    S["t"], S["busy"] = time.time(), True
    threading.Thread(target=_work, name="xbooks", daemon=True).start()
    return True


def api(coin=None):
    tick()
    cl = coins()
    c = (coin or "BTC").upper()
    if c not in S["coins"] and S["coins"]:
        c = next(iter(S["coins"]))
    summ = []
    for k in cl:
        d = S["coins"].get(k)
        if not d:
            continue
        sb = (d["spot_bid"] or [{}])[0]; sa = (d["spot_ask"] or [{}])[0]
        summ.append({"coin": k, "mid": d["mid"], "imb1": d["sum"]["spot"]["imb1"], "imb3": d["sum"]["spot"]["imb3"], "pimb1": d["sum"]["perp"]["imb1"],
                     "bid_wall": {"p": sb.get("p"), "usd": sb.get("usd"), "v": sb.get("v"), "d": sb.get("d")},
                     "ask_wall": {"p": sa.get("p"), "usd": sa.get("usd"), "v": sa.get("v"), "d": sa.get("d")}})
    return {"at": S["at"], "busy": S["busy"], "err": S["err"], "ob_err": S.get("ob_err"), "every": EVERY, "band_pct": BAND * 100, "coins": cl, "summary": summ,
            "venues": S["venues"], "coin": c, "data": S["coins"].get(c),
            "labels": {k: lab for k, lab, _, _ in VENUES}, "types": {k: t for k, _, t, _ in VENUES}}
