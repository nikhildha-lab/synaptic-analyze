"""SCOUT DATA READER (2026-11-18, Nikhil: "when scout gets an idea can it prepare the logic to read from portal").

The Strategy Scout cannot download anything itself (its shell has no internet). When an idea needs data we do not have,
the Scout writes a DATA RECIPE - a small JSON file that only says WHERE the data is and HOW to read it:
    data_store/scout_data/recipes/<idea id>.json
This module (fixed code, never written by an agent) reads the recipes and downloads the data into
    data_store/scout_data/<idea id>/<name>.csv          (merged, no duplicates, grows every run)
and writes data_store/scout_data/status.json for the Scout tab and the Researcher.

SAFETY: recipes are data, never code. Only GET requests, only to hosts on SAFE_HOSTS, at most 50 MB a download,
output is CSV only. A recipe pointing anywhere else is marked "blocked" and shown in the Scout tab - adding a host to
SAFE_HOSTS is a human decision.

Recipe fields
  id, title, why                 the card id, a title, what the idea needs it for
  kind  "yahoo"                  symbols [..], interval (1d / 1h / 5m ..), range (max / 2y / 60d ..; max = 10y daily, 730d 1h, 60d 5m)
        "url"                    url (may hold date tokens {yyyy} {yy} {mm} {dd} {MON} {Mon} {mon}), format csv | json | zip_csv,
                                 json_path [keys to the list of rows], dates {from: YYYY-MM-DD, step: day | month,
                                 weekdays_only: true} (only when the url has date tokens), headers {..} (optional, e.g. Referer),
                                 skip_rows (csv)
  key   [columns]                columns that identify a row (for merging); default: all columns
  out   name                     output file name (default: the recipe id)
  every_hours                    how often to refresh (default 24)
  max_files_per_run              for dated urls: how many dates to back-fill a run (default 40)
"""
from __future__ import annotations

import io
import json
import os
import re
import threading
import time
import zipfile
from datetime import date, datetime, timedelta, timezone
from urllib.parse import urlparse

import pandas as pd

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
BASE = os.path.join(ROOT, "data_store", "scout_data")
RECIPES = os.path.join(BASE, "recipes")
STATUS = os.path.join(BASE, "status.json")
MAX_BYTES = 50 * 1024 * 1024
TICK = 15 * 60
SAFE_HOSTS = {
    # exchanges / official data
    "nsearchives.nseindia.com", "archives.nseindia.com", "www1.nseindia.com",
    "www.bseindia.com", "api.bseindia.com",
    "data.binance.vision", "api.binance.com", "fapi.binance.com", "dapi.binance.com",
    "api.bybit.com", "www.deribit.com", "api.kraken.com",
    "www.cftc.gov", "www.cboe.com", "cdn.cboe.com",
    # public data portals
    "fred.stlouisfed.org", "stooq.com", "api.coingecko.com",
    "raw.githubusercontent.com",
}
MONTHS = ["JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"]
S: dict = globals().get("S") or {"thread": None, "busy": False, "err": None}
_LOCK = threading.Lock()


def _U():
    import updater
    return updater


def _now():
    return datetime.now(timezone.utc)


def _load_status() -> dict:
    try:
        return json.load(open(STATUS))
    except Exception:
        return {"recipes": {}}


def _save_status(st: dict):
    os.makedirs(BASE, exist_ok=True)
    st["at"] = _now().strftime("%Y-%m-%d %H:%M UTC")
    tmp = STATUS + ".tmp"
    json.dump(st, open(tmp, "w"), indent=1, default=str)
    os.replace(tmp, STATUS)


def _safe_id(s: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]", "_", str(s or ""))[:60] or "recipe"


def recipes() -> list:
    out = []
    if not os.path.isdir(RECIPES):
        return out
    for f in sorted(os.listdir(RECIPES)):
        if not f.endswith(".json") or f.startswith("_"):
            continue
        p = os.path.join(RECIPES, f)
        try:
            r = json.load(open(p))
            r.setdefault("id", f[:-5])
            r["_file"] = f
        except Exception as e:
            r = {"id": f[:-5], "_file": f, "_bad": f"not valid JSON: {e}"[:200]}
        out.append(r)
    return out


