"""
py_scanner.py — Pure-Python job scanner with date filtering
============================================================
Hits Greenhouse, Ashby, and Lever public APIs directly.
No Node.js, no Playwright. Works on Render and locally.

Date filtering:
  posted_within_hours=24  → jobs posted in last 24 hours (default)
  posted_within_hours=48  → last 48 hours
  posted_within_hours=0   → all open jobs (no filter)

Event types yielded:
  {"type": "start",    "total": N}
  {"type": "progress", "company": "...", "method": "..."}
  {"type": "found",    "company": "...", "title": "...", "url": "...",
                       "location": "...", "source": "...", "posted": "YYYY-MM-DD"}
  {"type": "done",     "company": "...", "found": N}
  {"type": "skipped",  "company": "...", "reason": "..."}
  {"type": "error",    "company": "...", "msg": "..."}
  {"type": "summary",  "total_found": N, "companies_scanned": N}
"""

import re
import time
from datetime import datetime, timezone, timedelta
from urllib.parse import urlparse

import requests

TIMEOUT = 12  # seconds per API call
HEADERS = {"User-Agent": "punch-resume-builder/1.0 (job-scanner)"}


# ── Date helpers ──────────────────────────────────────────────────────────────

def _parse_iso(s: str) -> datetime | None:
    """Parse ISO 8601 string to UTC datetime. Returns None on failure."""
    if not s:
        return None
    try:
        # Handle both Z and +00:00 suffixes
        s = s.replace("Z", "+00:00")
        return datetime.fromisoformat(s).astimezone(timezone.utc)
    except Exception:
        return None


def _parse_unix_ms(ms) -> datetime | None:
    """Parse Unix millisecond timestamp to UTC datetime."""
    try:
        return datetime.fromtimestamp(int(ms) / 1000, tz=timezone.utc)
    except Exception:
        return None


def _within_hours(dt: datetime | None, hours: int) -> bool:
    """Return True if dt is within the last `hours` hours. Always True if hours=0."""
    if hours == 0 or dt is None:
        return True
    cutoff = datetime.now(tz=timezone.utc) - timedelta(hours=hours)
    return dt >= cutoff


def _fmt_date(dt: datetime | None) -> str:
    if dt is None:
        return ""
    return dt.strftime("%Y-%m-%d")


# ── Title filter ──────────────────────────────────────────────────────────────

def _matches_filter(title: str, positive: list, negative: list) -> bool:
    t = title.lower()
    if any(neg.lower() in t for neg in negative):
        return False
    if not positive:
        return True
    return any(pos.lower() in t for pos in positive)


# ── API scrapers ──────────────────────────────────────────────────────────────

def _scan_greenhouse(slug: str, api_url: str, positive: list, negative: list,
                     within_hours: int):
    try:
        r = requests.get(api_url, timeout=TIMEOUT, headers=HEADERS)
        if r.status_code == 404:
            return [], "404 — slug not found on Greenhouse"
        r.raise_for_status()
        jobs = r.json().get("jobs", [])
        found = []
        for job in jobs:
            title = job.get("title", "")
            if not _matches_filter(title, positive, negative):
                continue
            posted_dt = _parse_iso(job.get("updated_at") or job.get("last_updated"))
            if not _within_hours(posted_dt, within_hours):
                continue
            found.append({
                "title":    title,
                "url":      job.get("absolute_url", ""),
                "location": job.get("location", {}).get("name", ""),
                "source":   "greenhouse",
                "posted":   _fmt_date(posted_dt),
            })
        return found, None
    except requests.exceptions.Timeout:
        return [], f"Timeout after {TIMEOUT}s"
    except requests.exceptions.HTTPError as e:
        return [], f"HTTP {e.response.status_code}"
    except Exception as e:
        return [], str(e)[:100]


def _scan_ashby(company_name: str, careers_url: str, positive: list, negative: list,
                within_hours: int):
    slug = urlparse(careers_url).path.strip("/").split("/")[0]
    if not slug:
        return [], "Could not extract Ashby slug"
    api_url = f"https://api.ashbyhq.com/posting-api/job-board/{slug}"
    try:
        r = requests.get(api_url, timeout=TIMEOUT, headers=HEADERS)
        if r.status_code == 404:
            return [], f"404 — '{slug}' not found on Ashby"
        r.raise_for_status()
        postings = r.json().get("jobPostings", [])
        found = []
        for job in postings:
            if not job.get("isListed", True):
                continue
            title = job.get("title", "")
            if not _matches_filter(title, positive, negative):
                continue
            posted_dt = _parse_iso(job.get("publishedDate") or job.get("updatedAt"))
            if not _within_hours(posted_dt, within_hours):
                continue
            found.append({
                "title":    title,
                "url":      job.get("externalLink") or job.get("jobUrl", ""),
                "location": job.get("location") or job.get("locationName", ""),
                "source":   "ashby",
                "posted":   _fmt_date(posted_dt),
            })
        return found, None
    except requests.exceptions.Timeout:
        return [], f"Timeout after {TIMEOUT}s"
    except requests.exceptions.HTTPError as e:
        return [], f"HTTP {e.response.status_code}"
    except Exception as e:
        return [], str(e)[:100]


