"""
tailor.py
=========
Two responsibilities:
  1. extract_jd_details()  — scrapes a JD URL and returns structured metadata
                             (job ID, dept, team, locations, pay, benefits, visa)
  2. tailor_for_jd()       — returns a content dict for resume_builder.build_resume()
                             Uses Claude API if ANTHROPIC_API_KEY is set, else keyword fallback.
  3. find_msu_alumni()     — generates LinkedIn + Google search URLs for MSU Broad
                             alumni at the target company, tries DuckDuckGo for live names.
"""

import os
import re
import json
import requests
from bs4 import BeautifulSoup
from collections import Counter

from content.base import (
    NAME, CONTACT, EDUCATION, ADDITIONAL,
    SKILL_POOL, BULLETS, ROLES,
)

# ── scraper ───────────────────────────────────────────────────────────────────

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    )
}

def scrape_jd(url: str) -> str:
    """Return raw JD text (up to 8 000 chars) from a URL."""
    try:
        resp = requests.get(url, headers=HEADERS, timeout=15)
        resp.raise_for_status()
        soup = BeautifulSoup(resp.text, "html.parser")
        for tag in soup(["nav", "footer", "header", "script", "style"]):
            tag.decompose()
        article = soup.find("article") or soup.find("main") or soup.find("body")
        text = article.get_text(separator=" ", strip=True) if article else soup.get_text()
        return re.sub(r"\s{2,}", " ", text)[:12000]
    except Exception as e:
        print(f"[tailor] scrape failed ({e})")
        return ""


# ── JD detail extraction ──────────────────────────────────────────────────────

def _regex_extract_details(jd_text: str, url: str) -> dict:
    """Regex-only extraction of structured JD fields (no API required)."""

    # Job ID — from URL or inline text
    job_id = ""
    m = re.search(r'[/=?&]([A-Z]{1,4}-?\d{4,8})\b', url)
    if m:
        job_id = m.group(1)
    if not job_id:
        m = re.search(r'\bJob\s*ID[:\s]+([A-Z0-9-]{4,15})\b', jd_text, re.I)
        if m:
            job_id = m.group(1)

    # Locations
    loc = ""
    m = re.search(r'[Ll]ocation[s]?[:\s]+([^\n.]{5,120})', jd_text)
    if m:
        loc = m.group(1).strip()
    if not loc:
        # Try "City, State" patterns
        cities = re.findall(r'[A-Z][a-z]+,\s*[A-Z]{2}\b', jd_text)
        loc = " | ".join(dict.fromkeys(cities[:4]))

    # Department / Team — look for labelled lines
    dept = ""
    m = re.search(r'[Dd]epartment[:\s]+([^\n.]{3,60})', jd_text)
    if m:
        dept = m.group(1).strip()

    team = ""
    m = re.search(r'[Tt]eam[:\s]+([^\n.]{3,60})', jd_text)
    if m:
        team = m.group(1).strip()

    # Employment type
    emp_map = [
        (r'\bfull[\s-]?time\b', "Full-Time"),
        (r'\bpart[\s-]?time\b', "Part-Time"),
        (r'\bcontract\b',       "Contract"),
        (r'\binternship\b|\bintern\b', "Internship"),
    ]
    emp_type = "Full-Time"
    for pattern, label in emp_map:
        if re.search(pattern, jd_text, re.I):
            emp_type = label
            break

    # Remote policy
    if re.search(r'\bhybrid\b', jd_text, re.I):
        remote = "Hybrid"
    elif re.search(r'\bfully\s+remote\b|\b100\s*%\s+remote\b', jd_text, re.I):
        remote = "Remote"
    elif re.search(r'\bremote\b', jd_text, re.I):
        remote = "Remote/Hybrid"
    elif re.search(r'\bon[\s-]?site\b|\bin[\s-]?office\b', jd_text, re.I):
        remote = "On-Site"
    else:
        remote = "On-Site"

    # Pay range
    pay = "Not listed"
    m = re.search(
        r'\$[\d,]+(?:\.\d+)?(?:\s*[kK])?\s*[-–to]+\s*\$[\d,]+(?:\.\d+)?(?:\s*[kK])?'
        r'(?:\s*/?\s*(?:year|yr|hr|hour|annually))?',
        jd_text, re.I
    )
    if m:
        pay = m.group(0).strip()

    # Benefits — only match when near "benefit" context to reduce false positives
    benefits = "Not listed"
    benefit_section = ""
    bm = re.search(
        r'(?:benefit|reward|compensation|perks)[^.]{0,200}',
        jd_text, re.I | re.S
    )
    if bm:
        benefit_section = bm.group(0).lower()
    benefit_map = [
        (r'health\s+insurance|medical',  'Health/Medical'),
        (r'\bdental\b',                  'Dental'),
        (r'\bvision\b',                  'Vision'),
        (r'401\s*\(k\)|401k',            '401(k)'),
        (r'paid\s+time\s+off|\bpto\b',   'PTO'),
        (r'parental\s+leave',            'Parental Leave'),
        (r'tuition',                     'Tuition Assist'),
        (r'\bstock\b|\bequity\b|\brsu\b','Stock/Equity'),
        (r'\bbonus\b',                   'Bonus'),
        (r'relocation',                  'Relocation'),
        (r'life\s+insurance',            'Life Ins.'),
        (r'disability\s+insurance',      'Disability Ins.'),
        (r'flexible\s+schedule|flex\s+work', 'Flex Schedule'),
        (r'gym|wellness\s+program',      'Wellness'),
    ]
    found = []
    search_text = (benefit_section or jd_text.lower())
    for pattern, label in benefit_map:
        if re.search(pattern, search_text, re.I) and label not in found:
            found.append(label)
    if found:
        benefits = ", ".join(found)

    # Visa / sponsorship
    visa_patterns = [
        r'sponsor', r'visa', r'work\s+authoriz', r'authorized\s+to\s+work',
        r'tn\s+visa', r'h[\s-]?1b', r'\bopt\b', r'permanent\s+resident',
        r'u\.?s\.?\s+citizen', r'clearance',
    ]
    visa_sentences = []
    for sent in re.split(r'(?<=[.!?])\s+', jd_text):
        if any(re.search(p, sent, re.I) for p in visa_patterns):
            visa_sentences.append(sent.strip())
    visa_mentioned = "Yes" if visa_sentences else "Not mentioned"
    visa_details   = " | ".join(visa_sentences[:2])[:300] if visa_sentences else ""

    return {
        "job_id":          job_id,
        "department":      dept,
        "team":            team,
        "locations":       loc,
        "employment_type": emp_type,
        "remote_policy":   remote,
        "pay_range":       pay,
        "benefits":        benefits,
        "visa_mentioned":  visa_mentioned,
        "visa_details":    visa_details,
    }


