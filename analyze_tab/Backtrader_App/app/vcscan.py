"""VC01 daily scanner (1 Dec 2026, Nikhil: "scan this VC01 on daily bars using Dhan for NIFTY and all Nifty 500 stocks ... always scan
yesterday's day to take a trade today ... new section for the scanned trades ... Telegram group where trades can be published").

Rules = MASTER_BACKTESTER/experiments/volcolor_trail_2026_11_27/RULES.md, Variant 2 (frozen 27 Nov 2026), unchanged:
  signal (bar closed): candle colour = close vs open; "volume colour" = close vs PREVIOUS close (no volume needed).
  green candle + red volume colour (closed above its open but below yesterday's close) -> SHORT
  red candle + green volume colour (closed below its open but above yesterday's close) -> LONG
  entry = next day's open; stop = 1.5 x ATR(14) (true range incl. gaps, 14-day simple mean, closed bars only, at the signal day);
  trail = same distance behind the best high (long) / best low (short) since entry, never back; checked every day from the entry day;
  a gap through the stop exits at that day's open. No target, no time exit. One trade at a time per symbol.

Backtest proof is for the NIFTY INDEX only (224 trades 2014-26, provisional pass). Nifty 500 stocks were NOT backtested with this rule:
the page and every Telegram post say so. Paper research, not advice.

Data: Dhan daily bars (app/dhan_live.daily), cached per symbol in data_store/livedesk/vcscan/bars/. Only bars dated BEFORE today are
used, so a morning scan always reads yesterday's finished candle (today's half-built bar is never used).
Runs once per NSE trading day from 08:05 IST (tick() from app/tradelog.tick, in a background thread), and on demand from the page.
Telegram: TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID from the environment or Backtrader_App/.env (never written by this code except the chat
id, which it can find by itself after the bot is added to the group).
"""
import json
import os
import threading
import time
import urllib.request
from datetime import date, datetime, timedelta

import numpy as np
import pandas as pd

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
DOCS = os.environ.get("MP_DOCS") or os.path.join(os.path.expanduser("~"), "Documents")
N500 = os.path.join(DOCS, "MASTER_BACKTESTER", "data", "nse_nifty500", "ind_nifty500list.csv")
OUT = os.path.join(ROOT, "data_store", "livedesk", "vcscan")
BARS = os.path.join(OUT, "bars")
STATE = os.path.join(OUT, "state.json")
ENV = os.path.join(ROOT, ".env")
K_ATR, N_ATR = 1.5, 14
START = "2026-11-30"          # first signal day tracked = 30 Nov, traded at the 1 Dec open (Nikhil 1 Dec: start from today)
RUN_AT = (8, 5)               # IST, every NSE trading day
COST = 0.0005                 # 0.05 % per side (rulebook)
S = {"busy": False, "err": None, "progress": None, "t": 0.0}
_LOCK = threading.Lock()


# ---------------- pure rule code (tested against the backtest in experiments/vcscan_live_2026_12_01) ----------------
def atr_stop(df):
    """1.5 x ATR(14) known at each bar's close (true range incl. the gap from the previous close, simple 14-bar mean)."""
    h, l, c = df.high.values.astype(float), df.low.values.astype(float), df.close.values.astype(float)
    prev = np.r_[np.nan, c[:-1]]
    tr = np.nanmax(np.vstack([h - l, np.abs(h - prev), np.abs(l - prev)]), axis=0)
    return K_ATR * pd.Series(tr).rolling(N_ATR).mean().values


def signals(df):
    o, c = df.open.values.astype(float), df.close.values.astype(float)
    prev = np.r_[np.nan, c[:-1]]
    candle, vol = np.sign(c - o), np.sign(c - prev)
    sig = np.where((candle > 0) & (vol < 0), -1, np.where((candle < 0) & (vol > 0), 1, 0)).astype(int)
    sig[0] = 0
    return sig


