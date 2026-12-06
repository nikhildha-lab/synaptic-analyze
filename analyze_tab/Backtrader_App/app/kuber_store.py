"""
Kuber AI - local data store (2026-11-14, moved here from the claude.ai AI Investor page).

One JSON file per document:  data_store/kuber/db/<collection>/<doc_id>.json
    {"version": 3, "updated": "2026-11-14T13:05:00+05:30", "data": {...}}

Used by app/kuber_web.py (the Kuber AI tab) and scripts/kuber_db.py (the scheduled tasks).
Every write can be pinned with if_version: if the document changed since it was read, nothing is written.
Writes are atomic (temp file + os.replace), so a reader never sees half a file.
Paper portfolios only. Nothing here places orders.
"""
from __future__ import annotations

import json
import os
import re
import tempfile
from datetime import datetime, timedelta, timezone

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
DB = os.path.join(ROOT, "data_store", "kuber", "db")
IST = timezone(timedelta(hours=5, minutes=30))
_SEG = re.compile(r"^[A-Za-z0-9_\-.~:@+&]{1,200}$")


class Conflict(Exception):
    """The document changed since it was read (if_version did not match)."""


def _now() -> str:
    return datetime.now(IST).isoformat(timespec="seconds")


def _check(seg: str, what: str) -> str:
    seg = str(seg)
    if not _SEG.match(seg) or seg in (".", ".."):
        raise ValueError(f"bad {what}: {seg!r}")
    return seg


def _path(coll: str, doc_id: str) -> str:
    return os.path.join(DB, _check(coll, "collection"), _check(doc_id, "doc id") + ".json")


def _read(p: str):
    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return None


def _write_atomic(p: str, obj) -> None:
    os.makedirs(os.path.dirname(p), exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(p), prefix=".tmp-", suffix=".json")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(obj, f, ensure_ascii=False, indent=1, default=str)
        os.replace(tmp, p)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def collections() -> list[str]:
    if not os.path.isdir(DB):
        return []
    return sorted(d for d in os.listdir(DB) if os.path.isdir(os.path.join(DB, d)) and _SEG.match(d))


def get(coll: str, doc_id: str):
    rec = _read(_path(coll, doc_id))
    if rec is None:
        return None
    return {"id": doc_id, "version": rec.get("version", 1), "updated": rec.get("updated"), "data": rec.get("data", {})}


def list_docs(coll: str) -> list[dict]:
    d = os.path.join(DB, _check(coll, "collection"))
    if not os.path.isdir(d):
        return []
    out = []
    for name in sorted(os.listdir(d)):
        if not name.endswith(".json") or name.startswith("."):
            continue
        rec = _read(os.path.join(d, name))
        if rec is not None:
            out.append({"id": name[:-5], "version": rec.get("version", 1), "updated": rec.get("updated"), "data": rec.get("data", {})})
    return out


def dump_all() -> dict:
    """Every collection: {coll: {doc_id: {"version": n, "data": {...}}}}"""
    return {c: {d["id"]: {"version": d["version"], "data": d["data"]} for d in list_docs(c)} for c in collections()}


def _strip_deletes(obj):
    if isinstance(obj, dict):
        return {k: _strip_deletes(v) for k, v in obj.items() if not (isinstance(v, dict) and v.get("__delete__") is True)}
    if isinstance(obj, list):
        return [_strip_deletes(v) for v in obj]
    return obj


def _merge(base: dict, patch: dict) -> dict:
    """update: top-level fields replace the old ones; a nested dict is merged the same way;
    a field written as {"__delete__": true} is removed (at any depth)."""
    out = dict(base)
    for k, v in patch.items():
        if isinstance(v, dict) and v.get("__delete__") is True:
            out.pop(k, None)
        elif isinstance(v, dict) and isinstance(out.get(k), dict) and any(isinstance(x, dict) and x.get("__delete__") is True for x in v.values()):
            out[k] = _merge(out[k], v)
        else:
            out[k] = _strip_deletes(v)
    return out


def _plan(op: str, coll: str, doc_id: str, data=None, if_version=None):
    """Check one write and work out the new record, without writing. Returns (path, new_record or None for delete)."""
    if op not in ("set", "update", "delete"):
        raise ValueError(f"bad op: {op!r}")
    p = _path(coll, doc_id)
    cur = _read(p)
    if cur is not None and if_version is None:
        raise Conflict(f"{coll}/{doc_id} already exists (version {cur.get('version', 1)}): pass if_version")
    if if_version is not None:
        have = None if cur is None else cur.get("version", 1)
        if have != int(if_version):
            raise Conflict(f"{coll}/{doc_id} is at version {have}, not {if_version}: read it again")
    if op == "delete":
        if cur is None:
            raise KeyError(f"{coll}/{doc_id} not found")
        return p, None
    if not isinstance(data, dict):
        raise ValueError("data must be a JSON object")
    if op == "update":
        if cur is None:
            raise KeyError(f"{coll}/{doc_id} not found (use set to create it)")
        new = _merge(cur.get("data", {}), data)
    else:
        new = _strip_deletes(data)
    return p, {"version": (cur.get("version", 1) + 1) if cur else 1, "updated": _now(), "data": new}


def write(op: str, coll: str, doc_id: str, data=None, if_version=None) -> dict:
    p, rec = _plan(op, coll, doc_id, data, if_version)
    if rec is None:
        os.unlink(p)
        return {"id": doc_id, "deleted": True}
    _write_atomic(p, rec)
    return {"id": doc_id, "version": rec["version"]}


def batch(writes: list[dict]) -> list[dict]:
    """All or nothing: every write is checked first; only if all pass are they applied."""
    if not isinstance(writes, list) or not writes:
        raise ValueError("writes must be a non-empty list")
    if len(writes) > 200:
        raise ValueError("at most 200 writes per batch")
    seen, plans = set(), []
    for i, w in enumerate(writes):
        key = (w.get("collection"), w.get("doc_id"))
        if key in seen:
            raise ValueError(f"write {i}: {key[0]}/{key[1]} appears twice in one batch")
        seen.add(key)
        try:
            plans.append((w, *_plan(w.get("op"), w.get("collection"), w.get("doc_id"), w.get("data"), w.get("if_version"))))
        except (Conflict, KeyError, ValueError) as e:
            raise type(e)(f"write {i} ({w.get('op')} {key[0]}/{key[1]}): {e}") from None
    out = []
    for w, p, rec in plans:
        if rec is None:
            os.unlink(p)
            out.append({"collection": w["collection"], "id": w["doc_id"], "deleted": True})
        else:
            _write_atomic(p, rec)
            out.append({"collection": w["collection"], "id": w["doc_id"], "version": rec["version"]})
    return out


def new_id() -> str:
    return "x" + datetime.now(IST).strftime("%Y%m%d%H%M%S%f")
