"""2026-11-24 (Nikhil: "the ideas section is not very informative about what is the idea and related details"):
an index of each idea's written rules, from the researchers' frozen-rules files (docs/kairos/research-queue-*.md) and the
result notes in its FINDINGS file. Read only; cached on file times."""
import glob, os, re

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
DOCS = os.path.join(ROOT, "docs", "kairos")
MBS = [os.path.join(os.path.expanduser("~"), "Documents", "MASTER_BACKTESTER"), os.path.normpath(os.path.join(ROOT, "..", "..", "MASTER_BACKTESTER"))]
IDS = r"([A-Z]{1,3}\d{2,6}(?:-\d{1,3})?)[A-Za-z]?"
H_RE = re.compile(r"^(#{2,4})\s+(?:Row \d+ · )?" + IDS + r"\b[\s:·-]*(.*)$")
B_RE = re.compile(r"^\s*[-*]\s+\**" + IDS + r"\b\**[\s:·-]+(.{40,})$")
T_RE = re.compile(r"^\|\s*" + IDS + r"\s*\|")
P_RE = re.compile(r"^\*\*" + IDS + r"\b\s*([^*]{3,160})\*\*\s*(.*)$")
FROZEN = re.compile(r"(?i)frozen[^)\n]{0,40}?(\d{1,2} \w{3} 20\d\d(?: \d{2}:\d{2})?(?: IST)?|20\d\d-\d\d-\d\d(?: \d{2}:\d{2})?(?: IST)?)")
DATE = re.compile(r"(20\d\d-\d\d-\d\d(?: \d{2}:\d{2})?|\d{1,2} \w{3} 20\d\d(?: \d{2}:\d{2})?)")


def _frozen(*parts):
    for p in parts:
        m = FROZEN.search(p or "")
        if m:
            return m.group(1)
    for p in parts:
        if p and "frozen" in p.lower():
            m = DATE.search(p)
            if m:
                return m.group(1)
    return None
_C = globals().get("_C") or {}


def _clean(t):
    t = re.sub(r"\*\*|`", "", t or "")
    return re.sub(r"\s+", " ", t).strip()


def _index():
    files = sorted(glob.glob(os.path.join(DOCS, "research-queue*.md")))
    sig = tuple((f, os.path.getmtime(f)) for f in files)
    if _C.get("sig") == sig:
        return _C["idx"]
    idx = {}
    for f in files:
        try:
            lines = open(f, encoding="utf-8", errors="ignore").read().split("\n")
        except Exception:
            continue
        batch, batch_notes, hdr = "", [], None
        i = 0
        while i < len(lines):
            l = lines[i]
            if l.startswith("## ") and not H_RE.match(l):
                batch, batch_notes, hdr = _clean(l[3:]), [], None
                j = i + 1
                while j < len(lines) and not lines[j].startswith("#") and len(batch_notes) < 8:
                    t = lines[j].strip()
                    if t.startswith(("- **", "-  **", "* **")) or (t.startswith("- ") and ":" in t[:40]):
                        batch_notes.append(_clean(t.lstrip("-* ")))
                    j += 1
                i += 1; continue
            m = H_RE.match(l)
            if m:
                lvl, iid, title = len(m.group(1)), m.group(2), _clean(m.group(3))
                body, j = [], i + 1
                while j < len(lines):
                    n = lines[j]
                    if n.startswith("#") and len(re.match(r"^#+", n).group(0)) <= lvl:
                        break
                    body.append(n); j += 1
                text = "\n".join(body).strip()
                if iid not in idx or idx[iid].get("kind") != "section":
                    idx[iid] = {"kind": "section", "title": title, "text": text[:6000], "frozen": _frozen(l, text[:300], batch),
                                "batch": batch, "batch_notes": batch_notes, "file": os.path.basename(f)}
                i = j; continue
            if l.startswith("|") and "---" in l and i > 0 and lines[i - 1].startswith("|"):
                hdr = [_clean(c) for c in lines[i - 1].strip().strip("|").split("|")]
                i += 1; continue
            m = T_RE.match(l)
            if m and hdr:
                cells = [_clean(c) for c in l.strip().strip("|").split("|")]
                row = {hdr[k]: cells[k] for k in range(min(len(hdr), len(cells))) if k > 0 and cells[k]}
                iid = m.group(1)
                if iid not in idx:
                    idx[iid] = {"kind": "table", "title": row.get("Setup") or row.get("Idea") or "", "table": row,
                                "text": row.get("Rules", ""), "frozen": _frozen(batch), "batch": batch,
                                "batch_notes": batch_notes, "file": os.path.basename(f)}
                i += 1; continue
            m = P_RE.match(l.strip())
            if m and (m.group(1) not in idx or idx[m.group(1)].get("kind") == "bullet"):
                body, j = [m.group(3)], i + 1
                while j < len(lines) and lines[j].strip() and not lines[j].startswith(("#", "**")):
                    body.append(lines[j]); j += 1
                idx[m.group(1)] = {"kind": "section", "title": _clean(m.group(2)), "text": "\n".join(body).strip()[:6000],
                                   "frozen": _frozen(batch), "batch": batch, "batch_notes": batch_notes, "file": os.path.basename(f)}
                i = j; continue
            m = B_RE.match(l)
            if m and m.group(1) not in idx:
                txt = _clean(m.group(2))
                idx[m.group(1)] = {"kind": "bullet", "title": txt.split(":")[0][:120] if ":" in txt[:140] else "", "text": txt[:3000],
                                   "frozen": _frozen(batch), "batch": batch, "batch_notes": batch_notes, "file": os.path.basename(f)}
            i += 1
    _C["sig"], _C["idx"] = sig, idx
    return idx


def desc(iid):
    """one plain line about the idea (for the list)."""
    e = _index().get(iid)
    if not e:
        return ""
    t = e.get("text") or ""
    keep = []
    for ln in t.split("\n"):
        ln = ln.strip()
        if not ln or ln.startswith("|") or re.match(r"(?i)^[-*]\s*\**(source|data|universe|costs?|engine|fills?|split|gauntlet|markets?)\b", ln):
            continue
        keep.append(re.sub(r"^[-*]\s+", "", ln))
    t = _clean(" ".join(keep))
    if e.get("kind") == "table" and e.get("table", {}).get("Rules"):
        t = e["table"]["Rules"]
    s = re.split(r"(?<=[.!?])\s+", t)[0] if t else ""
    return (s[:180] + ("…" if len(s) > 180 else "")) if s else ""


def doc(iid):
    return _index().get(iid)


def findings(iid, paths):
    """lines that mention the idea in its FINDINGS file(s)."""
    out = []
    for p in paths:
        if not p:
            continue
        cand = [p, os.path.join(ROOT, p), os.path.join(DOCS, os.path.basename(p))] + [os.path.join(m, p) for m in MBS] + [os.path.join(m, os.path.basename(p)) for m in MBS]
        f = next((c for c in cand if os.path.isfile(c)), None)
        if not f:
            continue
        try:
            txt = open(f, encoding="utf-8", errors="ignore").read()
        except Exception:
            continue
        hits = [l.strip() for l in txt.split("\n") if re.search(r"\b" + re.escape(iid) + r"\b", l) and len(l.strip()) > 20]
        for h in hits[:6]:
            out.append({"file": os.path.basename(f), "line": _clean(h)[:500]})
        if len(out) >= 8:
            break
    return out
