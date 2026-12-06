"""Whales vs Crowd - top 20 Binance USDT-M crypto perps (2026-11-22, Nikhil: "new section to observe top 20 coins").

For each coin, from Binance's public futures data (no key, research only):
  whale long %  = top traders' long share by POSITION size   (/futures/data/topLongShortPositionRatio, 4h)
  crowd long %  = all accounts' long share                    (/futures/data/globalLongShortAccountRatio, 4h)
  D             = 30-day z of log(top-trader L/S) minus 30-day z of log(crowd L/S)   - the X581 measure
  signal        = X581's rule on the last two CLOSED 4h readings: D crosses above +1.5 -> long, below -1.5 -> short
plus funding (premiumIndex), 24h price change (ticker) and 24h open-interest change (openInterestHist 1h).
Top 20 = highest 24h quote volume among TRADING USDT perpetuals whose underlying is a coin (no stocks, metals or indexes).
Observation only. X581 passed its backtest on SOL only (BTC, ETH failed; other coins untested). Not advice.
Cached 10 minutes; one refresh = about 62 small requests via curl with a hard time limit (same as app/derivhist.py)."""
from __future__ import annotations

import json
import math
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor

B = "https://fapi.binance.com"
TTL = 600
STABLE = {"USDCUSDT", "FDUSDUSDT", "BUSDUSDT", "TUSDUSDT", "USDPUSDT", "DAIUSDT", "USDEUSDT", "EURUSDT", "XUSDUSDT"}
X581 = {"SOL": "Provisional · forward test running", "BTC": "Failed backtest", "ETH": "Failed backtest"}
_C = globals().get("_C") or {"t": 0.0, "v": None, "info_t": 0.0, "coins": None, "busy": False}
_L = threading.Lock()


def _get(path, **q):
    u = B + path + ("?" + "&".join(f"{k}={v}" for k, v in q.items()) if q else "")
    err = None
    for _ in range(2):
        try:
            r = subprocess.run(["curl", "-sS", "--max-time", "20", "-H", "User-Agent: market-pulse-research", u], capture_output=True, timeout=25)
            if r.returncode == 0 and r.stdout:
                return json.loads(r.stdout.decode())
            err = RuntimeError((r.stderr or b"").decode()[:160] or f"curl exit {r.returncode}")
        except Exception as e:
            err = e
        time.sleep(0.5)
    raise err or RuntimeError("no data")


def _coins():
    if _C["coins"] and time.time() - _C["info_t"] < 6 * 3600:
        return _C["coins"]
    info = _get("/fapi/v1/exchangeInfo")
    ok = {s["symbol"] for s in info.get("symbols", [])
          if s.get("contractType") == "PERPETUAL" and s.get("quoteAsset") == "USDT" and s.get("status") == "TRADING"
          and (s.get("underlyingType") in (None, "COIN")) and s["symbol"] not in STABLE}
    _C["coins"], _C["info_t"] = ok, time.time()
    return ok


def _z(xs, n=180):
    w = xs[-n:]
    if len(w) < 30:
        return None
    m = sum(w) / len(w); sd = math.sqrt(sum((x - m) ** 2 for x in w) / (len(w) - 1))
    return None if sd == 0 else (w[-1] - m) / sd


def _zseries(xs, n=180):
    return [_z(xs[: i + 1], n) for i in range(len(xs))]