def _claude_extract_details(jd_text: str, api_key: str) -> dict:
    """Use claude-haiku-4-5 (cheap) to extract structured JD fields."""
    import anthropic

    prompt = f"""Extract structured data from this job description. Return ONLY valid JSON — no prose, no fences.

{jd_text[:4500]}

Return exactly:
{{
  "job_id":          "R-12345 or empty",
  "department":      "e.g. North America Business Operations or empty",
  "team":            "e.g. Stores Development Programs or empty",
  "locations":       "City, ST or multiple locations pipe-separated",
  "employment_type": "Full-Time|Part-Time|Contract|Internship",
  "remote_policy":   "On-Site|Hybrid|Remote",
  "pay_range":       "$XX,XXX - $XX,XXX or Not listed",
  "benefits":        "comma-separated list e.g. Health, Dental, 401(k), PTO",
  "visa_mentioned":  "Yes|No|Not mentioned",
  "visa_details":    "exact sponsorship/visa quote or empty"
}}"""

    client   = anthropic.Anthropic(api_key=api_key)
    response = client.messages.create(
        model="claude-haiku-4-5",
        max_tokens=600,
        messages=[{"role": "user", "content": prompt}],
    )
    raw = response.content[0].text.strip()
    raw = re.sub(r"^```[a-z]*\n?", "", raw).rstrip("`").strip()
    return json.loads(raw)


def extract_jd_details(jd_text: str, url: str, api_key: str = None) -> dict:
    """
    Extract structured JD metadata.
    Uses Claude Haiku for accuracy if API key present, else regex fallback.
    """
    details = _regex_extract_details(jd_text, url)
    if api_key:
        try:
            claude_details = _claude_extract_details(jd_text, api_key)
            # Claude overrides regex where it found something
            for k, v in claude_details.items():
                if v and v not in ("Not listed", "Not mentioned", ""):
                    details[k] = v
        except Exception as e:
            print(f"[tailor] Claude detail extraction failed ({e}), using regex")
    return details


# ── MSU alumni search ─────────────────────────────────────────────────────────