def trades(df, from_day=None):
    """Replays the rule over df (daily bars, ascending, finished days only). Returns closed and open trades plus a pending signal on the
    last bar (to be entered at the next open). Same loop as simulate_var in volcolor_atr_options.py."""
    df = df.reset_index(drop=True)
    o, h, l, c = (df[k].values.astype(float) for k in ("open", "high", "low", "close"))
    d = pd.to_datetime(df.day).dt.strftime("%Y-%m-%d").values
    sig, Sarr = signals(df), np.nan_to_num(atr_stop(df), nan=0.0)
    n = len(df); out = []; pending = None; i = 0
    while i < n:
        s = sig[i]; dist = Sarr[i]
        if s == 0 or not (dist > 0) or (from_day and d[i] < from_day):
            i += 1; continue
        if i == n - 1:                                   # signal on the last finished day -> trade at the next open
            pending = {"signal_day": d[i], "side": "LONG" if s > 0 else "SHORT", "stop_dist": round(float(dist), 2),
                       "ref_close": round(float(c[i]), 2), "candle": "red" if s > 0 else "green", "vol_colour": "green" if s > 0 else "red"}
            break
        j = i + 1; e = o[j]; stop = e - s * dist; best = e; k = j; xi = -1; xp = None; how = None
        while k < n:
            if s > 0:
                if k > j and o[k] <= stop: xp, xi, how = o[k], k, "gap through stop"; break
                if l[k] <= stop: xp, xi, how = stop, k, "trailing stop"; break
                best = max(best, h[k]); stop = max(stop, best - dist)
            else:
                if k > j and o[k] >= stop: xp, xi, how = o[k], k, "gap through stop"; break
                if h[k] >= stop: xp, xi, how = stop, k, "trailing stop"; break
                best = min(best, l[k]); stop = min(stop, best + dist)
            k += 1
        t = {"signal_day": d[i], "side": "LONG" if s > 0 else "SHORT", "entry_day": d[j], "entry": round(float(e), 2),
             "stop_dist": round(float(dist), 2), "first_stop": round(float(e - s * dist), 2), "best": round(float(best), 2)}
        if xi < 0:
            last = c[n - 1]
            t.update(status="OPEN", stop_now=round(float(stop), 2), last_close=round(float(last), 2),
                     pnl_pct=round(float(s * (last - e) / e * 100), 2), days=int(n - 1 - j + 1))
            out.append(t); break
        net = s * (xp - e) - COST * (e + xp)
        t.update(status="CLOSED", exit_day=d[xi], exit=round(float(xp), 2), exit_how=how, days=int(xi - j + 1),
                 pnl_pct=round(float(net / e * 100), 2), pnl_pts=round(float(net), 2))
        out.append(t)
        i = xi if xi > i else i + 1                      # same as the backtest: a new signal can come from the exit day on
    return out, pending


# ---------------- data ----------------
def universe():
    try:
        syms = sorted(pd.read_csv(N500).Symbol.dropna().astype(str).str.strip().unique().tolist())
    except Exception:
        syms = []
    return ["NIFTY"] + syms


def _bars_file(sym):
    return os.path.join(BARS, f"{sym.replace('/', '_').replace('&', 'AND')}.csv")


def _load_bars(sym):
    f = _bars_file(sym)
    if not os.path.exists(f):
        return None
    try:
        return pd.read_csv(f)
    except Exception:
        return None


def _fetch(sym, today, with_today=False):
    """Dhan daily bars, finished days only. Incremental: re-reads the last 10 days of the cache. with_today (after the close): today's
    candle is added from today's 60-minute bars (Dhan's daily endpoint does not serve the current day); the next morning's fetch
    replaces it with the official daily bar."""
    import dhan_live as DL
    old = _load_bars(sym)
    start = (date.fromisoformat(str(old.day.iloc[-1])[:10]) - timedelta(days=10)) if old is not None and len(old) > 30 else today - timedelta(days=120)
    sid = (DL.ids_index("NIFTY") or DL.ids_index("NIFTY 50")) if sym == "NIFTY" else DL.ids_equity(sym)
    if not sid:
        return old, "no Dhan id"
    seg, inst = ("IDX_I", "INDEX") if sym == "NIFTY" else ("NSE_EQ", "EQUITY")
    rows = DL.daily(seg, sid, inst, start, today - timedelta(days=1))
    new = pd.DataFrame([{"day": r["ts"].strftime("%Y-%m-%d"), "open": r["open"], "high": r["high"], "low": r["low"], "close": r["close"],
                         "volume": r.get("volume", 0)} for r in rows])
    if len(new):
        new = new[new.day < today.isoformat()]
    if with_today:
        try:
            ib = DL.intraday(seg, sid, inst, today, today, mins=60, oi=False)
            ib = [b for b in ib if b["ts"].date() == today]
            if ib and ib[-1]["ts"].hour * 60 + ib[-1]["ts"].minute >= 15 * 60:
                bar = {"day": today.isoformat(), "open": ib[0]["open"], "high": max(b["high"] for b in ib), "low": min(b["low"] for b in ib),
                       "close": ib[-1]["close"], "volume": sum(b.get("volume", 0) for b in ib)}
                new = pd.concat([new, pd.DataFrame([bar])], ignore_index=True)
        except Exception:
            pass
    df = pd.concat([old, new]) if old is not None else new
    if df is None or not len(df):
        return None, "no bars"
    df = df.drop_duplicates("day", keep="last").sort_values("day").reset_index(drop=True).tail(400)
    os.makedirs(BARS, exist_ok=True)
    df.to_csv(_bars_file(sym), index=False)
    return df, None


