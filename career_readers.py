"""
career_readers.py — PunchCAREER readers for large-employer career sites (US and Canada)
========================================================================================
Each reader calls the same public endpoint the employer's careers page uses to list its jobs, and returns
job_sources.Job rows. Readers never log in and stop at robots.txt rules (via job_sources._get/_post).

    Oracle Cloud HCM      https://{tenant}.fa.{region}.oraclecloud.com/hcmUI/CandidateExperience/en/sites/{site}
    iCIMS                 https://careers-{company}.icims.com/jobs
    SAP SuccessFactors    career sites with /search/?q= listings (e.g. jobs.sap.com)
    UKG Pro (UltiPro)     https://recruiting.ultipro.com/{tenant}/JobBoard/{board-id}
    Paylocity             https://recruiting.paylocity.com/Recruiting/Jobs/All/{company-id}
    Jobvite               https://jobs.jobvite.com/{company}
    Eightfold             https://{company-careers-host}/careers  (pages backed by /api/apply/v2/jobs)
    Amazon                https://www.amazon.jobs
"""

from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from urllib.parse import urlparse, urljoin

from job_sources import Job, _get, _post, _date

PAGE_LIMIT = 30          # pages per site per scan, keeps one scan polite and fast


def _soup(html: str):
    from bs4 import BeautifulSoup
    return BeautifulSoup(html, "html.parser")


# ── Oracle Cloud HCM (Candidate Experience) ───────────────────────────────────

def fetch_oracle(company: str, careers_url: str, search_terms: list[str] | None = None) -> list[Job]:
    u = urlparse(careers_url)
    m = re.search(r"/sites/([A-Za-z0-9_]+)", u.path)
    site = m.group(1) if m else "CX_1"
    api = f"https://{u.netloc}/hcmRestApi/resources/latest/recruitingCEJobRequisitions"
    out, seen = [], set()
    for kw in (search_terms or [""])[:12] or [""]:
        offset = 0
        for _ in range(PAGE_LIMIT):
            finder = f"findReqs;siteNumber={site},limit=25,offset={offset},sortBy=POSTING_DATES_DESC"
            if kw:
                finder += f',keyword="{kw}"'
            d = _get(api, params={"onlyData": "true", "expand": "requisitionList.secondaryLocations", "finder": finder}).json()
            item = (d.get("items") or [{}])[0]
            reqs = item.get("requisitionList") or []
            for r in reqs:
                if r["Id"] in seen:
                    continue
                seen.add(r["Id"])
                loc = r.get("PrimaryLocation") or ""
                out.append(Job(f"oracle:{u.netloc.split('.')[0]}:{r['Id']}", company, r.get("Title", ""), loc,
                               f"https://{u.netloc}/hcmUI/CandidateExperience/en/sites/{site}/job/{r['Id']}", "oracle",
                               _date(r.get("PostedDate")), department=r.get("Department") or ""))
            offset += 25
            if len(reqs) < 25 or offset >= int(item.get("TotalJobsCount") or 0):
                break
        if not kw:
            break
    return out


# ── iCIMS ─────────────────────────────────────────────────────────────────────

def fetch_icims(company: str, careers_url: str) -> list[Job]:
    u = urlparse(careers_url)
    base = f"https://{u.netloc}"
    out, seen = [], set()
    for page in range(PAGE_LIMIT):
        html = _get(f"{base}/jobs/search", params={"pr": page, "in_iframe": 1}).text
        s = _soup(html)
        links = [a for a in s.select("a[href*='/jobs/']") if re.search(r"/jobs/\d+/", a.get("href", ""))]
        fresh = 0
        for a in links:
            href = a["href"]; jid = re.search(r"/jobs/(\d+)/", href).group(1)
            if jid in seen:
                continue
            seen.add(jid); fresh += 1
            row = a.find_parent("li") or a.parent
            text = re.sub(r"\s+", " ", row.get_text(" | ", strip=True))
            lm = re.search(r"Locations? \| (.+?) \| (?:ID|Title|Category|Posted)", text)
            loc = lm.group(1) if lm else ""
            title = a.get_text(" ", strip=True) or a.get("title", "")
            title = re.sub(r"^\s*Title\s*", "", title)
            out.append(Job(f"icims:{u.netloc}:{jid}", company, title, loc, urljoin(base, href.split("?")[0]), "icims", ""))
        if not fresh:
            break
    return out


# ── SAP SuccessFactors career sites ───────────────────────────────────────────