def check(r: dict) -> str:
    """'' if the recipe is usable, else the reason it is not."""
    if r.get("_bad"):
        return r["_bad"]
    k = r.get("kind")
    if k == "yahoo":
        if not r.get("symbols") or not isinstance(r["symbols"], list):
            return "yahoo recipe needs a symbols list"
        return ""
    if k != "url":
        return f"unknown kind {k!r} (use yahoo or url)"
    u = str(r.get("url") or "")
    p = urlparse(u.replace("{", "").replace("}", ""))
    if p.scheme != "https":
        return "url must start with https://"
    if p.hostname not in SAFE_HOSTS:
        return f"blocked: {p.hostname} is not on the safe list"
    if (r.get("format") or "csv") not in ("csv", "json", "zip_csv"):
        return "format must be csv, json or zip_csv"
    if re.search(r"\{(yyyy|yy|mm|dd|MON|Mon|mon)\}", u) and not (r.get("dates") or {}).get("from"):
        return "url has date tokens but no dates.from"
    return ""


def _fill(u: str, d: date) -> str:
    m = MONTHS[d.month - 1]
    return (u.replace("{yyyy}", f"{d.year:04d}").replace("{yy}", f"{d.year % 100:02d}").replace("{mm}", f"{d.month:02d}")
             .replace("{dd}", f"{d.day:02d}").replace("{MON}", m).replace("{Mon}", m.title()).replace("{mon}", m.lower()))


def _get(url: str, headers=None) -> bytes:
    raw = _U().http_get(url, headers=headers or {}, timeout=40, tries=2)
    if len(raw) > MAX_BYTES:
        raise RuntimeError(f"download larger than {MAX_BYTES // 2**20} MB")
    return raw


def _rows(df: pd.DataFrame, r: dict) -> pd.DataFrame:
    """2026-11-29 (Nikhil: "shrink the 4.8 GB Scout file"): a recipe may keep only some rows - "keep_rows": {column: [values]}
    (S261124-13 keeps FinInstrmTp STF / IDF = stock and index futures; its idea needs nothing else)."""
    for c, vals in (r.get("keep_rows") or {}).items():
        if c in df.columns:
            df = df[df[c].astype(str).isin([str(v) for v in vals])]
    return df


def _parse(raw: bytes, r: dict) -> pd.DataFrame:
    fmt = r.get("format") or "csv"
    if fmt == "zip_csv":
        with zipfile.ZipFile(io.BytesIO(raw)) as z:
            names = [n for n in z.namelist() if n.lower().endswith((".csv", ".txt"))] or z.namelist()
            return pd.read_csv(z.open(names[0]))
    if fmt == "json":
        j = json.loads(raw)
        for k in r.get("json_path") or []:
            j = j[int(k)] if isinstance(j, list) else j[k]
        return pd.json_normalize(j if isinstance(j, list) else [j])
    return pd.read_csv(io.BytesIO(raw), skiprows=int(r.get("skip_rows") or 0))


def _merge(path: str, new: pd.DataFrame, key) -> int:
    new = new.copy()
    new.columns = [str(c).strip() for c in new.columns]
    new = new.astype(str)
    old = pd.read_csv(path, dtype=str, keep_default_na=False) if os.path.exists(path) else None
    df = pd.concat([old, new], ignore_index=True) if old is not None else new
    k = [c for c in (key or []) if c in df.columns] or list(df.columns)
    before = 0 if old is None else len(old)
    df = df.drop_duplicates(subset=k, keep="last")
    tmp = path + ".tmp"
    df.to_csv(tmp, index=False)
    os.replace(tmp, path)
    return len(df) - before


BIG = 50 * 1024 * 1024    # 2026-11-29 (Nikhil: "dashboard is very slow"): files above this are appended to, never re-read


