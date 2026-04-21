"""
py_scanner.py — Pure-Python job scanner
========================================
Hits Greenhouse, Ashby, and Lever public APIs directly.
No Node.js, no Playwright required. Works on Render and locally.

Usage:
    from py_scanner import scan_all
    for event in scan_all(portals_path, filters):
        # event is a dict: {type, ...}

Event types:
    {"type": "start",    "total": N}
    {"type": "progress", "company": "...", "slug": "...", "status": "scanning"}
    {"type": "found",    "company": "...", "title": "...", "url": "...", "location": "...", "source": "greenhouse|ashby|lever"}
    {"type": "done",     "company": "...", "found": N}
    {"type": "error",    "company": "...", "msg": "..."}
    {"type": "summary",  "total_found": N, "companies_scanned": N}
"""

import re
import time
from urllib.parse import urlparse

import requests

TIMEOUT = 10  # seconds per API call

# ── Title filter ──────────────────────────────────────────────────────────────

def _matches_filter(title: str, positive: list, negative: list) -> bool:
    t = title.lower()
    if any(neg.lower() in t for neg in negative):
        return False
    return any(pos.lower() in t for pos in positive)

# ── API scrapers ──────────────────────────────────────────────────────────────

def _scan_greenhouse(slug: str, api_url: str, positive: list, negative: list):
    """Hit the Greenhouse boards API and yield matching jobs."""
    try:
        r = requests.get(api_url, timeout=TIMEOUT, headers={"User-Agent": "career-ops/1.0"})
        r.raise_for_status()
        jobs = r.json().get("jobs", [])
        found = []
        for job in jobs:
            title = job.get("title", "")
            if _matches_filter(title, positive, negative):
                found.append({
                    "title":    title,
                    "url":      job.get("absolute_url", ""),
                    "location": job.get("location", {}).get("name", ""),
                    "source":   "greenhouse",
                })
        return found, None
    except requests.exceptions.Timeout:
        return [], "Timeout after 10s"
    except requests.exceptions.HTTPError as e:
        return [], f"HTTP {e.response.status_code}"
    except Exception as e:
        return [], str(e)[:80]


def _ashby_slug(careers_url: str) -> str:
    """Extract Ashby org slug from careers URL like https://jobs.ashbyhq.com/elevenlabs"""
    path = urlparse(careers_url).path.strip("/")
    return path.split("/")[0] if path else ""


def _scan_ashby(company_name: str, careers_url: str, positive: list, negative: list):
    """Hit the Ashby posting API and yield matching jobs."""
    slug = _ashby_slug(careers_url)
    if not slug:
        return [], "Could not extract Ashby slug"
    api_url = f"https://api.ashbyhq.com/posting-api/job-board/{slug}"
    try:
        r = requests.get(api_url, timeout=TIMEOUT, headers={"User-Agent": "career-ops/1.0"})
        r.raise_for_status()
        postings = r.json().get("jobPostings", [])
        found = []
        for job in postings:
            if not job.get("isListed", True):
                continue
            title = job.get("title", "")
            if _matches_filter(title, positive, negative):
                found.append({
                    "title":    title,
                    "url":      job.get("externalLink", job.get("jobUrl", "")),
                    "location": job.get("location", job.get("locationName", "")),
                    "source":   "ashby",
                })
        return found, None
    except requests.exceptions.Timeout:
        return [], "Timeout after 10s"
    except requests.exceptions.HTTPError as e:
        return [], f"HTTP {e.response.status_code}"
    except Exception as e:
        return [], str(e)[:80]


def _lever_slug(careers_url: str) -> str:
    """Extract Lever slug from https://jobs.lever.co/company"""
    path = urlparse(careers_url).path.strip("/")
    return path.split("/")[0] if path else ""