def fetch_successfactors(company: str, careers_url: str, search_terms: list[str] | None = None) -> list[Job]:
    u = urlparse(careers_url)
    base = f"{u.scheme or 'https'}://{u.netloc}"
    out, seen = [], set()
    for kw in (search_terms or [""])[:12] or [""]:
        for page in range(PAGE_LIMIT):
            html = _get(f"{base}/search/", params={"q": kw, "startrow": page * 25, "sortColumn": "referencedate", "sortDirection": "desc"}).text
            rows = _soup(html).select("tr.data-row")
            for r in rows:
                a = r.select_one("a.jobTitle-link") or r.find("a")
                if not a:
                    continue
                href = a.get("href", ""); jid = (re.search(r"/(\d+)/?$", href) or re.search(r"(\d{5,})", href) or [None, href])[1]
                if jid in seen:
                    continue
                seen.add(jid)
                loc = (r.select_one(".jobLocation") or r.select_one("[class*=location]"))
                when = r.select_one(".jobDate")
                posted = ""
                if when:
                    try:
                        posted = datetime.strptime(when.get_text(strip=True), "%b %d, %Y").strftime("%Y-%m-%d")
                    except ValueError:
                        posted = ""
                out.append(Job(f"successfactors:{u.netloc}:{jid}", company, a.get_text(" ", strip=True),
                               re.sub(r"\s+", " ", loc.get_text(" ", strip=True)) if loc else "", urljoin(base, href),
                               "successfactors", posted))
            if len(rows) < 25:
                break
        if not kw:
            break
    return out


# ── UKG Pro (UltiPro) recruiting ──────────────────────────────────────────────

def fetch_ukg(company: str, careers_url: str) -> list[Job]:
    m = re.search(r"recruiting\d*\.ultipro\.com/([A-Za-z0-9]+)/JobBoard/([0-9a-fA-F-]{36})", careers_url)
    if not m:
        return []
    host = urlparse(careers_url).netloc
    tenant, board = m.groups()
    api = f"https://{host}/{tenant}/JobBoard/{board}/JobBoardView/LoadSearchResults"
    out, skip = [], 0
    for _ in range(PAGE_LIMIT):
        d = _post(api, {"opportunitySearch": {"Top": 50, "Skip": skip, "QueryString": "", "OrderBy": [{"Value": "postedDateDesc", "PropertyName": "PostedDate", "Ascending": False}], "Filters": []}}).json()
        ops = d.get("opportunities") or []
        for o in ops:
            locs = o.get("Locations") or []
            loc = "; ".join(", ".join(x for x in ((l.get("Address") or {}).get("City"), ((l.get("Address") or {}).get("State") or {}).get("Code"), ((l.get("Address") or {}).get("Country") or {}).get("Code")) if x) for l in locs[:3])
            out.append(Job(f"ukg:{tenant}:{o['Id']}", company, o.get("Title", ""), loc,
                           f"https://{host}/{tenant}/JobBoard/{board}/OpportunityDetail?opportunityId={o['Id']}", "ukg", _date(o.get("PostedDate"))))
        skip += 50
        if len(ops) < 50:
            break
    return out


# ── Paylocity ─────────────────────────────────────────────────────────────────

def fetch_paylocity(company: str, careers_url: str) -> list[Job]:
    m = re.search(r"/Jobs/All/([0-9a-fA-F-]{36})", careers_url, re.I)
    if not m:
        return []
    guid = m.group(1)
    html = _get(f"https://recruiting.paylocity.com/Recruiting/Jobs/All/{guid}").text
    pm = re.search(r"window\.pageData\s*=\s*(\{.*?\});\s*\n", html, re.S)
    if not pm:
        return []
    data = json.loads(pm.group(1))
    out = []
    for j in data.get("Jobs") or []:
        loc = j.get("LocationName") or ", ".join(x for x in ((j.get("JobLocation") or {}).get("City"), (j.get("JobLocation") or {}).get("State")) if x)
        out.append(Job(f"paylocity:{guid}:{j['JobId']}", company, j.get("JobTitle", ""), loc,
                       f"https://recruiting.paylocity.com/Recruiting/Jobs/Details/{j['JobId']}", "paylocity", _date(j.get("PublishedDate"))))
    return out


# ── Jobvite ───────────────────────────────────────────────────────────────────

def fetch_jobvite(company: str, careers_url: str) -> list[Job]:
    m = re.search(r"jobs\.jobvite\.com/([A-Za-z0-9_-]+)", careers_url)
    if not m:
        return []
    slug = m.group(1)
    s = _soup(_get(f"https://jobs.jobvite.com/{slug}/jobs/alljobs").text)
    out = []
    for r in s.select("tr"):
        a = r.select_one("td.jv-job-list-name a") or r.select_one("a[href*='/job/']")
        if not a:
            continue
        jid = a["href"].rstrip("/").split("/")[-1]
        loc = r.select_one("td.jv-job-list-location")
        out.append(Job(f"jobvite:{slug}:{jid}", company, a.get_text(" ", strip=True),
                       re.sub(r"\s+", " ", loc.get_text(" ", strip=True)) if loc else "", urljoin("https://jobs.jobvite.com", a["href"]), "jobvite", ""))
    return out