# ---------------- state ----------------
def _load():
    try:
        return json.load(open(STATE))
    except Exception:
        return {}


def _save(st):
    os.makedirs(OUT, exist_ok=True)
    tmp = STATE + ".tmp"
    json.dump(st, open(tmp, "w"), indent=1, default=str)
    os.replace(tmp, STATE)


def _now_ist():
    return datetime.utcnow() + timedelta(hours=5, minutes=30)


def _next_trading_day(d):
    n = d + timedelta(days=1)
    for _ in range(10):
        if _trading_day(n):
            return n
        n += timedelta(days=1)
    return n


def _trading_day(d):
    try:
        import nsecal
        return bool(nsecal.is_trading_day(d))
    except Exception:
        return d.weekday() < 5


def scan(force=False, publish=True):
    """Fetch every symbol, replay the rule, write state.json, send the Telegram post. Blocking (minutes the first time)."""
    if not _LOCK.acquire(blocking=False):
        return {"ok": False, "error": "a scan is already running"}
    try:
        S["busy"] = True; S["err"] = None
        now = _now_ist(); today = now.date()
        # 1 Dec 2026 (Nikhil: "unable to find paper trades"): after the close (15:40+) today's candle is finished -> include it, so the
        # day's trades show the same evening (entry at today's open, today's stop) and the next day's signals are ready.
        evening = _trading_day(today) and now.hour * 60 + now.minute >= 15 * 60 + 40
        upto = (today + timedelta(days=1)) if evening else today          # bars with day < upto are used
        syms = universe(); rows = []; errs = []; t0 = time.time(); got = {}; todo = list(syms)
        for attempt in range(3):                         # Dhan sometimes answers 502 / 429 for a few calls: retry those, twice, after a pause
            failed = []
            for n, sym in enumerate(todo):
                S["progress"] = f"{n + 1} / {len(todo)} · {sym}" + (f" (retry {attempt})" if attempt else "")
                try:
                    df, e = _fetch(sym, today, with_today=evening)
                except Exception as ex:
                    df, e = None, f"{type(ex).__name__}: {ex}"[:120]
                if e and df is None and e != "no Dhan id":
                    failed.append(sym); got[sym] = (None, e)
                else:
                    got[sym] = (df, e)
            if not failed:
                break
            todo = failed; time.sleep(10 * (attempt + 1))
        for sym in syms:
            df, e = got.get(sym, (None, "not read"))
            if df is None:
                df = _load_bars(sym)
            if e:
                errs.append({"sym": sym, "error": e})
            if df is None or len(df) < N_ATR + 2:
                continue
            df = df[df.day < upto.isoformat()].reset_index(drop=True)
            tr, pend = trades(df, START)
            last = df.iloc[-1]
            rows.append({"sym": sym, "index": sym == "NIFTY", "last_day": str(last.day)[:10], "last_close": float(last.close),
                         "trades": tr, "pending": pend})
        last_day = max((r["last_day"] for r in rows), default=None)
        new = []; open_ = []; closed = []
        for r in rows:
            p = r["pending"]
            if p and p["signal_day"] == last_day:
                new.append(dict(p, sym=r["sym"], index=r["index"], stop_pct=round(p["stop_dist"] / p["ref_close"] * 100, 2)))
            for t in r["trades"]:
                x = dict(t, sym=r["sym"], index=r["index"])
                (open_ if t["status"] == "OPEN" else closed).append(x)
        new.sort(key=lambda x: (not x["index"], x["side"], x["sym"]))
        open_.sort(key=lambda x: (not x["index"], x["entry_day"], x["sym"]))
        closed.sort(key=lambda x: (x.get("exit_day") or "", x["sym"]), reverse=True)
        st = _load()
        trade_day = _next_trading_day(date.fromisoformat(last_day)) if last_day else today
        st.update(scanned_at=now.strftime("%Y-%m-%d %H:%M"), scan_day=trade_day.isoformat(), signal_day=last_day, run=("evening" if evening else "morning"), symbols=len(syms),
                  read=len(rows), errors=errs[:50], n_errors=len(errs), new=new, open=open_, closed=closed[:300], secs=round(time.time() - t0),
                  stats=_stats(closed))
        _save(st)
        if publish:                                     # evening: trades update + qualified for tomorrow; morning: backup if not sent
            sent = telegram_post(st, force=force, parts=("trades", "signals") if evening else ("all",))
            st["telegram"] = sent; _save(st)
        return {"ok": True, "new": len(new), "open": len(open_), "errors": len(errs)}
    except Exception as e:
        S["err"] = f"{type(e).__name__}: {e}"[:300]
        return {"ok": False, "error": S["err"]}
    finally:
        S["busy"] = False; S["progress"] = None; S["t"] = time.time()
        _LOCK.release()


