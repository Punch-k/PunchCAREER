"""
job_sources.py — scan company career sites and job boards, one row per real job
=================================================================================
Reads the public JSON feeds that career pages themselves load (no login, no browser, no proxies):
Workday, Greenhouse, Lever, Ashby, SmartRecruiters, Recruitee, and (in career_readers.py) Oracle Cloud, iCIMS,
SuccessFactors, UKG, Paylocity, Jobvite, Eightfold and Amazon. Give it a company's careers URL; if that page is the
company's own site, it looks inside the page for the job system it embeds. Jobs are kept for the US and Canada.

Every job gets a stable id (`greenhouse:6849563`, `workday:acme:R-1234`), so the same posting reached through
two routes (the company site and the board, or two config entries) collapses into one row. The kept link is
the company's own careers page when one exists, otherwise the board's posting page. Postings of the same
role in several cities are grouped into one row with all its locations.

Polite by design: checks robots.txt before every host, waits between Workday pages, identifies itself, and
skips any site that blocks it instead of working around the block.

    python job_sources.py                       # companies.yml + portals.yml, last 7 days, US
    python job_sources.py --days 2 --all-locations        # any country
"""

from __future__ import annotations

import argparse
import csv
import html
import json
import re
import time
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import parse_qs, urlparse
from urllib.robotparser import RobotFileParser

import requests

from personal import personal_path

BASE = Path(__file__).parent
UA = "punchcareer/2.0 (+https://github.com/Punch-k/PunchCAREER; job search for one person)"
TIMEOUT = 20
_session = requests.Session()
_session.headers.update({"User-Agent": UA})
_robots: dict[str, RobotFileParser | None] = {}


# ── model ──────────────────────────────────────────────────────────────────────

@dataclass
class Job:
    global_id: str
    company: str
    title: str
    location: str
    url: str                       # where to read and apply: company careers page when known
    ats: str
    posted: str = ""               # YYYY-MM-DD, "" when the source has no date
    department: str = ""
    locations: list[str] = field(default_factory=list)
    alt_urls: list[str] = field(default_factory=list)   # other routes to the same posting


# ── politeness ─────────────────────────────────────────────────────────────────

RESPECT_ROBOTS = True    # set respect_robots: false in companies.yml to read feeds a site's robots.txt asks robots to skip


def allowed(url: str) -> bool:
    if not RESPECT_ROBOTS:
        return True
    """robots.txt check per host. A host whose robots.txt can't be read is treated as allowed only if it 404s."""
    u = urlparse(url); host = f"{u.scheme}://{u.netloc}"
    if host not in _robots:
        rp = RobotFileParser()
        try:
            r = _session.get(host + "/robots.txt", timeout=TIMEOUT, headers={"Accept": "*/*"})
            if r.status_code == 200:
                rp.parse(r.text.splitlines()); _robots[host] = rp
            elif r.status_code in (404, 410):
                _robots[host] = None          # no rules
            else:
                _robots[host] = rp; rp.disallow_all = True
        except requests.RequestException:
            _robots[host] = rp; rp.disallow_all = True
    rp = _robots[host]
    return True if rp is None else rp.can_fetch("*", url)


def _get(url, **kw):
    if not allowed(url):
        raise PermissionError(f"robots.txt disallows {urlparse(url).netloc}{urlparse(url).path}")
    r = _session.get(url, timeout=TIMEOUT, **kw); r.raise_for_status(); return r


def _post(url, body):
    if not allowed(url):
        raise PermissionError(f"robots.txt disallows {urlparse(url).netloc}{urlparse(url).path}")
    for wait in (5, 15, None):
        r = _session.post(url, json=body, timeout=TIMEOUT, headers={"Accept": "application/json"})
        if r.status_code not in (429, 500, 502, 503) or wait is None:
            break
        time.sleep(wait)
    r.raise_for_status(); return r