def _append_dated(path: str, new: pd.DataFrame, key) -> int:
    """2026-11-29: a dated recipe adds one NEW date per call (done_dates are skipped, every row carries file_date), so its rows cannot
    already be in the file. _merge re-read the whole CSV for every date: S261124-13 (NSE F&O bhavcopy, 3.9 GB, 17 M rows) x 60 dates
    a run, every 15 min while 'partial' -> 8 GB of memory, 1-2 minute freezes of the whole app. Same rows as _merge, appended."""
    if not os.path.exists(path) or os.path.getsize(path) < BIG:
        return _merge(path, new, key)
    new = new.copy()
    new.columns = [str(c).strip() for c in new.columns]
    new = new.astype(str)
    import csv as _csv
    with open(path, newline="", encoding="utf-8", errors="ignore") as fh:
        hdr = next(_csv.reader(fh))
    if set(new.columns) - set(hdr):
        return _merge(path, new, key)                  # a new column: the slow full merge, as before
    new = new.reindex(columns=hdr, fill_value="")
    k = [c for c in (key or []) if c in new.columns] or list(new.columns)
    new = new.drop_duplicates(subset=k, keep="last")
    with open(path, "rb+") as fh:                       # make sure the file ends with a newline before appending
        fh.seek(0, 2)
        if fh.tell():
            fh.seek(-1, 2)
            if fh.read(1) != b"\n":
                fh.write(b"\n")
    with open(path, "a", newline="", encoding="utf-8") as fh:
        new.to_csv(fh, header=False, index=False)
    return len(new)


def run_recipe(r: dict, st: dict) -> dict:
    rid = _safe_id(r.get("id"))
    out_dir = os.path.join(BASE, rid)
    os.makedirs(out_dir, exist_ok=True)
    s = st.get("recipes", {}).get(rid, {})
    s.update(title=r.get("title", ""), why=r.get("why", ""), kind=r.get("kind"), file=r.get("_file"))
    bad = check(r)
    if bad:
        s.update(state="blocked" if bad.startswith("blocked") else "invalid", err=bad, last_run=_now().isoformat()[:16])
        return s
    added, errs, files = 0, [], {}
    if r["kind"] == "yahoo":
        for sym in r["symbols"][:30]:
            try:
                iv = str(r.get("interval") or "1d")
                rng = str(r.get("range") or "max")
                if rng == "max":                          # Yahoo turns range=max into MONTHLY bars; 10y keeps daily (intraday: Yahoo's own limits)
                    rng = "10y" if iv in ("1d", "1wk") else {"1h": "730d", "60m": "730d"}.get(iv, "60d")
                df, _tz = _U().yahoo_chart(str(sym), iv, rng)
                df = df[df["ts"].dt.second == 0]           # today's still-forming bar has a mid-bar timestamp
                df = _U().finished_only(df, iv) if iv in getattr(_U(), "IV_MIN", {}) else df
                df = df.rename(columns={"ts": "ts_utc"})
                df["ts_utc"] = df["ts_utc"].astype(str)
                path = os.path.join(out_dir, _safe_id(f"{sym}_{r.get('interval') or '1d'}") + ".csv")
                added += _merge(path, df, ["ts_utc"])
                time.sleep(1.2)
            except Exception as e:
                errs.append(f"{sym}: {e}"[:160])
    else:
        name = _safe_id(r.get("out") or rid)
        path = os.path.join(out_dir, name + ".csv")
        u = r["url"]
        if "{" in u:
            dd = r.get("dates") or {}
            d0 = date.fromisoformat(dd["from"])
            done = set(s.get("done_dates") or [])
            miss = set(s.get("missing_dates") or [])
            today = _now().date()
            todo, d = [], d0
            while d <= today and len(todo) < int(r.get("max_files_per_run") or 40):
                if (not dd.get("weekdays_only") or d.weekday() < 5) and d.isoformat() not in done and d.isoformat() not in miss:
                    todo.append(d)
                d = (d + timedelta(days=1)) if dd.get("step", "day") == "day" else (d.replace(day=1) + timedelta(days=32)).replace(day=1)
            for d in todo:
                try:
                    df = _rows(_parse(_get(_fill(u, d), r.get("headers")), r), r)
                    df.insert(0, "file_date", d.isoformat())
                    added += _append_dated(path, df, (r.get("key") or []) + ["file_date"] if r.get("key") else None)
                    done.add(d.isoformat())
                except _U().NotFound:
                    if (today - d).days > 3:
                        miss.add(d.isoformat())          # holiday / no file that day; recent days are retried
                except Exception as e:
                    errs.append(f"{d}: {e}"[:160])
                    if len(errs) >= 5:
                        break
                time.sleep(0.8)
            s["done_dates"], s["missing_dates"] = sorted(done)[-5000:], sorted(miss)[-3000:]
        else:
            try:
                added += _merge(path, _parse(_get(u, r.get("headers")), r), r.get("key"))
            except Exception as e:
                errs.append(str(e)[:200])
    prev_files = dict(s.get("files") or {})
    for f in os.listdir(out_dir):
        if f.endswith(".csv"):
            fp = os.path.join(out_dir, f)
            if os.path.getsize(fp) >= BIG and f in prev_files and r["kind"] != "yahoo" and "{" in str(r.get("url")):
                files[f] = int(prev_files[f]) + int(added)      # 2026-11-29: no line count of a multi-GB file every run
                continue
            try:
                with open(os.path.join(out_dir, f)) as fh:
                    files[f] = sum(1 for _ in fh) - 1
            except Exception:
                pass
    s.update(state="ok" if not errs else ("partial" if added or files else "error"), err="; ".join(errs[:3]),
             added_last=added, files=files, rows=sum(files.values()), folder=f"data_store/scout_data/{rid}/",
             last_run=_now().isoformat()[:16], last_ok=_now().isoformat()[:16] if not errs or added else s.get("last_ok"))
    return s