def _stats(closed):
    def part(z):
        if not z:
            return {"n": 0}
        r = np.array([t["pnl_pct"] for t in z]); w = r[r > 0]; l = r[r < 0]
        return {"n": len(z), "win_pct": round(float((r > 0).mean() * 100), 1),
                "pf": round(float(w.sum() / -l.sum()), 2) if len(l) else None,
                "rr": round(float(w.mean() / -l.mean()), 2) if len(w) and len(l) else None, "avg_pct": round(float(r.mean()), 2)}
    return {"nifty": part([t for t in closed if t["index"]]), "stocks": part([t for t in closed if not t["index"]])}


def tick():
    """Twice per NSE trading day, in a background thread (never blocks the desk loop):
    evening from 15:50 - today's candle -> posts the paper-trades update + 'Qualified for <next day>' (Nikhil 1 Dec 22:08);
    morning 08:05-09:14 - re-reads yesterday's official daily candle; posts only if the evening post did not go out."""
    now = _now_ist(); today = now.date(); hm = now.hour * 60 + now.minute
    if S["busy"] or not _trading_day(today) or time.time() - S["t"] < 900:
        return
    st = _load(); runs = st.get("runs_done") or {}
    slot = "morning" if RUN_AT[0] * 60 + RUN_AT[1] <= hm < 9 * 60 + 15 else "evening" if hm >= 15 * 60 + 50 else None
    if not slot or runs.get(slot) == today.isoformat():
        return
    S["t"] = time.time()

    def job():
        scan(publish=True)
        s2 = _load(); r2 = s2.get("runs_done") or {}; r2[slot] = today.isoformat(); s2["runs_done"] = r2; _save(s2)
    threading.Thread(target=job, name="vcscan", daemon=True).start()


# ---------------- Telegram ----------------
def _tg_cfg():
    tok = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip(); chat = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    try:
        env = dict(l.strip().split("=", 1) for l in open(ENV) if "=" in l and not l.lstrip().startswith("#"))
        tok = tok or env.get("TELEGRAM_BOT_TOKEN", "").strip('"\' ')
        chat = chat or env.get("TELEGRAM_CHAT_ID", "").strip('"\' ')
    except Exception:
        pass
    if tok and not chat:
        chat = _tg_find_chat(tok)
    return tok, chat