# ── Eightfold career sites ────────────────────────────────────────────────────

def fetch_eightfold(company: str, careers_url: str, search_terms: list[str] | None = None) -> list[Job]:
    u = urlparse(careers_url)
    domain = re.sub(r"^(careers|jobs|apply)\.", "", u.netloc)
    out, seen = [], set()
    for kw in (search_terms or [""])[:12] or [""]:
        start = 0
        for _ in range(PAGE_LIMIT):
            d = _get(f"https://{u.netloc}/api/apply/v2/jobs", params={"domain": domain, "start": start, "num": 50, "query": kw, "sort_by": "timestamp"}).json()
            pos = d.get("positions") or []
            for p in pos:
                if p["id"] in seen:
                    continue
                seen.add(p["id"])
                ts = p.get("t_create")
                out.append(Job(f"eightfold:{domain}:{p['id']}", company, p.get("name", ""), p.get("location", ""),
                               p.get("canonicalPositionUrl") or f"https://{u.netloc}/careers?pid={p['id']}", "eightfold",
                               datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%d") if ts else "",
                               department=p.get("department", "") or ""))
            start += 50
            if len(pos) < 50:
                break
        if not kw:
            break
    return out


# ── Amazon ────────────────────────────────────────────────────────────────────

def fetch_amazon(company: str, careers_url: str, search_terms: list[str] | None = None) -> list[Job]:
    out, seen = [], set()
    for country in ("USA", "CAN"):
        for kw in (search_terms or [""])[:12] or [""]:
            offset = 0
            for _ in range(5):
                d = _get("https://www.amazon.jobs/en/search.json", params={"base_query": kw, "country": country, "result_limit": 100, "offset": offset, "sort": "recent"}).json()
                jobs = d.get("jobs") or []
                for j in jobs:
                    if j["id_icims"] in seen:
                        continue
                    seen.add(j["id_icims"])
                    posted = ""
                    try:
                        posted = datetime.strptime(j.get("posted_date", ""), "%B %d, %Y").strftime("%Y-%m-%d")
                    except ValueError:
                        pass
                    out.append(Job(f"amazon:{j['id_icims']}", company, j.get("title", ""), j.get("normalized_location") or j.get("location", ""),
                                   "https://www.amazon.jobs" + j.get("job_path", ""), "amazon", posted, department=j.get("job_category", "") or ""))
                offset += 100
                if len(jobs) < 100:
                    break
            if not kw:
                break
    return out


# patterns that identify each system from a careers URL or from links inside a careers page
PATTERNS = [
    ("oracle", r"(https://[A-Za-z0-9.-]+\.oraclecloud\.com/hcmUI/CandidateExperience/[A-Za-z_-]+/sites/[A-Za-z0-9_]+)"),
    ("icims", r"(https://[A-Za-z0-9-]+\.icims\.com)"),
    ("ukg", r"(https://recruiting\d*\.ultipro\.com/[A-Za-z0-9]+/JobBoard/[0-9a-fA-F-]{36})"),
    ("paylocity", r"(https://recruiting\.paylocity\.com/Recruiting/Jobs/All/[0-9a-fA-F-]{36})"),
    ("jobvite", r"(https://jobs\.jobvite\.com/[A-Za-z0-9_-]+)"),
    ("amazon", r"(https://www\.amazon\.jobs)"),
]
READERS = {"oracle": fetch_oracle, "icims": fetch_icims, "successfactors": fetch_successfactors, "ukg": fetch_ukg,
           "paylocity": fetch_paylocity, "jobvite": fetch_jobvite, "eightfold": fetch_eightfold, "amazon": fetch_amazon}
SEARCHABLE = {"oracle", "successfactors", "eightfold", "amazon"}   # readers that accept title keywords


def detect_extra(url: str, page_html: str | None) -> tuple[str, str] | None:
    """Recognise the systems above from a URL, or from a careers page's HTML."""
    for ats, pat in PATTERNS:
        m = re.search(pat, url)
        if m:
            return ats, m.group(1)
    if not page_html:
        return None
    for ats, pat in PATTERNS:
        m = re.search(pat, page_html)
        if m:
            return ats, m.group(1)
    if re.search(r"tr class=\"data-row\"|jobTitle-link|rmk-|successfactors", page_html, re.I):
        return "successfactors", url
    if "/api/apply/v2/jobs" in page_html or "eightfold" in page_html.lower():
        return "eightfold", url
    return None
