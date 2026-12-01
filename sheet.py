"""
sheet.py — the job tracker lives in your Google Sheet
======================================================
Reads and writes through the Apps Script web app in integrations/google_sheet_bridge.gs.

Environment (Render → Environment Variables):
    SHEET_WEBAPP_URL   the /exec URL of the deployed Apps Script
    SHEET_TOKEN        the same token you put in the script
    SHEET_VIEW_URL     the normal sheet link, shown inside the app's Tracker tab

Without those (e.g. on your laptop before setup) it falls back to data/tracker.csv with the same columns.
"""

from __future__ import annotations

import csv
import os
import re
import time
from datetime import date
from pathlib import Path

import requests

BASE = Path(__file__).parent
LOCAL = BASE / "data" / "tracker.csv"
COLUMNS = ["Date Applied", "Company", "Role Title", "Job ID / Req #", "Location", "Applied By", "Status",
           "Pay", "Sponsorship", "E-Verify", "Travel Req", "Notes", "Job URL", "Resume Link"]
STATUSES = ["Applied", "Needs you", "Skipped", "Interview", "Offer", "Rejected", "Withdrawn"]

_cache: dict = {}


def configured() -> bool:
    return bool(os.environ.get("SHEET_WEBAPP_URL") and os.environ.get("SHEET_TOKEN"))


def view_url() -> str:
    return os.environ.get("SHEET_VIEW_URL", "")


def embed_url() -> str:
    m = re.search(r"/spreadsheets/d/([A-Za-z0-9_-]+)", view_url())
    return f"https://docs.google.com/spreadsheets/d/{m.group(1)}/edit?rm=minimal" if m else ""


def rows(tab: str = "Job Tracker", max_age: float = 60) -> list[dict]:
    """All rows of one sheet tab (cached for a minute)."""
    hit = _cache.get(tab)
    if hit and time.time() - hit[0] < max_age:
        return hit[1]
    if configured():
        r = requests.get(os.environ["SHEET_WEBAPP_URL"], params={"token": os.environ["SHEET_TOKEN"], "tab": tab}, timeout=60)
        data = r.json()
        if not data.get("ok"):
            raise RuntimeError(f"Google Sheet: {data.get('error')}")
        out = data["rows"]
    else:
        out = list(csv.DictReader(LOCAL.open(encoding="utf-8"))) if LOCAL.exists() else []
    _cache[tab] = (time.time(), out)
    return out


def upsert(row: dict) -> dict:
    """Add a row, or update the existing one for the same Job URL / Job ID / company+role."""
    row = {k: ("" if v is None else str(v)) for k, v in row.items() if k in COLUMNS}
    row.setdefault("Date Applied", date.today().isoformat())
    _cache.clear()
    if configured():
        r = requests.post(os.environ["SHEET_WEBAPP_URL"], json={"token": os.environ["SHEET_TOKEN"], "tab": "Job Tracker", "row": row}, timeout=30)
        return r.json()
    LOCAL.parent.mkdir(exist_ok=True)
    existing = list(csv.DictReader(LOCAL.open(encoding="utf-8"))) if LOCAL.exists() else []
    for e in existing:
        if seen_key(e) & seen_key(row):
            e.update({k: v for k, v in row.items() if v})
            break
    else:
        existing.append({c: row.get(c, "") for c in COLUMNS})
    with LOCAL.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=COLUMNS); w.writeheader(); w.writerows(existing)
    return {"ok": True, "local": True}


def _norm_url(u: str) -> str:
    u = (u or "").strip().lower()
    if not u or u == "n/a":
        return ""
    m = re.search(r"gh_jid=(\d+)|greenhouse\.io/[^/]+/jobs/(\d+)", u)
    if m:
        return "gh:" + (m.group(1) or m.group(2))
    return re.sub(r"[?#].*$", "", u).rstrip("/")


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (s or "").lower()).strip()


def seen_key(r: dict) -> set[str]:
    """Identifiers that mean 'this job is already in the tracker'."""
    keys = set()
    if _norm_url(r.get("Job URL", "")):
        keys.add("url:" + _norm_url(r["Job URL"]))
    jid = (r.get("Job ID / Req #") or "").strip()
    if jid and jid.upper() != "N/A":
        keys.add(f"id:{_norm(r.get('Company', ''))}:{jid.lower()}")
    if r.get("Company") and r.get("Role Title"):
        keys.add(f"role:{_norm(r['Company'])}:{_norm(r['Role Title'])}")
    return keys


def tracked_keys() -> set[str]:
    out: set[str] = set()
    for r in rows():
        out |= seen_key(r)
    return out


def counts() -> dict:
    c: dict = {}
    for r in rows():
        s = (r.get("Status") or "").strip() or "Unknown"
        c[s] = c.get(s, 0) + 1
    return c


def update_exact(tab: str, row_no: int, company: str, fields: dict) -> dict:
    """Change cells on one known row (the bridge refuses if that row's Company no longer matches). Never deletes."""
    _cache.clear()
    r = requests.post(os.environ["SHEET_WEBAPP_URL"], json={"token": os.environ["SHEET_TOKEN"], "tab": tab, "_row": row_no,
                                                            "row": {"Company": company, **fields}}, timeout=60)
    return r.json()


def append_rows(tab: str, rows_: list[dict]) -> dict:
    """Append rows to a tab; the bridge skips Job URLs already in it."""
    _cache.clear()
    r = requests.post(os.environ["SHEET_WEBAPP_URL"], json={"token": os.environ["SHEET_TOKEN"], "tab": tab, "rows": rows_}, timeout=120)
    return r.json()
