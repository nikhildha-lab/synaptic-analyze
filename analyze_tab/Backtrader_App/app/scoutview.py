"""SCOUT TAB (2026-11-18, Nikhil: "create a tab for scout - I need to see what and from where it's taking").
Read only. Joins the Strategy Scout's idea cards (docs/kairos/scout/<date>.md), its hand-off rows in the Researcher's
registry (app/agents/registry.csv, source "Scout: ..."), the Researcher's verdicts on them, and the topic rotation
(docs/kairos/scout-topics.md), and the data recipes the Scout wrote for missing data (app/scoutdata.py status). Writes nothing.
2026-11-18 (Nikhil: "prepare the logic to read from portal"): full rules per card (Entry / Stop Loss / Target / Exit ...) + data recipes."""
from __future__ import annotations

import csv
import glob
import json
import os
import re
import time
from urllib.parse import urlparse

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
CARDS = os.path.join(ROOT, "docs", "kairos", "scout")
TOPICS = os.path.join(ROOT, "docs", "kairos", "scout-topics.md")
REG = os.path.join(ROOT, "app", "agents", "registry.csv")
_C = {"t": 0, "v": None}
URL = re.compile(r"https?://[^\s)\]>\"'|,]+")
SID = re.compile(r"\bS\d{6}-\d+\b")


RULE_FIELDS = [("Idea", ("idea", "logic", "why it might work")), ("Signal", ("signal", "rules")), ("Entry", ("entry",)),
               ("Stop Loss", ("stop loss", "stop")), ("Target", ("target",)), ("Exit", ("exit", "time stop")),
               ("Position Size", ("position size", "position", "size")), ("Filters", ("filters", "filter")),
               ("Timeframe", ("timeframe",)), ("Costs", ("costs",)), ("Settings", ("settings",)),
               ("Weaknesses", ("weaknesses", "risks")), ("Code", ("code",))]


def _recipes():
    try:
        import scoutdata
        st = scoutdata.status()
        files = {r.get("id"): r for r in scoutdata.recipes()}
        out = {}
        for rid, r in files.items():
            s = (st.get("recipes") or {}).get(scoutdata._safe_id(rid), {})
            src = r.get("url") or ("Yahoo: " + ", ".join(map(str, r.get("symbols") or [])))
            out[rid] = {"id": rid, "title": r.get("title", ""), "why": r.get("why", ""), "kind": r.get("kind"), "source": str(src)[:200],
                        "state": s.get("state") or ("problem" if scoutdata.check(r) else "waiting for first run"),
                        "err": s.get("err") or scoutdata.check(r), "rows": s.get("rows"), "files": s.get("files"),
                        "folder": s.get("folder"), "last_run": s.get("last_run"), "last_ok": s.get("last_ok"), "every_hours": r.get("every_hours", 24)}
        return out, {"running": st.get("running"), "busy": st.get("busy"), "safe_hosts": st.get("safe_hosts"), "at": st.get("at")}
    except Exception as e:
        return {}, {"error": f"{type(e).__name__}: {e}"[:200]}


def _site(u):
    h = urlparse(u).netloc.lower()
    return h[4:] if h.startswith("www.") else h


def _field(txt, *names):
    for n in names:
        m = re.search(r"(?im)^\s*[-*]?\s*\**" + n + r"\**\s*[:\-]\s*(.+)$", txt)
        if m:
            return m.group(1).strip().strip("*").strip()
    return ""