def find_msu_alumni(company: str) -> dict:
    """
    Returns:
      linkedin_search_url  — clickable LinkedIn People search (requires login)
      google_search_url    — Google search for public LinkedIn profiles
      alumni_names         — up to 3 names found via DuckDuckGo (best-effort)
    """
    co_q = requests.utils.quote(company)

    linkedin_url = (
        "https://www.linkedin.com/search/results/people/"
        f"?keywords={requests.utils.quote('Michigan State Broad College ' + company)}"
        "&network=%5B%22F%22%2C%22S%22%5D"
        "&origin=GLOBAL_SEARCH_INDEX"
    )
    google_url = (
        "https://www.google.com/search?q="
        + requests.utils.quote(
            f'site:linkedin.com/in "Michigan State" "Broad" "{company}"'
        )
    )

    # Best-effort DuckDuckGo scrape for public profile names
    alumni_names = []
    try:
        ddg_q   = f'site:linkedin.com/in "Michigan State" "Broad" "{company}"'
        ddg_url = "https://html.duckduckgo.com/html/?q=" + requests.utils.quote(ddg_q)
        resp    = requests.get(ddg_url, headers=HEADERS, timeout=10)
        soup    = BeautifulSoup(resp.text, "html.parser")
        for a in soup.find_all("a", class_="result__a", limit=6):
            name = a.get_text(strip=True)
            href = a.get("href", "")
            if "linkedin.com/in/" in href and name:
                alumni_names.append(name)
    except Exception:
        pass

    alumni_summary = (
        " | ".join(alumni_names[:3])
        if alumni_names
        else "No public results — use LinkedIn Search URL"
    )

    return {
        "linkedin_search_url": linkedin_url,
        "google_search_url":   google_url,
        "alumni_names":        alumni_names[:3],
        "alumni_summary":      alumni_summary,
    }


# ── keyword fallback tailoring ────────────────────────────────────────────────

def _tokenize(text: str) -> Counter:
    words = re.findall(r"[a-z]{3,}", text.lower())
    return Counter(words)


def _score_bullet(bullet_text: str, jd_tokens: Counter) -> float:
    bt = _tokenize(bullet_text)
    return sum(jd_tokens.get(w, 0) * bt[w] for w in bt)


def _keyword_tailor(jd_text: str) -> dict:
    jd_tok = _tokenize(jd_text)

    bullets_by_role: dict = {}
    for bid, b in BULLETS.items():
        bullets_by_role.setdefault(b["role"], []).append((bid, b))

    role_order    = ["six_flags", "ward_tires", "msu_ga", "fiverr"]
    bullets_per   = {"six_flags": 3, "ward_tires": 4, "msu_ga": 2, "fiverr": 2}
    # Metrics that should only appear once across selected bullets
    _seen_metrics: set = set()

    experience    = []
    for role_key in role_order:
        pool     = bullets_by_role.get(role_key, [])
        scored   = sorted(pool, key=lambda x: _score_bullet(x[1]["text"], jd_tok), reverse=True)
        selected = []
        for bid, b in scored:
            if len(selected) >= bullets_per.get(role_key, 2):
                break
            # Only dedup on specific metrics (%, large numbers) — not vague ones like "3+"
            specific = frozenset(
                m for m in b.get("metrics", [])
                if "%" in m or (m.isdigit() and int(m) > 5)
            )
            if specific and specific & _seen_metrics:
                continue
            selected.append(b["text"])
            _seen_metrics.update(specific)
        meta = ROLES[role_key]
        experience.append({**meta, "bullets": selected})

    skill_scored = sorted(
        SKILL_POOL,
        key=lambda s: sum(jd_tok.get(w, 0) for w in _tokenize(s[1])),
        reverse=True,
    )
    skills = [s[1] for s in skill_scored[:8]]

    # Filter to meaningful business keywords — skip stopwords, proper nouns, brand names
    _skip = {
        "that","with","this","have","from","they","been","will","your","into","more",
        "their","about","which","would","there","other","these","those","some","what",
        "when","also","such","each","than","then","them","were","through","across",
        "adobe","ibm","nike","amazon","google","microsoft","apply","click","submit",
        "hiring","equal","opportunity","employer","qualified","applicants","position",
        "business","program","consulting","management","associates","candidate",
        "project","stakeholder","client","company","teams","skills","strong","using",
        "including","following","required","preferred","experience","based","across",
    }
    top_kw = [
        w for w, _ in jd_tok.most_common(80)
        if len(w) > 6 and w not in _skip
    ][:3]

    summary = (
        "STEM MBA candidate (MSU Broad, May 2026) with 5+ years of experience in "
        "operations, process design, and cross-functional program delivery. "
        "Proven track record synthesizing qualitative and quantitative data into "
        "executive insights, managing complex multi-stakeholder initiatives, and "
        "driving measurable outcomes across client and enterprise environments."
    )
    return {
        "summary": summary, "skills": skills, "experience": experience,
        "education": EDUCATION, "additional": ADDITIONAL,
        "fit_score": None, "method": "keyword-fallback",
    }


