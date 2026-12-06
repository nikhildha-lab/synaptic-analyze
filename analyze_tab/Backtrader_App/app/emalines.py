"""EMA 20 / 50 / 200 lines for the order-flow chart (2026-11-15, Nikhil: "20, 50 and 200 EMA lines like VWAP on orderflow chart").

The chart only holds today's footprint bars, too few for a 200 EMA, so each line is worked out on a longer close history at
the chart's own timeframe, then the chart bars' live closes are laid on top (the forming bar moves with the price):
  crypto -> Binance USD-M klines (same symbols as the CVD source), metals -> Binance XAUUSDT / XAGUSDT klines (2026-11-16; Hyperliquid 'xyz' for the rest),
  Nifty / Bank Nifty -> the Dhan order-flow engine's stored 1-min futures bars (about 20 sessions).
EMA = classic exponential average seeded with the simple average of the first N closes (as TA-Lib / TradingView).
A line is only sent once it has N closes behind it (no half-warmed values). Each bar gets e20 / e50 / e200 (or nothing).
History is cached (crypto / metals 60 s, Nifty 5 min); the live close of each chart bar is applied every refresh."""
from __future__ import annotations

import json
import time
import urllib.request
from datetime import datetime, timedelta, timezone

PERIODS = (20, 50, 200)
_C: dict = {}
HL = {"GOLD": "xyz:GOLD", "SILVER": "xyz:SILVER", "COPPER": "xyz:COPPER", "CRUDE": "xyz:CL", "NATGAS": "xyz:NATGAS",
      "ALUMINUM": "xyz:ALUMINIUM", "BRENT": "xyz:BRENTOIL"}
IV = {15: "15m", 30: "30m", 240: "4h"}
BN_METAL = {"GOLD": "XAUUSDT", "SILVER": "XAGUSDT", "COPPER": "COPPERUSDT", "CRUDE": "CLUSDT", "NATGAS": "NATGASUSDT"}


def _req(url, body=None, timeout=8):
    r = urllib.request.Request(url, data=json.dumps(body).encode() if body is not None else None,
                               headers={"Content-Type": "application/json", "User-Agent": "Mozilla/5.0"})
    return json.loads(urllib.request.urlopen(r, timeout=timeout).read())


def _key(ts_ms: int):
    t = datetime.fromtimestamp(int(ts_ms) / 1000, tz=timezone.utc)
    return t.strftime("%Y-%m-%d"), t.strftime("%H:%M")


def _hist(desk: str, key: str, tf: int, LD) -> list:
    """[(date, 'HH:MM', close), ...] in time order, at the chart's timeframe. Bar keys match the chart's (UTC for
    crypto / metals, IST from the 09:15 open for Nifty)."""
    ttl = 300 if desk == "nifty" else 60
    ck = (desk, key, tf)
    c = _C.get(ck)
    if c and time.time() - c[0] < ttl:
        return c[1]
    out = []
    if desk == "crypto":
        k = _req(f"https://fapi.binance.com/fapi/v1/klines?symbol={key}USDT&interval={IV.get(tf, '15m')}&limit=1000")
        out = [(*_key(r[0]), float(r[4])) for r in k]
    elif desk == "metals" and key in BN_METAL:       # 2026-11-16: gold / silver now come from Binance (same feed as the chart)
        k = _req(f"https://fapi.binance.com/fapi/v1/klines?symbol={BN_METAL[key]}&interval={IV.get(tf, '15m')}&limit=1000")
        out = [(*_key(r[0]), float(r[4])) for r in k]
    elif desk == "metals" and key in HL:
        now = int(time.time() * 1000)
        j = _req("https://api.hyperliquid.xyz/info", {"type": "candleSnapshot", "req": {
            "coin": HL[key], "interval": IV.get(tf, "15m"), "startTime": now - 900 * tf * 60000, "endTime": now}})
        out = [(*_key(r["t"]), float(r["c"])) for r in j]
    elif desk == "nifty":
        last = {}                                    # 1-min bars -> tf buckets from the 09:15 open, close = last minute's close
        for b in LD.of_min_bars(key, days=40 if tf >= 240 else 20):
            try:
                hh, mm = map(int, str(b["t"])[:5].split(":"))
            except Exception:
                continue
            if b.get("c") is None:
                continue
            st = ((hh * 60 + mm - 555) // tf) * tf + 555
            last[(b["d"], f"{st // 60:02d}:{st % 60:02d}")] = float(b["c"])
        out = [(d, t, c) for (d, t), c in sorted(last.items())]
    _C[ck] = (time.time(), out)
    return out


def _ema(vals: list, n: int) -> list:
    out = [None] * len(vals)
    if len(vals) < n:
        return out
    a, e = 2 / (n + 1), sum(vals[:n]) / n
    out[n - 1] = e
    for i in range(n, len(vals)):
        e = a * vals[i] + (1 - a) * e
        out[i] = e
    return out


def annotate(desk: str, key: str, tf: int, bars: list, LD, live: bool = True) -> list:
    """Adds e20 / e50 / e200 to each chart bar (dict copies). Bars keep their order; unknown bars get nothing.
    live=False: the chart bars are not on the history's price basis (Nifty tracker spot bars vs futures history) - use the
    history closes only (the Dhan engine writes them every minute, so the forming bar lags by at most a minute)."""
    if not bars:
        return bars
    try:
        hist = _hist(desk, key, tf, LD)
    except Exception as e:
        LD._STATE["ema_error"] = f"{key}: {type(e).__name__}: {e}"[:160]
        hist = []
    series = {(d, t): c for d, t, c in hist}
    for b in (bars if live else []):                 # the chart's own closes win (the forming bar is live)
        if b.get("d") and b.get("t") and b.get("c") is not None:
            series[(b["d"], b["t"])] = float(b["c"])
    ks = sorted(series)
    vals = [series[k] for k in ks]
    lines = {n: dict(zip(ks, _ema(vals, n))) for n in PERIODS}
    out = []
    for b in bars:
        b = dict(b)
        for n in PERIODS:
            v = lines[n].get((b.get("d"), b.get("t")))
            if v is not None:
                b[f"e{n}"] = round(v, 4)
        out.append(b)
    return out