def _date(s) -> str:
    if not s:
        return ""
    try:
        if isinstance(s, (int, float)):
            return datetime.fromtimestamp(s / 1000, tz=timezone.utc).strftime("%Y-%m-%d")
        return datetime.fromisoformat(str(s).replace("Z", "+00:00")).strftime("%Y-%m-%d")
    except ValueError:
        return ""


def _company_site(url: str) -> bool:
    """True when a link is on the employer's own domain rather than a job-board domain."""
    host = urlparse(url).netloc.lower()
    boards = ("greenhouse.io", "lever.co", "ashbyhq.com", "smartrecruiters.com", "myworkdayjobs.com", "recruitee.com")
    return bool(host) and not any(host.endswith(b) for b in boards)


# ── fetchers (public JSON feeds) ───────────────────────────────────────────────

def fetch_greenhouse(company: str, slug: str) -> list[Job]:
    data = _get(f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs").json()
    out = []
    for j in data.get("jobs", []):
        board_url = f"https://job-boards.greenhouse.io/{slug}/jobs/{j['id']}"
        abs_url = j.get("absolute_url") or board_url
        url = abs_url if _company_site(abs_url) else board_url
        out.append(Job(f"greenhouse:{j['id']}", company, j.get("title", ""), (j.get("location") or {}).get("name", ""),
                       url, "greenhouse", _date(j.get("first_published") or j.get("updated_at")),
                       alt_urls=[u for u in {board_url, abs_url} if u != url]))
    return out


def fetch_lever(company: str, slug: str) -> list[Job]:
    data = _get(f"https://api.lever.co/v0/postings/{slug}", params={"mode": "json"}).json()
    return [Job(f"lever:{j['id']}", company, j.get("text", ""), (j.get("categories") or {}).get("location", ""),
                j.get("hostedUrl", ""), "lever", _date(j.get("createdAt")),
                department=(j.get("categories") or {}).get("team", "")) for j in data if isinstance(j, dict)]


def fetch_ashby(company: str, slug: str) -> list[Job]:
    data = _get(f"https://api.ashbyhq.com/posting-api/job-board/{slug}").json()
    return [Job(f"ashby:{j['id']}", company, j.get("title", ""), j.get("location", "") or "",
                j.get("jobUrl", ""), "ashby", _date(j.get("publishedAt") or j.get("publishedDate")),
                department=j.get("department", "") or "") for j in data.get("jobs", data.get("jobPostings", []))
            if j.get("isListed", True)]


def fetch_smartrecruiters(company: str, slug: str) -> list[Job]:
    out, offset = [], 0
    while True:
        d = _get(f"https://api.smartrecruiters.com/v1/companies/{slug}/postings", params={"limit": 100, "offset": offset}).json()
        for j in d.get("content", []):
            loc = j.get("location") or {}
            out.append(Job(f"smartrecruiters:{j['id']}", company, j.get("name", ""),
                           ", ".join(x for x in (loc.get("city"), loc.get("region"), loc.get("country")) if x),
                           f"https://jobs.smartrecruiters.com/{slug}/{j['id']}", "smartrecruiters", _date(j.get("releasedDate")),
                           department=(j.get("department") or {}).get("label", "")))
        offset += 100
        if offset >= d.get("totalFound", 0):
            return out


def fetch_recruitee(company: str, slug: str) -> list[Job]:
    d = _get(f"https://{slug}.recruitee.com/api/offers/").json()
    return [Job(f"recruitee:{j['id']}", company, j.get("title", ""), j.get("location", ""), j.get("careers_url", ""),
                "recruitee", _date(j.get("published_at")), department=j.get("department", "") or "") for j in d.get("offers", [])]


def _workday_posted(text: str) -> str:
    t = (text or "").lower(); today = date.today()
    if "today" in t:
        return today.isoformat()
    if "yesterday" in t:
        return (today - timedelta(days=1)).isoformat()
    m = re.search(r"(\d+)\+?\s*days?\s+ago", t)
    return (today - timedelta(days=int(m.group(1)))).isoformat() if m else ""


def fetch_workday(company: str, careers_url: str, max_jobs: int = 400, search_terms: list[str] | None = None) -> list[Job]:
    """Workday career sites load jobs from POST /wday/cxs/{tenant}/{site}/jobs (20 per page).
    Small sites are read whole; for big employers (thousands of openings) the site's own search is used,
    once per title keyword, so only relevant pages are requested."""
    u = urlparse(careers_url)
    tenant = u.netloc.split(".")[0]
    parts = [p for p in u.path.split("/") if p and not re.fullmatch(r"[a-z]{2}(-[A-Z]{2})?", p)]
    site = parts[0] if parts else tenant
    api = f"https://{u.netloc}/wday/cxs/{tenant}/{site}/jobs"
    out: list[Job] = []
    seen: set[str] = set()

    def read(search: str, limit: int) -> int:
        offset, total = 0, None
        while offset < limit:
            d = _post(api, {"appliedFacets": {}, "limit": 20, "offset": offset, "searchText": search}).json()
            if total is None:
                total = d.get("total", 0)
                limit = min(limit, total)
            fresh = [j for j in d.get("jobPostings", []) if j.get("externalPath") and j["externalPath"] not in seen]
            if not fresh:
                break
            for j in fresh:
                seen.add(j["externalPath"])
                req = (j.get("bulletFields") or [j["externalPath"].rsplit("_", 1)[-1]])[0]
                out.append(Job(f"workday:{tenant}:{req}", company, j.get("title", ""), j.get("locationsText", ""),
                               f"https://{u.netloc}/{site}{j['externalPath']}", "workday", _workday_posted(j.get("postedOn"))))
            offset += 20
            time.sleep(1.0)
        return total or 0

    total = read("", 100)
    if total > 100 and search_terms:
        for term in search_terms[:12]:
            read(term, 60)
    elif total > 100:
        read("", max_jobs)
    return out


# ── find the job system behind a careers URL ───────────────────────────────────

_PATTERNS = [
    ("greenhouse", r"(?:boards|job-boards)(?:-api)?\.greenhouse\.io/(?:embed/job_board\?for=|v1/boards/)?([A-Za-z0-9_-]+)"),
    ("greenhouse", r"greenhouse\.io/embed/job_board/js\?for=([A-Za-z0-9_-]+)"),
    ("lever", r"jobs\.lever\.co/([A-Za-z0-9_.-]+)"),
    ("ashby", r"jobs\.ashbyhq\.com/([A-Za-z0-9_.%-]+)"),
    ("smartrecruiters", r"(?:careers|jobs)\.smartrecruiters\.com/([A-Za-z0-9_-]+)"),
    ("recruitee", r"([A-Za-z0-9-]+)\.recruitee\.com"),
    ("workday", r"(https://[A-Za-z0-9-]+\.wd\d+\.myworkdayjobs\.com/[A-Za-z0-9_/-]+)"),
]
_SKIP_SLUGS = {"embed", "v1", "boards", "jobs", "api", "js", "www"}


def detect(url: str, look_inside: bool = True) -> tuple[str, str] | None:
    """(ats, slug-or-url) for a careers URL. For an employer's own careers page, read it once and find the embedded board."""
    for ats, pat in _PATTERNS:
        m = re.search(pat, url)
        if m and m.group(1).lower() not in _SKIP_SLUGS:
            return ats, m.group(1)
    from career_readers import detect_extra
    hit = detect_extra(url, None)
    if hit or not look_inside:
        return hit
    try:
        page = _get(url, headers={"Accept": "text/html"}).text
    except (requests.RequestException, PermissionError):
        return None
    page = html.unescape(page)
    for ats, pat in _PATTERNS:
        for m in re.finditer(pat, page):
            if m.group(1).lower() not in _SKIP_SLUGS:
                return ats, m.group(1)
    return detect_extra(url, page)


def guess(company: str) -> tuple[str, str] | None:
    """Try the company name as a board slug on Greenhouse, Lever and Ashby (their public feeds answer 404 when wrong)."""
    base = re.sub(r"[^a-z0-9 ]", "", company.lower()).strip()
    for slug in dict.fromkeys([base.replace(" ", ""), base.replace(" ", "-")]):   # full name only: first-word guesses matched other companies
        for ats, url in (("greenhouse", f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs"),
                         ("lever", f"https://api.lever.co/v0/postings/{slug}?mode=json&limit=1"),
                         ("ashby", f"https://api.ashbyhq.com/posting-api/job-board/{slug}")):
            try:
                r = _session.get(url, timeout=TIMEOUT)
                if r.status_code == 200 and r.json() not in ([], {}, {"jobs": []}):
                    return ats, slug
            except (requests.RequestException, ValueError):
                continue
    return None


FETCH = {"greenhouse": fetch_greenhouse, "lever": fetch_lever, "ashby": fetch_ashby,
         "smartrecruiters": fetch_smartrecruiters, "recruitee": fetch_recruitee, "workday": fetch_workday}


# ── filters and de-duplication ─────────────────────────────────────────────────

US_RE = re.compile(r"\b(united states|usa|u\.s\.|us remote|remote[- ]us|remote, us|[A-Z][a-z]+,\s?(?:AL|AK|AZ|AR|CA|CO|CT|DE|FL|GA|HI|ID|IL|IN|IA|KS|KY|LA|ME|MD|MA|MI|MN|MS|MO|MT|NE|NV|NH|NJ|NM|NY|NC|ND|OH|OK|OR|PA|RI|SC|SD|TN|TX|UT|VT|VA|WA|WV|WI|WY|DC))\b|\b(Alabama|Arizona|California|Colorado|Florida|Georgia|Illinois|Indiana|Massachusetts|Michigan|Minnesota|Missouri|New Jersey|New York|North Carolina|Ohio|Oregon|Pennsylvania|Tennessee|Texas|Utah|Virginia|Washington|Wisconsin)\b")


def _word_match(title: str, terms: list[str]) -> bool:
    return any(re.search(r"(?<![A-Za-z])" + re.escape(t) + r"(?![A-Za-z])", title, re.I) for t in terms)


WD_US = re.compile(r"^(US|USA)\b|\bUS,|\b(US|USA)\s*-|\bremote\b.*\b(US|USA)\b", re.I)
MULTI = re.compile(r"^\d+\s+locations?$", re.I)


CA_RE = re.compile(r"\bcanada\b|,\s?(ON|QC|BC|AB|MB|SK|NS|NB|NL|PE|YT|NT|NU)\b|\b(Ontario|Quebec|British Columbia|Alberta|Manitoba|Saskatchewan|Nova Scotia|New Brunswick|Toronto|Montreal|Vancouver|Calgary|Ottawa|Edmonton|Winnipeg|Mississauga)\b|^CA[,-]|remote.*\bcanada\b", re.I)


def keep(job: Job, positive: list[str], negative: list[str], days: int, us_only: bool) -> bool:
    if negative and _word_match(job.title, negative):
        return False
    if positive and not _word_match(job.title, positive):
        return False
    if us_only and job.location and not (US_RE.search(job.location) or CA_RE.search(job.location) or WD_US.search(job.location) or MULTI.match(job.location.strip())):
        return False
    if days and job.posted and job.posted < (date.today() - timedelta(days=days)).isoformat():
        return False
    return True


def _norm_title(t: str) -> str:
    t = re.sub(r"\(.*?\)|\[.*?\]|[-–—|,]\s*(remote|hybrid|onsite|on-site)\b.*$", "", t, flags=re.I)
    return re.sub(r"[^a-z0-9]+", " ", t.lower()).strip()


def dedupe(jobs: list[Job]) -> list[Job]:
    """1) same posting id reached by several routes -> one row, company-site link wins;
       2) same company + same title in several cities -> one row listing every city."""
    by_id: dict[str, Job] = {}
    for j in jobs:
        k = by_id.get(j.global_id)
        if not k:
            by_id[j.global_id] = j; continue
        urls = {k.url, j.url, *k.alt_urls, *j.alt_urls}
        best = next((u for u in urls if _company_site(u)), k.url)
        k.url, k.alt_urls = best, sorted(u for u in urls if u != best)
        k.posted = max(k.posted, j.posted)
    grouped: dict[tuple[str, str], Job] = {}
    for j in by_id.values():
        key = (j.company.lower(), _norm_title(j.title))
        g = grouped.get(key)
        if not g:
            j.locations = [j.location] if j.location else []
            grouped[key] = j; continue
        if j.location and j.location not in g.locations:
            g.locations.append(j.location)
        if _company_site(j.url) and not _company_site(g.url):
            g.alt_urls.append(g.url); g.url = j.url
        else:
            g.alt_urls.append(j.url)
        g.posted = max(g.posted, j.posted)
    for g in grouped.values():
        g.location = "; ".join(g.locations[:4]) + (f" (+{len(g.locations) - 4} more)" if len(g.locations) > 4 else "")
        g.alt_urls = sorted(set(g.alt_urls) - {g.url})
    return sorted(grouped.values(), key=lambda j: (j.posted or "0000"), reverse=True)


# ── config and run ─────────────────────────────────────────────────────────────

def read(ats: str, company: str, ref: str, terms: list[str]) -> list[Job]:
    """Run the reader for one job system. Large sites are searched with the title keywords."""
    from career_readers import READERS, SEARCHABLE
    if ats == "workday":
        return fetch_workday(company, ref, search_terms=terms)
    if ats in FETCH:
        return FETCH[ats](company, ref)
    if ats in SEARCHABLE:
        return READERS[ats](company, ref, search_terms=terms)
    return READERS[ats](company, ref)


def load_targets() -> tuple[list[dict], list[str], list[str]]:
    """companies.yml (name + careers_url) plus the Greenhouse/Ashby/Lever entries in portals.yml."""
    import yaml
    targets, pos, neg = [], [], []
    for name in ("companies.yml", "portals.yml"):
        p = personal_path(name)
        if not p.exists():
            continue
        cfg = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
        if "respect_robots" in cfg:
            global RESPECT_ROBOTS
            RESPECT_ROBOTS = bool(cfg["respect_robots"])
        flt = cfg.get("title_filter") or {}
        pos += flt.get("positive", []); neg += flt.get("negative", [])
        for c in cfg.get("companies", []) + cfg.get("tracked_companies", []):
            if c.get("enabled", True) is False:
                continue
            api, cu = c.get("api") or "", c.get("careers_url") or ""
            url = api if re.search(r"greenhouse|lever\.co|ashbyhq|smartrecruiters|myworkdayjobs", api) else (cu or api)
            if url:
                targets.append({"name": c.get("name") or urlparse(url).netloc, "url": url, "ats": c.get("ats"), "slug": c.get("slug")})
    return targets, sorted(set(pos)), sorted(set(neg))


def scan(days: int = 7, us_only: bool = True, progress=print) -> tuple[list[Job], list[dict]]:
    targets, pos, neg = load_targets()
    found, report = [], []
    for t in targets:
        hit = (t["ats"], t["slug"] or t["url"]) if t.get("ats") else (detect(t["url"]) or guess(t["name"]))
        if not hit:
            report.append({"company": t["name"], "status": "no supported job feed found (may need its own page reader)", "url": t["url"]}); continue
        ats, ref = hit
        try:
            jobs = read(ats, t["name"], ref, pos)
        except PermissionError as e:
            report.append({"company": t["name"], "status": f"skipped: {e}", "url": t["url"]}); continue
        except requests.RequestException as e:
            report.append({"company": t["name"], "status": f"error: {e.__class__.__name__} {getattr(e.response, 'status_code', '')}", "url": t["url"]}); continue
        kept = [j for j in jobs if keep(j, pos, neg, days, us_only)]
        report.append({"company": t["name"], "status": f"{ats}: {len(jobs)} open, {len(kept)} match", "url": t["url"]})
        progress(f"  {t['name']:<28} {ats:<15} {len(jobs):>4} open  {len(kept):>3} match")
        found += kept
    return dedupe(found), report


def scan_all(portals_path=None, posted_within_hours: int = 24):
    """Events for the web app: start, progress, done/skipped, found (after de-duplication), summary."""
    from concurrent.futures import ThreadPoolExecutor, as_completed
    targets, pos, neg = load_targets()
    uniq, seen = [], set()
    for t in targets:
        k = t["name"].lower()                      # a company listed in both files is scanned once
        if k not in seen:
            seen.add(k); uniq.append(t)
    days = 0 if not posted_within_hours else max(1, round(posted_within_hours / 24))
    yield {"type": "start", "total": len(uniq), "hours_filter": (f"last {posted_within_hours}h" if posted_within_hours else "all open") + ", US and Canada"}

    def one(t):
        hit = (t["ats"], t["slug"] or t["url"]) if t.get("ats") else (detect(t["url"]) or guess(t["name"]))
        if not hit:
            return [], "skipped: job system not recognised"
        ats, ref = hit
        try:
            jobs = read(ats, t["name"], ref, pos)
        except PermissionError:
            return [], f"skipped: {ats} site asks automated readers not to read it"
        except Exception as e:
            return [], f"skipped: {ats} {e.__class__.__name__}"
        kept = [j for j in jobs if keep(j, pos, neg, days, True)]
        return kept, f"{ats}: {len(jobs)} open, {len(kept)} match"

    found = []
    with ThreadPoolExecutor(max_workers=6) as pool:
        futs = {pool.submit(one, t): t for t in uniq}
        for t in uniq:
            yield {"type": "progress", "company": t["name"], "method": "auto"}
        for f in as_completed(futs):
            t = futs[f]; rows, msg = f.result(); found += rows
            yield ({"type": "skipped", "company": t["name"], "reason": msg[9:]} if msg.startswith("skipped")
                   else {"type": "done", "company": t["name"], "found": len(rows), "msg": msg})
    merged = dedupe(found)
    for j in merged:
        yield {"type": "found", "company": j.company, "title": j.title, "url": j.url, "location": j.location, "source": j.ats, "posted": j.posted}
    save(merged)
    yield {"type": "summary", "total_found": len(merged), "companies_scanned": len(uniq)}


def save(jobs: list[Job]) -> tuple[Path, int]:
    """Write data/jobs.json and data/jobs.csv; mark rows not seen in earlier scans as new."""
    data = BASE / "data"; data.mkdir(exist_ok=True)
    seen_p = data / "seen_jobs.json"
    seen = set(json.loads(seen_p.read_text())) if seen_p.exists() else set()
    rows = [{**asdict(j), "new": j.global_id not in seen} for j in jobs]
    (data / "jobs.json").write_text(json.dumps(rows, indent=1), encoding="utf-8")
    with (data / "jobs.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f); w.writerow(["new", "posted", "company", "title", "location", "url", "ats", "global_id"])
        for r in rows:
            w.writerow(["NEW" if r["new"] else "", r["posted"], r["company"], r["title"], r["location"], r["url"], r["ats"], r["global_id"]])
    seen_p.write_text(json.dumps(sorted(seen | {j.global_id for j in jobs})))
    return data / "jobs.csv", sum(r["new"] for r in rows)


if __name__ == "__main__":
    import sys
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(description="Scan company career sites and boards into one de-duplicated job list.")
    ap.add_argument("--days", type=int, default=7, help="posted within N days (0 = any)")
    ap.add_argument("--all-locations", action="store_true", help="keep non-US locations")
    a = ap.parse_args()
    jobs, report = scan(a.days, not a.all_locations)
    path, new = save(jobs)
    print(f"\n{len(jobs)} unique jobs ({new} new) -> {path}")
    for r in report:
        if not r["status"].split(":")[0] in FETCH:
            print(f"  ! {r['company']}: {r['status']}")
