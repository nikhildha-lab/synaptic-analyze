"""PASSED-STRATEGY LIVE PAPER RULES (2026-11-15, Nikhil: "Kairos is not picking any trade from crypto" -> "sure try").
Three crypto strategies that passed the full MASTER_BACKTESTER gauntlet AND an other-coins confirmation, run live on Binance
USD-M bars with the SAME code as the backtest (no re-implementation):
  ras  Freqtrade ReinforcedAverageStrategy, 4H, long only - EMA 8/21 cross above the 2-day SMA50; stop -20 %, target +50 %,
       exit on the reverse cross. FINDINGS_freqtrade_strategies.md: PF 1.68 (train 1.83 / test 1.38), 27/27 neighbours,
       13 / 17 other coins.  Code: MASTER_BACKTESTER/experiments/freqtrade_lab/ras_port.py.  Coins: BTC, ETH, SOL.
  s07  Book S07 Donchian 20 Breakout, DAILY, both sides - stop orders at the 20-day high / low, 2 ATR stop, 10-day trailing
       stop, no target. FINDINGS_book_30_crypto_strategies.md: BTC PF 2.57, ETH 2.54; 10 of 14 other coins.  Coins: BTC, ETH.
  s02  Book S02 Momentum Expansion, 4H, both sides - expansion candle (2-4 ATR) closing near its extreme at a 20-close high /
       low, with the 200 SMA; stop at the candle's far end, target 2R, 12 bars. BTC PF 1.51, ETH 1.55; 11 of 17 other coins.
       Code: MASTER_BACKTESTER/experiments/book30/{strats30,engine30}.py.  Coins: BTC, ETH.
Each tick re-runs the backtest code on the latest CLOSED bars (the unfinished bar is dropped) and records only trades that
enter after START (no back-filled history). Size: 100 USDT margin at 5x = 500 USDT notional. Costs as in the backtest.
State: data_store/livedesk/passbooks/state.json. PAPER ONLY - nothing is sent to any broker."""
from __future__ import annotations

import importlib, json, os, sys, threading, time
from datetime import datetime, timezone

import pandas as pd

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
OUT = os.path.join(ROOT, "data_store", "livedesk", "passbooks")
MB = os.environ.get("MASTER_BACKTESTER") or os.path.expanduser("~/Documents/MASTER_BACKTESTER")
START = pd.Timestamp("2026-11-15 14:00")              # UTC; entries before this are history, not paper trades
NOTIONAL = 500.0
BOOKS = {
    "ras": {"label": "Freqtrade ReinforcedAverage 4H (long only)", "tf": "4h", "bh": 4.0, "n": 1000, "coins": ("BTC", "ETH", "SOL")},
    "s07": {"label": "Book S07 Donchian 20 Breakout (daily, both sides)", "tf": "1d", "bh": 24.0, "n": 400, "coins": ("BTC", "ETH")},
    "s02": {"label": "Book S02 Momentum Expansion 4H (both sides)", "tf": "4h", "bh": 4.0, "n": 1000, "coins": ("BTC", "ETH")},
    # 22 Nov 2026 (Nikhil: "qualified or shortlisted ones should go to Kairos paper trade"): S04 is Shortlist - PROVISIONAL on BTC
    # (PF 1.43, 168 trades) and ETH (1.65, 155), both beat random; SOL fails the random test, so BTC / ETH only.
    "s04": {"label": "Book S04 Trend Resumption After Squeeze 4H (Shortlist)", "tf": "4h", "bh": 4.0, "n": 1000, "coins": ("BTC", "ETH")},
}
S: dict = {"t": 0, "busy": False, "err": None}


def _mods():
    for d in (os.path.join(MB, "experiments", "book30"), os.path.join(MB, "experiments", "freqtrade_lab")):
        if d not in sys.path:
            sys.path.insert(0, d)
    import inspect
    import engine30, strats30, ras_port
    if "return_open" not in inspect.signature(engine30.run).parameters:       # an older copy is already loaded in this process
        engine30 = importlib.reload(engine30); strats30 = importlib.reload(strats30)
    return engine30, strats30, ras_port


def _load():
    try:
        return json.load(open(os.path.join(OUT, "state.json")))
    except Exception:
        return {"trades": {}}


def _save(st):
    os.makedirs(OUT, exist_ok=True); p = os.path.join(OUT, "state.json"); tmp = p + ".tmp"
    json.dump(st, open(tmp, "w"), indent=1, default=str); os.replace(tmp, p)