def tick(force: bool = False) -> dict:
    with _LOCK:
        S["busy"] = True
        st = _load_status()
        st.setdefault("recipes", {})
        try:
            for r in recipes():
                rid = _safe_id(r.get("id"))
                prev = st["recipes"].get(rid, {})
                last = prev.get("last_run")
                every = float(r.get("every_hours") or 24)
                due = force or not last or prev.get("state") in ("invalid", "blocked") \
                    or (_now() - datetime.fromisoformat(last).replace(tzinfo=timezone.utc)).total_seconds() > every * 3600 \
                    or (prev.get("state") == "partial")
                if due:
                    try:
                        st["recipes"][rid] = run_recipe(r, st)
                    except Exception as e:
                        st["recipes"][rid] = {**prev, "state": "error", "err": f"{type(e).__name__}: {e}"[:200], "last_run": _now().isoformat()[:16]}
                    _save_status(st)
            ids = {_safe_id(r.get("id")) for r in recipes()}
            for k in list(st["recipes"]):
                if k not in ids:
                    st["recipes"][k]["state"] = "recipe removed"
            st["safe_hosts"] = sorted(SAFE_HOSTS)
            _save_status(st)
            S["err"] = None
        except Exception as e:
            S["err"] = f"{type(e).__name__}: {e}"[:200]
        finally:
            S["busy"] = False
    return st


def _loop():
    time.sleep(60)
    while True:
        tick()
        time.sleep(TICK)


def start():
    if S.get("thread") and S["thread"].is_alive():
        return
    t = threading.Thread(target=_loop, name="scoutdata", daemon=True)
    S["thread"] = t
    t.start()


def status() -> dict:
    st = _load_status()
    st["running"] = bool(S.get("thread") and S["thread"].is_alive())
    st["busy"], st["loop_err"] = S.get("busy"), S.get("err")
    st["safe_hosts"] = sorted(SAFE_HOSTS)
    return st