def _scan_lever(company_name: str, careers_url: str, positive: list, negative: list):
    """Hit the Lever postings API and yield matching jobs."""
    slug = _lever_slug(careers_url)
    if not slug:
        return [], "Could not extract Lever slug"
    api_url = f"https://api.lever.co/v0/postings/{slug}?mode=json"
    try:
        r = requests.get(api_url, timeout=TIMEOUT, headers={"User-Agent": "career-ops/1.0"})
        r.raise_for_status()
        postings = r.json()
        if not isinstance(postings, list):
            return [], "Unexpected Lever API response"
        found = []
        for job in postings:
            title = job.get("text", "")
            if _matches_filter(title, positive, negative):
                found.append({
                    "title":    title,
                    "url":      job.get("hostedUrl", ""),
                    "location": job.get("categories", {}).get("location", ""),
                    "source":   "lever",
                })
        return found, None
    except requests.exceptions.Timeout:
        return [], "Timeout after 10s"
    except requests.exceptions.HTTPError as e:
        return [], f"HTTP {e.response.status_code}"
    except Exception as e:
        return [], str(e)[:80]


# ── Portal config loader ───────────────────────────────────────────────────────

def _load_portals(portals_path: str) -> dict:
    """Load portals.yml using PyYAML if available, else regex fallback."""
    try:
        import yaml
        with open(portals_path, encoding="utf-8") as f:
            return yaml.safe_load(f)
    except ImportError:
        pass
    # Minimal regex fallback (no PyYAML)
    text = open(portals_path, encoding="utf-8").read()
    positive = re.findall(r'positive:\s*\n((?:\s+-\s+"[^"]+"\s*\n)+)', text)
    negative = re.findall(r'negative:\s*\n((?:\s+-\s+"[^"]+"\s*\n)+)', text)
    pos_kws = re.findall(r'"([^"]+)"', positive[0]) if positive else []
    neg_kws = re.findall(r'"([^"]+)"', negative[0]) if negative else []

    companies = []
    for block in re.finditer(
        r'-\s+name:\s+(.+?)\n(?:.*?)careers_url:\s*(\S+)(?:.*?)(?:api:\s*(\S+))?\n',
        text, re.S
    ):
        companies.append({
            "name": block.group(1).strip(),
            "careers_url": block.group(2).strip(),
            "api": block.group(3).strip() if block.group(3) else None,
            "enabled": True,
        })
    return {
        "title_filter": {"positive": pos_kws, "negative": neg_kws},
        "tracked_companies": companies,
    }


# ── Main scan generator ───────────────────────────────────────────────────────

def scan_all(portals_path: str, max_companies: int = 0):
    """
    Generator — yields scan events.
    Scans all enabled companies that have a supported API.
    max_companies=0 means no limit.
    """
    try:
        config = _load_portals(portals_path)
    except FileNotFoundError:
        yield {"type": "error", "company": "config", "msg": "portals.yml not found"}
        return
    except Exception as e:
        yield {"type": "error", "company": "config", "msg": f"Could not load portals.yml: {e}"}
        return

    flt     = config.get("title_filter", {})
    positive = flt.get("positive", [])
    negative = flt.get("negative", [])
    companies = [c for c in config.get("tracked_companies", []) if c.get("enabled", True)]

    # Determine which companies we can scan via API (no Playwright needed)
    scannable = []
    for c in companies:
        url = c.get("careers_url", "")
        api = c.get("api", "")
        if api and "greenhouse" in api:
            scannable.append((c, "greenhouse"))
        elif "ashbyhq.com" in url:
            scannable.append((c, "ashby"))
        elif "lever.co" in url:
            scannable.append((c, "lever"))
        # websearch-only companies are skipped (require Playwright/WebSearch)

    if max_companies > 0:
        scannable = scannable[:max_companies]

    yield {"type": "start", "total": len(scannable), "skipped": len(companies) - len(scannable)}

    total_found = 0
    for company, method in scannable:
        name = company.get("name", "Unknown")
        url  = company.get("careers_url", "")
        api  = company.get("api", "")

        yield {"type": "progress", "company": name, "method": method}

        if method == "greenhouse":
            jobs, err = _scan_greenhouse(name, api, positive, negative)
        elif method == "ashby":
            jobs, err = _scan_ashby(name, url, positive, negative)
        elif method == "lever":
            jobs, err = _scan_lever(name, url, positive, negative)
        else:
            continue

        if err:
            yield {"type": "error", "company": name, "msg": err}
            continue

        for job in jobs:
            total_found += 1
            yield {"type": "found", "company": name, **job}

        yield {"type": "done", "company": name, "found": len(jobs)}
        time.sleep(0.1)  # be polite to APIs

    yield {"type": "summary", "total_found": total_found, "companies_scanned": len(scannable)}