def _cards():
    out = []
    for f in sorted(glob.glob(os.path.join(CARDS, "*.md"))):
        day = os.path.basename(f)[:-3]
        if day.startswith("_"):
            continue                                            # _run_status.md is the run report, not cards
        txt = open(f, encoding="utf-8", errors="ignore").read()
        parts = re.split(r"(?m)^(#{2,3} .+)$", txt)
        for i in range(1, len(parts), 2):
            head, body = parts[i].lstrip("#").strip(), parts[i + 1] if i + 1 < len(parts) else ""
            blk = head + "\n" + body
            sid = (SID.findall(blk) or [""])[0]
            if not sid and not URL.search(blk):
                continue                                        # a heading that is not an idea card
            links = list(dict.fromkeys(URL.findall(blk)))
            out.append({"day": day, "id": sid, "title": re.sub(r"^\s*" + re.escape(sid) + r"\s*[-:·]*\s*", "", head) if sid else head,
                        "topic": _field(blk, "topic"), "links": links[:8], "sites": sorted(set(_site(u) for u in links)),
                        "claims": _field(blk, "author claims", "claims", "what the author claims", "author's claims")[:400],
                        "markets": _field(blk, "markets", "market")[:200], "data": _field(blk, "data")[:160],
                        "rules": {k: _field(blk, *n)[:500] for k, n in RULE_FIELDS if _field(blk, *n)},
                        "recipe": _field(blk, "data recipe", "recipe")[:200],
                        "text": blk.strip()[:4000]})
    return out


def _registry():
    try:
        rows = list(csv.DictReader(open(REG, encoding="utf-8")))
    except Exception:
        return [], {}
    scout = [r for r in rows if (r.get("source") or "").lower().startswith("scout")]
    by = {}
    for r in scout:
        sid = (SID.findall(r.get("idea") or "") or [""])[0]
        _sre = re.compile(re.escape(sid) + r"(?![0-9])") if sid else None   # 2026-11-23 fix: S261123-1 must not match S261123-10..19
        later = [x for x in rows if sid and _sre.search(x.get("idea") or "") and x is not r]
        # 2026-11-21 (Nikhil: "so nothing goes to Kairos Lab??"): the LATEST check counts. A later confirmation row
        # (out of sample, vs random) overrides the first verdict; the first one is kept as first_verdict.
        lat = [x for x in later if (x.get("verdict") or "").strip()]
        final = (lat[-1].get("verdict") if lat else r.get("verdict")) or ""
        by[sid or r["idea"]] = {"idea": r.get("idea"), "date": r.get("date"), "source": r.get("source"), "market": r.get("market"),
                                "verdict": final, "first_verdict": r.get("verdict"),
                                "final_from": (lat[-1].get("idea") if lat else None),
                                "pf": r.get("pf_or_sharpe"), "notes": (r.get("notes") or "")[:600],
                                "findings": r.get("findings"), "later": [{"idea": x.get("idea"), "verdict": x.get("verdict")} for x in later][-3:]}
    return scout, by


def _topics():
    if not os.path.exists(TOPICS):
        return [], []
    txt = open(TOPICS, encoding="utf-8", errors="ignore").read()
    sec, tops = "", []
    for line in txt.splitlines():
        m = re.match(r"^## ([A-F])\. (.+)$", line)
        if m:
            sec = f"{m.group(1)}. {m.group(2)}"; continue
        m = re.match(r"^([A-F]\d+)\s+(.+)$", line)
        if m:
            tops.append({"id": m.group(1), "section": sec, "text": m.group(2).strip()})
    last = []
    if "## Last searched" in txt:
        for line in txt.split("## Last searched", 1)[1].splitlines():
            c = [x.strip() for x in line.strip().strip("|").split("|")]
            if len(c) >= 2 and c[0] and not c[0].startswith("-") and c[0].lower() != "topic":
                last.append({"topic": c[0], "date": c[1], "ideas": c[2] if len(c) > 2 else ""})
    seen = {}
    for x in last:
        k = (re.match(r"([A-F]\d+)", x["topic"]) or [None, None])[1] if re.match(r"([A-F]\d+)", x["topic"]) else x["topic"]
        seen[k] = max(seen.get(k, ""), x["date"])
    for t in tops:
        t["last"] = seen.get(t["id"], "")
    return tops, last