def _scan_lever(company_name: str, careers_url: str, positive: list, negative: list,
                within_hours: int):
    slug = urlparse(careers_url).path.strip("/").split("/")[0]
    if not slug:
        return [], "Could not extract Lever slug"
    api_url = f"https://api.lever.co/v0/postings/{slug}?mode=json"
    try:
        r = requests.get(api_url, timeout=TIMEOUT, headers=HEADERS)
        if r.status_code == 404:
            return [], f"404 — '{slug}' not found on Lever"
        r.raise_for_status()
        postings = r.json()
        if not isinstance(postings, list):
            return [], "Unexpected Lever API response"
        found = []
        for job in postings:
            title = job.get("text", "")
            if not _matches_filter(title, positive, negative):
                continue
            posted_dt = _parse_unix_ms(job.get("createdAt"))
            if not _within_hours(posted_dt, within_hours):
                continue
            found.append({
                "title":    title,
                "url":      job.get("hostedUrl", ""),
                "location": job.get("categories", {}).get("location", ""),
                "source":   "lever",
                "posted":   _fmt_date(posted_dt),
            })
        return found, None
    except requests.exceptions.Timeout:
        return [], f"Timeout after {TIMEOUT}s"
    except requests.exceptions.HTTPError as e:
        return [], f"HTTP {e.response.status_code}"
    except Exception as e:
        return [], str(e)[:100]


# ── Portal config loader ───────────────────────────────────────────────────────

def _load_portals(portals_path: str) -> dict:
    try:
        import yaml
        with open(portals_path, encoding="utf-8") as f:
            return yaml.safe_load(f)
    except ImportError:
        pass
    # Minimal regex fallback (no PyYAML installed)
    text = open(portals_path, encoding="utf-8").read()
    pos = re.findall(r'- "([^"]+)"', re.search(r'positive:(.*?)negative:', text, re.S).group(1) if re.search(r'positive:(.*?)negative:', text, re.S) else "")
    neg = re.findall(r'- "([^"]+)"', re.search(r'negative:(.*?)(?:tracked_companies|$)', text, re.S).group(1) if re.search(r'negative:(.*?)(?:tracked_companies|$)', text, re.S) else "")
    return {"title_filter": {"positive": pos, "negative": neg}, "tracked_companies": []}


# ── Main scan generator ───────────────────────────────────────────────────────

def scan_all(portals_path: str, posted_within_hours: int = 24):
    """
    Generator — yields scan events.
    posted_within_hours: 24 = today only, 48 = last 2 days, 0 = all open jobs.
    """
    try:
        config = _load_portals(portals_path)
    except FileNotFoundError:
        yield {"type": "error", "company": "config", "msg": "portals.yml not found"}
        return
    except Exception as e:
        yield {"type": "error", "company": "config", "msg": f"Could not load portals.yml: {e}"}
        return

    flt      = config.get("title_filter", {})
    positive = flt.get("positive", [])
    negative = flt.get("negative", [])
    companies = [c for c in config.get("tracked_companies", []) if c.get("enabled", True)]

    # Classify each company by scan method
    scannable = []
    for c in companies:
        url = c.get("careers_url", "")
        api = c.get("api", "")
        if api and "greenhouse.io" in api:
            scannable.append((c, "greenhouse"))
        elif "ashbyhq.com" in url:
            scannable.append((c, "ashby"))
        elif "lever.co" in url:
            scannable.append((c, "lever"))

    hours_label = f"last {posted_within_hours}h" if posted_within_hours else "all open"
    yield {"type": "start", "total": len(scannable), "hours_filter": hours_label}

    total_found = 0
    for company, method in scannable:
        name = company.get("name", "Unknown")
        url  = company.get("careers_url", "")
        api  = company.get("api", "")

        yield {"type": "progress", "company": name, "method": method}

        if method == "greenhouse":
            jobs, err = _scan_greenhouse(name, api, positive, negative, posted_within_hours)
        elif method == "ashby":
            jobs, err = _scan_ashby(name, url, positive, negative, posted_within_hours)
        elif method == "lever":
            jobs, err = _scan_lever(name, url, positive, negative, posted_within_hours)
        else:
            continue

        if err:
            yield {"type": "error", "company": name, "msg": err}
            continue

        for job in jobs:
            total_found += 1
            yield {"type": "found", "company": name, **job}

        yield {"type": "done", "company": name, "found": len(jobs)}
        time.sleep(0.05)

    yield {"type": "summary", "total_found": total_found,
           "companies_scanned": len(scannable)}