def _tg_find_chat(tok):
    """After the bot is added to the group and someone posts there once, getUpdates shows the group's chat id; it is saved to .env
    (the chat id is not a secret; the token is never written by this code)."""
    try:
        with urllib.request.urlopen(f"https://api.telegram.org/bot{tok}/getUpdates", timeout=15) as r:
            res = json.loads(r.read().decode()).get("result") or []
        for u in reversed(res):
            ch = (u.get("message") or u.get("my_chat_member") or u.get("channel_post") or {}).get("chat") or {}
            if ch.get("type") in ("group", "supergroup", "channel"):
                cid = str(ch["id"])
                with open(ENV, "a") as f:
                    f.write(f"\nTELEGRAM_CHAT_ID={cid}\n")
                return cid
    except Exception:
        pass
    return ""


def tg_status():
    tok, chat = _tg_cfg()
    return {"token": bool(tok), "chat": bool(chat), "ready": bool(tok and chat)}


def _tg_send(tok, chat, text):
    body = json.dumps({"chat_id": chat, "text": text, "parse_mode": "HTML", "disable_web_page_preview": True}).encode()
    req = urllib.request.Request(f"https://api.telegram.org/bot{tok}/sendMessage", data=body, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.loads(r.read().decode()).get("ok", False)


def _fmt(x):
    return f"{x:,.2f}" if isinstance(x, (int, float)) else str(x)


def _h(x):
    return str(x).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _px(x):
    """price in at most 8 characters: 1,252.7 / 26,150 / 98.45"""
    x = float(x)
    return f"{x:,.0f}" if x >= 10000 else f"{x:,.1f}" if x >= 100 else f"{x:.2f}"


def _table(cols, rows):
    """fixed-width text table (Telegram <pre>), sized to fit a phone (~36 characters). cols = [(title, width, align)]."""
    def line(vals):
        return " ".join((str(v)[:w].ljust(w) if a == "l" else str(v)[:w].rjust(w)) for v, (_, w, a) in zip(vals, cols)).rstrip()
    return [line([c[0] for c in cols]), line(["-" * c[1] for c in cols])] + [line(r) for r in rows]


def messages(st, part="all"):
    """The post as tables, split under Telegram's 4,096-character limit (a table that runs over continues in the next message).
    part: "all" (morning post), "trades" (paper trades update only), "signals" (qualified for the next session only)."""
    sd = st.get("signal_day"); td = st.get("scan_day")
    blocks = []                                          # (title, [table lines] or None, note)
    sig_blocks, trade_blocks = blocks, blocks
    new = st.get("new") or []
    nf = [x for x in new if x["index"]]; stk = [x for x in new if not x["index"]]
    sl = lambda x: x["ref_close"] - x["stop_dist"] if x["side"] == "LONG" else x["ref_close"] + x["stop_dist"]
    blocks = sig_blocks = []
    if nf:
        blocks.append(("NIFTY (backtested)", _table([("SIDE", 5, "l"), ("CLOSE", 8, "r"), ("STOP PTS", 8, "r")],
                                                    [(x["side"], _px(x["ref_close"]), f"{x['stop_dist']:.0f}") for x in nf]), None))
    else:
        blocks.append(("NIFTY: no new signal", None, None))
    W = min(14, max([6] + [len(x["sym"]) for x in new + (st.get("open") or []) + (st.get("closed") or [])]))   # longest symbol, capped
    cols = [("SYMBOL", W, "l"), ("CLOSE", 8, "r"), ("SL≈", 8, "r"), ("SL%", 4, "r")]
    for side in ("LONG", "SHORT"):
        z = sorted([x for x in stk if x["side"] == side], key=lambda x: x["sym"])
        if z:
            blocks.append((f"{'🟢' if side == 'LONG' else '🔴'} STOCKS {side} · {len(z)}",
                           _table(cols, [(x["sym"], _px(x["ref_close"]), _px(sl(x)), f"{x['stop_pct']:.1f}") for x in z]),
                           "SL≈ = yesterday's close ∓ stop distance. Real SL = today's open ∓ the same distance."))
    if not stk:
        blocks.append(("STOCKS: no new signals", None, None))
    blocks = trade_blocks = []
    op = st.get("open") or []
    ex = [x for x in (st.get("closed") or []) if x.get("exit_day") == sd]
    if op:
        avg = sum(x["pnl_pct"] for x in op) / len(op); up = sum(1 for x in op if x["pnl_pct"] > 0)
        blocks.append((f"Open {len(op)} · average {avg:+.2f} % · {up} up / {len(op) - up} down" + (f" · closed today {len(ex)}" if ex else ""), None, None))
    if op:
        blocks.append((f"📌 OPEN TRADES · {len(op)} · today's stop",
                       _table([("SYMBOL", W, "l"), ("S", 1, "l"), ("ENTRY", 8, "r"), ("STOP", 8, "r"), ("P&L%", 5, "r")],
                              [(x["sym"], x["side"][0], _px(x["entry"]), _px(x["stop_now"]), f"{x['pnl_pct']:+.1f}") for x in op]), None))
    if ex:
        blocks.append((f"✅ CLOSED ON {sd} · {len(ex)}",
                       _table([("SYMBOL", W, "l"), ("S", 1, "l"), ("ENTRY", 8, "r"), ("EXIT", 8, "r"), ("NET%", 5, "r")],
                              [(x["sym"], x["side"][0], _px(x["entry"]), _px(x["exit"]), f"{x['pnl_pct']:+.1f}") for x in ex]), None))
    rule = ("<i>Rule: candle colour vs close-vs-yesterday colour disagree → trade the close-vs-yesterday side. "
            "Stop 1.5×ATR(14), trailed. No target.\nOnly NIFTY is backtested; stocks are not. Paper research, not advice.</i>")
    if part == "trades":
        head = f"<b>📈 VC01 Paper Trades · after the {sd} close</b>\nEntries at the open, stop = trailing stop for the next session.\n" + rule
        blocks = trade_blocks or [("No open or closed trades", None, None)]
    elif part == "signals":
        head = f"<b>✅ VC01 · Qualified for {td}</b>\nSignals on the {sd} candle → enter at the {td} open.\n" + rule
        blocks = sig_blocks
    else:
        head = f"<b>📊 VC01 Daily Scan</b>\nSignal day <b>{sd}</b> → trade at <b>{td}</b> open\n" + rule
        blocks = sig_blocks + trade_blocks
    out, cur = [], head
    for title, lines, note in blocks:
        part = f"\n\n<b>{_h(title)}</b>"
        if lines is None:
            if len(cur) + len(part) > 3900:
                out.append(cur); cur = ""
            cur += part; continue
        hdr = lines[:2]; body = lines[2:]; k = 0
        while k < len(body):
            pre = "\n<pre>" + _h("\n".join(hdr))
            room = 3900 - len(cur) - len(part) - len(pre) - 10
            take = []
            while k < len(body) and room - (len(_h(body[k])) + 1) > 0:
                take.append(body[k]); room -= len(_h(body[k])) + 1; k += 1
            if not take:                                 # no room in this message: start a new one
                out.append(cur); cur = ""; part = f"<b>{_h(title)} (cont.)</b>"; continue
            cur += part + pre + "\n" + _h("\n".join(take)) + "</pre>"
            part = ""
            if k < len(body):
                out.append(cur); cur = ""; part = f"<b>{_h(title)} (cont.)</b>"
        if note:
            cur += f"\n<i>{_h(note)}</i>"
    out.append(cur)
    return [m.strip() for m in out if m.strip()]


def csv_text(st):
    """One CSV for the day: new signals, open trades, trades closed on the signal day (section column says which)."""
    import csv, io
    sd = st.get("signal_day"); td = st.get("scan_day")
    f = io.StringIO(); w = csv.writer(f)
    w.writerow(["section", "symbol", "backtested", "side", "signal_day", "trade_day", "signal_close", "stop_distance", "stop_pct",
                "approx_stop", "entry_day", "entry", "stop_now", "last_close", "exit_day", "exit", "exit_how", "pnl_pct", "days"])
    for x in st.get("new") or []:
        sl = x["ref_close"] - x["stop_dist"] if x["side"] == "LONG" else x["ref_close"] + x["stop_dist"]
        w.writerow(["NEW", x["sym"], "yes" if x["index"] else "no", x["side"], x["signal_day"], td, x["ref_close"], x["stop_dist"],
                    x["stop_pct"], round(sl, 2), "", "", "", "", "", "", "", "", ""])
    for x in st.get("open") or []:
        w.writerow(["OPEN", x["sym"], "yes" if x["index"] else "no", x["side"], x["signal_day"], "", "", x["stop_dist"], "", "",
                    x["entry_day"], x["entry"], x["stop_now"], x["last_close"], "", "", "", x["pnl_pct"], x["days"]])
    for x in [c for c in (st.get("closed") or []) if c.get("exit_day") == sd]:
        w.writerow(["CLOSED", x["sym"], "yes" if x["index"] else "no", x["side"], x["signal_day"], "", "", x["stop_dist"], "", "",
                    x["entry_day"], x["entry"], "", "", x["exit_day"], x["exit"], x["exit_how"], x["pnl_pct"], x["days"]])
    return f.getvalue()


def save_csv(st):
    os.makedirs(os.path.join(OUT, "csv"), exist_ok=True)
    fn = os.path.join(OUT, "csv", f"VC01_scan_{st.get('scan_day')}.csv")
    open(fn, "w").write(csv_text(st))
    return fn


def _tg_doc(tok, chat, path, caption):
    """sendDocument (multipart/form-data, standard library only)."""
    import uuid
    b = uuid.uuid4().hex; name = os.path.basename(path); data = open(path, "rb").read()
    def field(k, v):
        return f"--{b}\r\nContent-Disposition: form-data; name=\"{k}\"\r\n\r\n{v}\r\n".encode()
    body = (field("chat_id", chat) + field("caption", caption) +
            f"--{b}\r\nContent-Disposition: form-data; name=\"document\"; filename=\"{name}\"\r\nContent-Type: text/csv\r\n\r\n".encode()
            + data + f"\r\n--{b}--\r\n".encode())
    req = urllib.request.Request(f"https://api.telegram.org/bot{tok}/sendDocument", data=body,
                                 headers={"Content-Type": f"multipart/form-data; boundary={b}"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read().decode()).get("ok", False)


def telegram_post(st=None, force=False, parts=("all",)):
    st = st or _load()
    tok, chat = _tg_cfg()
    if not (tok and chat):
        return {"sent": False, "why": "Telegram not set up yet (bot token / group)"}
    if not force and (st.get("telegram") or {}).get("for") == st.get("scan_day") and (st.get("telegram") or {}).get("sent"):
        return st["telegram"]
    ok = True
    try:
        for part in parts:
            for m in messages(st, part):
                ok = _tg_send(tok, chat, m) and ok
                time.sleep(1.1)
        fn = save_csv(st)
        n = len(st.get("new") or []); o = len(st.get("open") or [])
        ok = _tg_doc(tok, chat, fn, f"VC01 scan {st.get('scan_day')} · {n} new · {o} open · opens in Excel / Google Sheets") and ok
    except Exception as e:
        return {"sent": False, "why": f"{type(e).__name__}: {e}"[:200].replace(tok, "***"), "for": st.get("scan_day")}
    return {"sent": ok, "for": st.get("scan_day"), "at": _now_ist().strftime("%H:%M")}


# ---------------- page ----------------
def api(q=None):
    q = q or {}
    if q.get("do") == "scan":
        if S["busy"]:
            return {"ok": False, "error": "already scanning", "progress": S["progress"]}
        threading.Thread(target=scan, kwargs={"force": True, "publish": q.get("publish") == "1"}, name="vcscan", daemon=True).start()
        return {"ok": True, "started": True}
    if q.get("do") == "telegram":
        parts = tuple(x for x in (q.get("parts") or "all").split(",") if x in ("all", "trades", "signals")) or ("all",)
        r = telegram_post(force=True, parts=parts); st = _load(); st["telegram"] = r; _save(st)
        return {"ok": bool(r.get("sent")), "telegram": r}
    st = _load()
    return dict(st, ok=True, busy=S["busy"], progress=S["progress"], err=S["err"], tg=tg_status(), start=START,
                rule=("Signal on yesterday's finished daily candle: candle colour (close vs open) disagrees with the close-vs-previous-close "
                      "colour. Trade the close-vs-previous-close side at today's open. Stop 1.5 × ATR(14) of the signal day, trailed the same "
                      "distance behind the best price, never back; gap through the stop exits at the open. No target, no time exit."),
                proof="NIFTY index daily 2014-26: 224 trades, win 40 %, PF 1.98 backtest / 1.30 unseen, risk:reward 1 : 2.67 - provisional pass. "
                      "Nifty 500 stocks: NOT backtested with this rule.")