def _lab_rows() -> list:
    """2026-11-21: Kairos Lab's own result file (app/fwdlab.py writes it) - which Scout ideas it holds and their status."""
    try:
        return json.load(open(os.path.join(ROOT, "data_store", "livedesk", "fwdlab", "summary.json"))).get("table") or []
    except Exception:
        return []


def _lab_status(rows: list, sid: str) -> dict | None:
    mine = [x for x in rows if str(x.get("sid") or "").split("@")[0].startswith(sid)]
    if not mine:
        return {"in_lab": False, "n": 0, "status": {}, "live": 0}
    st = {}
    for x in mine:
        st[x.get("status") or "?"] = st.get(x.get("status") or "?", 0) + 1
    live = sum(v for k, v in st.items() if k in ("Forward", "Watch", "Graduate"))
    return {"in_lab": True, "n": len(mine), "status": st, "live": live}


def build():
    if _C["v"] and time.time() - _C["t"] < 20:
        return _C["v"]
    cards = _cards()
    scout_rows, reg = _registry()
    tops, last = _topics()
    recs, reader = _recipes()
    lab = _lab_rows()
    for c in cards:
        r = reg.get(c["id"]) if c["id"] else None
        c["researcher"] = r
        c["data_recipe"] = recs.get(c["id"]) if c["id"] else None
        c["lab"] = _lab_status(lab, c["id"]) if c["id"] else None
    ids = {c["id"] for c in cards if c["id"]}
    orphans = [v for k, v in reg.items() if k not in ids]        # registry rows with no card (should not happen)
    sites = {}
    for c in cards:
        for s in c["sites"] or ["(no link)"]:
            sites[s] = sites.get(s, 0) + 1
    for r in scout_rows:                                         # the registry's "Scout: <site> - <link>" as a second source of truth
        m = re.match(r"(?i)scout:\s*([^-]+?)\s+-", r.get("source") or "")
        if m and not cards:
            sites[m.group(1).strip()] = sites.get(m.group(1).strip(), 0) + 1
    v = [ (c.get("researcher") or {}).get("verdict") or "" for c in cards ]
    tally = {"filed": len(cards), "days": len({c["day"] for c in cards}), "queued": sum(1 for x in v if x.upper().startswith("QUEUED")),
             "tested": sum(1 for x in v if x and not x.upper().startswith("QUEUED")),
             "passed": sum(1 for x in v if x.upper().startswith(("PASS", "PROVISIONAL"))), "failed": sum(1 for x in v if x.upper().startswith("FAIL"))}
    lock = os.path.join(ROOT, "data_store", "research", "scout.lock")
    td = sorted(glob.glob(os.path.join(ROOT, "_to_delete", "*scout*")) + glob.glob(os.path.join(ROOT, "_to_delete", "*", "*scout*")))
    rs = os.path.join(CARDS, "_run_status.md")
    run_report = open(rs, encoding="utf-8", errors="ignore").read()[-1500:] if os.path.exists(rs) else ""
    run_report_at = time.strftime("%Y-%m-%d %H:%M", time.localtime(os.path.getmtime(rs))) if run_report else ""
    status = {"run_report": run_report, "run_report_at": run_report_at, "lock_now": os.path.exists(lock), "last_run_lock": os.path.basename(td[-1]) if td else "",
              "last_card_day": max([c["day"] for c in cards], default=""), "topics_searched": len([t for t in tops if t["last"]]), "topics_total": len(tops),
              "never_filed": not cards and not scout_rows}
    v = {"ok": True, "at": time.strftime("%Y-%m-%d %H:%M:%S"), "cards": cards[::-1], "orphans": orphans, "sites": sorted(sites.items(), key=lambda x: -x[1]),
         "topics": tops, "last": last, "tally": tally, "status": status, "recipes": list(recs.values()), "reader": reader,
         "how": "Read only: docs/kairos/scout/*.md (idea cards), app/agents/registry.csv (Scout rows + Researcher verdicts), docs/kairos/scout-topics.md."}
    _C.update(t=time.time(), v=v)
    return v
