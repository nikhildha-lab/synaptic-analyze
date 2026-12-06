"""FEATURE LOG for the Main tab (2026-11-21, Nikhil: "Display feature list and status in a new tab as Main").

Reads docs/FEATURE_LOG.md (one table row per feature) and adds a status to each row:
  Removed        - the row itself is a removal
  Removed Later  - the feature was taken out afterwards (the row says "removed ...")
  Fixed          - a bug fix
  Check          - a file the row names (app/..., tools/..., docs/...) is no longer there
  Live           - everything the row names is in place
Plus whether the backup folder exists, and the backup folders that have no row yet (same rule as tools/featurelog_check.py).
Served by livedesk at /api/livedesk/features. Read only.
"""
from __future__ import annotations

import os
import re
import time

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
LOG = os.path.join(ROOT, "docs", "FEATURE_LOG.md")
BACKUPS = os.path.join(ROOT, "_archive", "2026-11-03", "backups")
SKIP = {"researcher", "researcher_b", "scout", "git_checkin"}
_C: dict = {}


def _rows(text):
    out = []
    for ln in text.splitlines():
        if not re.match(r"\|\s*\d{4}-\d\d-\d\d\s*\|", ln):
            continue
        c = [x.strip() for x in ln.strip().strip("|").split("|")]
        if len(c) < 7:
            continue
        out.append({"date": c[0], "type": c[1], "area": c[2], "feature": c[3], "what": c[4], "files": c[5], "backup": c[6]})
    return out


def _status(r):
    if r["type"] == "Removed":
        return "Removed", ""
    if re.search(r"\(removed|removed \d|\bremoved later\b", r["what"], re.I):
        return "Removed Later", ""
    missing = []
    for f in re.findall(r"\b((?:app|tools|docs|dashboard)/[\w./-]+\.(?:py|md|html|js|json|csv))", r["files"]):
        if not os.path.exists(os.path.join(ROOT, f)):
            missing.append(f)
    if missing:
        return "Check", "missing: " + ", ".join(missing)
    if r["type"] == "Fix":
        return "Fixed", ""
    return "Live", ""


def _backup_ok(r):
    b = r["backup"]
    if not b or b in ("–", "-"):
        return None
    first = b.split(",")[0].strip()
    return os.path.isdir(os.path.join(BACKUPS, first))


def _unlogged(text, rows):
    try:
        names = sorted(os.listdir(BACKUPS))
    except Exception:
        return []
    miss = []
    for name in names:
        m = re.match(r"(\d{4}-\d\d-\d\d)_(.+)$", name)
        if not m or m.group(2) in SKIP:
            continue
        date, topic = m.groups()
        last = re.split(r"[_-]", topic)[-1]
        rr = [r for r in text.splitlines() if r.startswith(f"| {date} ")]
        if not (name in text or any(f"_{topic}" in r or f"-{topic}" in r or f"_{last}" in r or f"-{last}" in r for r in rr)):
            miss.append(name)
    return miss


def build() -> dict:
    try:
        mt = os.path.getmtime(LOG)
    except Exception:
        return {"ok": False, "error": "docs/FEATURE_LOG.md not found"}
    if _C.get("mt") == mt and time.time() - _C.get("t", 0) < 30:
        return _C["res"]
    text = open(LOG, encoding="utf-8").read()
    rows = _rows(text)
    for r in rows:
        r["status"], r["status_note"] = _status(r)
        r["backup_ok"] = _backup_ok(r)
    cnt = lambda k: {v: sum(1 for r in rows if r[k] == v) for v in sorted({r[k] for r in rows})}
    days = {}
    for r in rows:
        days[r["date"]] = days.get(r["date"], 0) + 1
    res = {"ok": True, "rows": rows, "n": len(rows), "by_status": cnt("status"), "by_type": cnt("type"),
           "by_day": dict(sorted(days.items())), "first": min(days) if days else None, "last": max(days) if days else None,
           "unlogged": _unlogged(text, rows), "updated": time.strftime("%Y-%m-%d %H:%M", time.localtime(mt)),
           "source": "docs/FEATURE_LOG.md"}
    _C.update(mt=mt, t=time.time(), res=res)
    return res


def api(q=None):
    return build()
