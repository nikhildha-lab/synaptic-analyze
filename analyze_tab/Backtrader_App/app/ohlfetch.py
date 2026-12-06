"""Stock 5-minute history for the Open = High / Open = Low intraday test (1 Dec 2026, Nikhil: "Can we test on Indian stocks").

Downloads Dhan 5-minute bars (NSE cash, EQ series) for every F&O stock, Dec 2021 -> yesterday, 85-day chunks (app/dhan_live.intraday).
Runs only when data_store/research/ohl_stocks/fetch_request.json exists, in a background thread started from app/tradelog.tick, so it
never blocks the desk. Resumable: a stock already saved is skipped (re-run with {"refresh": true} to fetch again). Off-market hours
only (16:00-08:45 IST, or any time on a holiday / weekend) so it never competes with the live desks for Dhan's rate limit.
Output: data_store/research/ohl_stocks/<SYMBOL>_5m.csv.gz (ts IST, open, high, low, close, volume), progress in state.json.
"""
import gzip
import json
import os
import threading
import time
from datetime import date, datetime, timedelta

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
BASE = os.path.join(ROOT, "data_store", "research", "ohl_stocks")
REQ = os.path.join(BASE, "fetch_request.json")      # {"months": 6} -> last 6 months into ohl_stocks/m6/ (default: from Dec 2021 into ohl_stocks/)
STOP = os.path.join(BASE, "stop")                   # create this file to stop a running download after the current stock
S = {"busy": False}
_LOCK = threading.Lock()


def _now_ist():
    return datetime.utcnow() + timedelta(hours=5, minutes=30)


def _save_state(st, out=BASE):
    tmp = os.path.join(out, "state.json.tmp")
    json.dump(st, open(tmp, "w"), indent=1, default=str)
    os.replace(tmp, os.path.join(out, "state.json"))


def _off_hours(now):
    if now.weekday() >= 5:
        return True
    try:
        import nsecal
        if not nsecal.is_trading_day(now.date()):
            return True
    except Exception:
        pass
    m = now.hour * 60 + now.minute
    return m >= 16 * 60 or m < 8 * 60 + 45


def run():
    if not _LOCK.acquire(blocking=False):
        return
    S["busy"] = True
    try:
        import dhan_live as DL
        req = json.load(open(REQ)) if os.path.exists(REQ) else {}
        months = req.get("months")
        end = _now_ist().date() - timedelta(days=1)
        start = (end - timedelta(days=int(months * 30.5))) if months else date(2021, 12, 1)
        OUT = os.path.join(BASE, f"m{months}") if months else BASE
        os.makedirs(OUT, exist_ok=True)
        syms = sorted(s for s in DL.fno_stocks() if s and "NSETEST" not in s)
        eq = DL.equity_names()
        st = {"started": _now_ist().strftime("%Y-%m-%d %H:%M"), "symbols": len(syms), "done": 0, "skipped": 0, "failed": {}, "rows": 0,
              "from": start.isoformat(), "to": end.isoformat()}
        for n, sym in enumerate(syms):
            if os.path.exists(STOP):
                st["stopped"] = _now_ist().strftime("%H:%M"); _save_state(st, OUT); os.replace(STOP, STOP + ".handled"); return
            if not _off_hours(_now_ist()):
                st["paused"] = "market hours - resumes after 16:00"; _save_state(st, OUT); return
            fn = os.path.join(OUT, f"{sym.replace('&', 'AND')}_5m.csv.gz")
            st["at"] = f"{n + 1} / {len(syms)} · {sym}"; st["paused"] = None
            if os.path.exists(fn) and not req.get("refresh"):
                st["skipped"] += 1; continue
            sid = (eq.get(sym) or (None,))[0] or DL.ids_equity(sym)
            if not sid:
                st["failed"][sym] = "no Dhan id"; continue
            rows = None
            for attempt in range(3):
                try:
                    rows = DL.intraday("NSE_EQ", sid, "EQUITY", start, end, mins=5, oi=False); break
                except Exception as e:
                    st["failed"][sym] = f"{type(e).__name__}: {e}"[:150]; time.sleep(5 * (attempt + 1))
            if not rows:
                if sym not in st["failed"]:
                    st["failed"][sym] = "no bars"
                continue
            st["failed"].pop(sym, None)
            tmp = fn + ".tmp"
            with gzip.open(tmp, "wt") as f:
                f.write("ts,open,high,low,close,volume\n")
                for b in rows:
                    f.write(f"{b['ts'].strftime('%Y-%m-%d %H:%M')},{b['open']},{b['high']},{b['low']},{b['close']},{int(b['volume'])}\n")
            os.replace(tmp, fn)
            st["done"] += 1; st["rows"] += len(rows); st[f"first_{sym}"] = rows[0]["ts"].strftime("%Y-%m-%d")
            if n % 5 == 0:
                _save_state(st, OUT)
        st["finished"] = _now_ist().strftime("%Y-%m-%d %H:%M"); st["at"] = None
        _save_state(st, OUT)
        os.replace(REQ, REQ + ".handled")
    except Exception as e:
        try:
            _save_state({"error": f"{type(e).__name__}: {e}"[:300], "at": _now_ist().strftime("%Y-%m-%d %H:%M")}, BASE)
        except Exception:
            pass
    finally:
        S["busy"] = False
        _LOCK.release()


def tick():
    if S["busy"] or not os.path.exists(REQ) or not _off_hours(_now_ist()):
        return
    os.makedirs(BASE, exist_ok=True)
    threading.Thread(target=run, name="ohlfetch", daemon=True).start()