def _one(sym, tick, fund):
    top = _get("/futures/data/topLongShortPositionRatio", symbol=sym, period="4h", limit=200)
    crowd = _get("/futures/data/globalLongShortAccountRatio", symbol=sym, period="4h", limit=200)
    oi = _get("/futures/data/openInterestHist", symbol=sym, period="1h", limit=25)
    now_ms = time.time() * 1000
    # closed 4h readings only, matched by timestamp
    tmap = {int(x["timestamp"]): x for x in top if int(x["timestamp"]) + 4 * 3600_000 <= now_ms + 60_000}
    cmap = {int(x["timestamp"]): x for x in crowd if int(x["timestamp"]) + 4 * 3600_000 <= now_ms + 60_000}
    ts = sorted(set(tmap) & set(cmap))
    lt = [math.log(float(tmap[t]["longShortRatio"])) for t in ts if float(tmap[t]["longShortRatio"]) > 0 and float(cmap[t]["longShortRatio"]) > 0]
    lc = [math.log(float(cmap[t]["longShortRatio"])) for t in ts if float(tmap[t]["longShortRatio"]) > 0 and float(cmap[t]["longShortRatio"]) > 0]
    zt, zc = _zseries(lt), _zseries(lc)
    D = [a - b if a is not None and b is not None else None for a, b in zip(zt, zc)]
    d1 = D[-1] if D else None; d2 = D[-2] if len(D) > 1 else None
    sig = "none"
    if d1 is not None and d2 is not None:
        if d1 > 1.5 and d2 <= 1.5: sig = "long"
        elif d1 < -1.5 and d2 >= -1.5: sig = "short"
        elif d1 > 1.5: sig = "long_zone"
        elif d1 < -1.5: sig = "short_zone"
    last_t = tmap[ts[-1]] if ts else {}; last_c = cmap[ts[-1]] if ts else {}
    oi_chg = None
    try:
        a, b = float(oi[0]["sumOpenInterestValue"]), float(oi[-1]["sumOpenInterestValue"])
        oi_chg = (b / a - 1) * 100 if a else None
    except Exception:
        pass
    coin = sym[:-4]
    return {"sym": sym, "coin": coin, "price": float(tick.get("lastPrice") or 0), "chg24": float(tick.get("priceChangePercent") or 0),
            "vol24": float(tick.get("quoteVolume") or 0), "funding": fund,
            "whale_long": round(float(last_t.get("longAccount") or 0) * 100, 1) if last_t else None,
            "crowd_long": round(float(last_c.get("longAccount") or 0) * 100, 1) if last_c else None,
            "D": None if d1 is None else round(d1, 2), "D_prev": None if d2 is None else round(d2, 2),
            "D_hist": [None if x is None else round(x, 2) for x in D[-18:]],      # last 3 days of 4h readings
            "signal": sig, "oi_chg24": None if oi_chg is None else round(oi_chg, 1),
            "as_of": time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime(ts[-1] / 1000 + 4 * 3600)) if ts else None,
            "x581": X581.get(coin, "Not tested yet")}


def build() -> dict:
    t0 = time.time()
    coins = _coins()
    tick = {x["symbol"]: x for x in _get("/fapi/v1/ticker/24hr") if x.get("symbol") in coins}
    fund = {x["symbol"]: round(float(x.get("lastFundingRate") or 0) * 100, 4) for x in _get("/fapi/v1/premiumIndex") if x.get("symbol") in coins}
    top20 = sorted(tick, key=lambda s: -float(tick[s].get("quoteVolume") or 0))[:20]
    rows, errs = [], []
    with ThreadPoolExecutor(max_workers=6) as ex:
        futs = {s: ex.submit(_one, s, tick[s], fund.get(s)) for s in top20}
        for s, f in futs.items():
            try:
                rows.append(f.result(timeout=90))
            except Exception as e:
                errs.append(f"{s}: {type(e).__name__}: {e}"[:160])
    rows.sort(key=lambda r: -(r["vol24"] or 0))
    for i, r in enumerate(rows):
        r["rank"] = i + 1
    return {"ok": True, "at": time.strftime("%Y-%m-%d %H:%M:%S"), "secs": round(time.time() - t0, 1), "rows": rows, "errors": errs,
            "how": "Binance public futures data, 4h readings, closed only. D = 30-day z of log(top-trader position L/S) minus 30-day z of log(all-account L/S). Signal = X581 rule (cross of +/-1.5). Observation only, not advice."}


def api() -> dict:
    with _L:
        fresh = _C["v"] is not None and time.time() - _C["t"] < TTL
        if fresh or _C["busy"]:
            v = _C["v"] or {"ok": False, "busy": True, "error": "first load running - about 20 seconds"}
            return {**v, "busy": _C["busy"]}
        _C["busy"] = True
    try:
        v = build()
        with _L:
            _C["v"], _C["t"] = v, time.time()
        return v
    except Exception as e:
        return {"ok": False, "error": f"{type(e).__name__}: {e}"[:200], **({"stale": _C["v"]} if _C["v"] else {})}
    finally:
        _C["busy"] = False