# ── Claude API tailoring ──────────────────────────────────────────────────────

SYSTEM_PROMPT = """You are a resume tailoring assistant for Prapanch (Punch) Kokkalemada,
STEM MBA candidate (MSU Broad, May 2026) targeting operations, strategy consulting,
supply chain, and program management roles in the USA.
Write tight, metric-driven resume content. Never invent metrics. Vocabulary
translation is allowed; fabrication is not."""


def _claude_tailor(jd_text: str, api_key: str) -> dict:
    import anthropic

    bullet_pool_json = json.dumps(
        {bid: {"role": b["role"], "text": b["text"]} for bid, b in BULLETS.items()},
        indent=2,
    )
    skill_pool_json = json.dumps(
        [{"id": s[0], "text": s[1]} for s in SKILL_POOL], indent=2
    )

    user_msg = f"""JOB DESCRIPTION:
{jd_text}

PUNCH'S BULLET POOL:
{bullet_pool_json}

PUNCH'S SKILL POOL:
{skill_pool_json}

TASK:
1. Extract the top 8 JD keywords.
2. Write a tailored 3-sentence EXECUTIVE SUMMARY (max 60 words) mirroring top JD vocabulary.
3. Select exactly 8 SKILL IDs from the pool best matching the JD.
4. Select the best bullet IDs (limits: six_flags ≤3, ward_tires ≤4, msu_ga ≤2, fiverr ≤2).
5. Score overall fit 0–100.

Return ONLY valid JSON:
{{
  "fit_score": 82,
  "top_keywords": ["kw1", ...],
  "summary": "...",
  "skill_ids": ["prog_mgmt", ...],
  "bullet_ids": {{
    "six_flags":  ["sf_program_exec", "sf_dashboard", "sf_narrative"],
    "ward_tires": ["wt_sop", "wt_ibp", "wt_labor", "wt_resale"],
    "msu_ga":     ["msu_benchmarking", "msu_program_ops"],
    "fiverr":     ["fv_lifecycle", "fv_email"]
  }}
}}"""

    client   = anthropic.Anthropic(api_key=api_key)
    response = client.messages.create(
        model="claude-opus-4-5",
        max_tokens=1500,
        system=SYSTEM_PROMPT,
        messages=[{"role": "user", "content": user_msg}],
    )
    raw = response.content[0].text.strip()
    raw = re.sub(r"^```[a-z]*\n?", "", raw).rstrip("`").strip()
    parsed = json.loads(raw)

    skill_map  = {s[0]: s[1] for s in SKILL_POOL}
    skills     = [skill_map[sid] for sid in parsed["skill_ids"] if sid in skill_map]
    role_order = ["six_flags", "ward_tires", "msu_ga", "fiverr"]
    experience = []
    for role_key in role_order:
        ids     = parsed["bullet_ids"].get(role_key, [])
        bullets = [BULLETS[bid]["text"] for bid in ids if bid in BULLETS]
        experience.append({**ROLES[role_key], "bullets": bullets})

    return {
        "summary": parsed["summary"], "skills": skills, "experience": experience,
        "education": EDUCATION, "additional": ADDITIONAL,
        "fit_score": parsed.get("fit_score"), "top_keywords": parsed.get("top_keywords", []),
        "method": "claude-api",
    }


# ── public entry point ────────────────────────────────────────────────────────

def tailor_for_jd(url: str, jd_text: str = None) -> dict:
    """Scrape JD and return a content dict ready for resume_builder.build_resume()."""
    if not jd_text:
        print(f"[tailor] scraping: {url}")
        jd_text = scrape_jd(url)

    api_key = os.environ.get("ANTHROPIC_API_KEY", "")
    if api_key:
        print("[tailor] using Claude API for tailoring")
        try:
            content = _claude_tailor(jd_text, api_key)
        except Exception as e:
            print(f"[tailor] Claude tailor failed ({e}), using keyword fallback")
            content = _keyword_tailor(jd_text)
    else:
        print("[tailor] no ANTHROPIC_API_KEY — using keyword-match fallback")
        content = _keyword_tailor(jd_text)

    content.update({"name": NAME, "contact": CONTACT})
    return content