def _bars(coin, tf, n):
    import break4h as B
    d = B._klines(f"{coin}USDT", tf, n)
    # 22 Nov 2026: KEEP the bar forming now. Before, it was dropped, so a trade only appeared after its ENTRY bar had closed -
    # 4 hours (4H) or a day (daily) after the real entry, and Kairos (signals up to 90 min old) skipped every one as too late.
    # The rule's decisions still come from closed bars; an exit on the forming bar is not final until that bar closes (_work).
    return d[["open", "high", "low", "close", "volume"]], float(d.close.iloc[-1])


def _rows(book, coin, df):
    """[(entry_time, side, entry, stop, target, status, exit, exit_time, why, ret)] from the backtest code."""
    E30, S30, RAS = _mods()
    out = []
    if book == "ras":
        tr = RAS.run(df)
        for x in tr.itertuples():
            st = "open" if x.why == "end" else "closed"
            out.append((x.entry, 1, None, None, None, st, None if st == "open" else None, x.exit, x.why, x.ret))
        # entry / exit prices from the bars (ras_port keeps returns only)
        res = []
        for (et, sd, _, _, _, st, _, xt, why, ret) in out:
            e = float(df.open.loc[et]); res.append((et, sd, e, e * 0.8, e * 1.5, st, None if st == "open" else e * (1 + ret), xt, why, ret))
        return res
    sid = {"s07": "S07", "s02": "S02", "s04": "S04"}[book]
    fn, tf, mks, kw, title = S30.REG[sid]
    tr, op = E30.run(df, fn(df, {"d1": df}, **kw), bar_hours=BOOKS[book]["bh"], return_open=True)
    for x in tr.itertuples():
        out.append((x.entry_time, int(x.side), float(x.entry), float(x.stop), None, "closed", float(x.exit), x.exit_time, x.why, float(x.ret)))
    if op:
        out.append((op["entry_time"], int(op["side"]), float(op["entry"]), float(op["stop"]), op["tgt"], "open", None, None, "open", None))
    return out


def _work():
    try:
        st = _load(); T = st.setdefault("trades", {})
        for book, b in BOOKS.items():
            for coin in b["coins"]:
                df, live = _bars(coin, b["tf"], b["n"])
                forming = df.index[-1]
                for (et, sd, e, stop, tgt, status, xp, xt, why, ret) in _rows(book, coin, df):
                    et = pd.Timestamp(et)
                    if status == "closed" and xt is not None and pd.Timestamp(xt) >= forming:
                        status, xp, xt, why, ret = "open", None, None, "open", None      # exit on the forming bar: not final yet
                    if et < START:
                        continue
                    k = f"{book}|{coin}|{et:%Y-%m-%d %H:%M}"
                    old = T.get(k)
                    if old and old.get("status") == "closed":
                        continue                                       # a closed paper trade is final
                    t = {"book": book, "coin": coin, "side": "long" if sd > 0 else "short", "entry_time": f"{et:%Y-%m-%d %H:%M}",
                         "entry": round(e, 6), "stop": round(stop, 6) if stop else None, "stop0": (old or {}).get("stop0") or (round(stop, 6) if stop else None),
                         "target": round(float(tgt), 6) if tgt else None, "status": status}
                    if status == "closed":
                        pct = ret * 100
                        t.update(exit=round(xp, 6), exit_time=f"{pd.Timestamp(xt):%Y-%m-%d %H:%M}", exit_reason=why, pnl_pct=round(pct, 3), pnl=round(NOTIONAL * ret, 2))
                    else:
                        pct = (live / e - 1) * 100 * (1 if sd > 0 else -1) - 0.05
                        t.update(now=live, pnl_open_pct=round(pct, 3), pnl_open=round(NOTIONAL * pct / 100, 2))
                    T[k] = t
        st["at"] = datetime.now(timezone.utc).isoformat(timespec="seconds"); _save(st); S["err"] = None
    except Exception as e:
        S["err"] = f"{type(e).__name__}: {str(e)[:200]}"
    finally:
        S["busy"] = False


def tick(force=False):
    if S["busy"] or (not force and time.time() - S["t"] < 300):
        return False
    S["t"] = time.time(); S["busy"] = True
    threading.Thread(target=_work, name="passbooks", daemon=True).start()
    return True


def trades():
    return list(_load().get("trades", {}).values())


def api():
    st = _load()
    return {"books": {k: {"label": v["label"], "coins": v["coins"], "tf": v["tf"]} for k, v in BOOKS.items()}, "start_utc": str(START),
            "trades": list(st.get("trades", {}).values())[-60:], "at": st.get("at"), "err": S.get("err")}
