"""
cv_parser.py
============
Parses cv.md dynamically and returns a structured content dict
compatible with resume_builder.build_resume().

Falls back to content/base.py if cv.md cannot be read or parsed.
"""

import os
import re

_HERE = os.path.dirname(os.path.abspath(__file__))
from personal import personal_path
_DEFAULT_CV = str(personal_path("cv.md"))   # local cv.md, or the Render secret file

# Matches both escaped (\*\*text\*\*) and plain (**text**) markdown bold/italic,
# because some Markdown renderers escape asterisks in raw files.
_BOLD_RE   = re.compile(r"^(?:\\?\*){2}(.+?)(?:\\?\*){2}")
_ITALIC_RE = re.compile(r"^(?:\\?\*)(.+?)(?:\\?\*)")
_BULLET_RE = re.compile(r"^\\?-\s+(.*)")


def _clean(text: str) -> str:
    """Strip markdown escapes and HTML entities, collapse whitespace."""
    text = text.replace(r"\#", "#").replace(r"\*", "*").replace(r"\&", "&")
    text = text.replace(r"\-", "-")
    text = re.sub(r"&#x[0-9A-Fa-f]+;", " ", text)
    text = re.sub(r"&amp;", "&", text)
    text = re.sub(r"\s+", " ", text)
    return text.strip()


def _read_sections(cv_path: str) -> dict[str, list[str]]:
    """
    Split cv.md into named sections keyed by uppercased heading text.

    A `#` h1 heading becomes the resume name stored under "_NAME"; its
    following lines (contact info) go into "_NAME_BLOCK".
    `##` / `###` headings become regular section keys.
    """
    with open(cv_path, encoding="utf-8") as fh:
        raw = fh.read()

    sections: dict[str, list[str]] = {"HEADER": []}
    current = "HEADER"

    for line in raw.splitlines():
        h1 = re.match(r"^\\?#(?!#)\s+(.*)", line)
        if h1:
            sections["_NAME"] = [_clean(h1.group(1))]
            current = "_NAME_BLOCK"
            sections.setdefault(current, [])
            continue
        h2 = re.match(r"^\\?#{2,3}\s+(.*)", line)
        if h2:
            current = _clean(h2.group(1)).upper()
            sections.setdefault(current, [])
            continue
        sections[current].append(line)

    return sections


def _extract_summary(lines: list[str]) -> str:
    return " ".join(_clean(ln) for ln in lines if _clean(ln))


def _extract_skills(lines: list[str], max_skills: int = 8) -> list[str]:
    skills = []
    for line in lines:
        m = _BULLET_RE.match(line.strip())
        if m:
            skill = _clean(m.group(1))
            if skill:
                skills.append(skill)
        if len(skills) >= max_skills:
            break
    return skills


def _parse_bold_line(line: str) -> tuple[str, str] | None:
    """
    Match a **Bold text**, remainder line.
    Returns (bold_part, remainder) or None.
    """
    m = _BOLD_RE.match(line)
    if not m:
        return None
    bold = _clean(m.group(1))
    rest = _clean(line[m.end():].lstrip(",").strip())
    return bold, rest


def _parse_italic_line(line: str) -> tuple[str, str] | None:
    """
    Match a *Italic text* | remainder line.
    Returns (italic_part, remainder) or None.
    """
    m = _ITALIC_RE.match(line)
    if not m:
        return None
    italic = _clean(m.group(1))
    rest = _clean(line[m.end():].lstrip("|").strip())
    return italic, rest


def _extract_experience(lines: list[str]) -> list[dict]:
    """
    Parse experience blocks.
    Each block: **Company**, Location → *Title* | dates → bullet lines.
    """
    roles = []
    current: dict | None = None

    for raw_line in lines:
        line = raw_line.strip()

        bold = _parse_bold_line(line)
        if bold:
            if current:
                roles.append(current)
            company, location = bold
            current = {
                "company": company,
                "location": location,
                "title": "",
                "dates": "",
                "bullets": [],
            }
            continue

        if current and not current["title"]:
            italic = _parse_italic_line(line)
            if italic:
                current["title"], current["dates"] = italic
                continue

        if current:
            bullet = _BULLET_RE.match(line)
            if bullet:
                text = _clean(bullet.group(1))
                if text:
                    current["bullets"].append(text)
                continue
            # Continuation lines: append to last bullet
            if current["bullets"] and line and not line.startswith("#"):
                cleaned = _clean(line)
                if cleaned:
                    current["bullets"][-1] += " " + cleaned

    if current:
        roles.append(current)
    return roles


def _extract_education(lines: list[str]) -> list[dict]:
    """
    Parse education entries.
    Each entry: **Institution**, Location | Date → degree text.
    """
    entries = []
    current: dict | None = None

    for raw_line in lines:
        line = raw_line.strip()

        bold = _parse_bold_line(line)
        if bold:
            if current:
                entries.append(current)
            institution_part, rest = bold
            # rest may contain "Location | Date" or just "Location Date"
            date = ""
            if "|" in rest:
                loc_part, date = rest.split("|", 1)
                institution = f"{institution_part}, {loc_part.strip()}" if loc_part.strip() else institution_part
                date = _clean(date)
            else:
                institution = f"{institution_part}, {rest}" if rest else institution_part
            current = {"institution": institution, "degree": "", "date": date}
            continue

        if current and line and not line.startswith("#"):
            cleaned = _clean(line)
            if not cleaned:
                continue
            if not current["degree"]:
                current["degree"] = cleaned
            elif not current["date"] and re.match(r"^\d{2}/\d{4}", cleaned):
                current["date"] = cleaned
            else:
                current["degree"] += " " + cleaned

    if current:
        entries.append(current)
    return entries


def _extract_additional(lines: list[str]) -> list[str]:
    items = []
    current = ""
    for raw_line in lines:
        line = raw_line.strip()
        bullet = _BULLET_RE.match(line)
        if bullet:
            if current:
                items.append(current)
            current = _clean(bullet.group(1))
        elif current and line:
            current += " " + _clean(line)
    if current:
        items.append(current)
    return items


# ── public API ────────────────────────────────────────────────────────────────

def parse_cv(cv_path: str = None) -> dict:
    """
    Parse cv.md and return a content dict for resume_builder.build_resume().
    Falls back to content/base.py data if cv.md cannot be read or parsed.
    """
    path = cv_path or _DEFAULT_CV

    try:
        sections = _read_sections(path)

        name = sections["_NAME"][0] if sections.get("_NAME") else ""
        contact = next(
            (_clean(ln) for ln in sections.get("_NAME_BLOCK", []) if _clean(ln)),
            "",
        )

        summary_lines = sections.get("EXECUTIVE SUMMARY") or sections.get("SUMMARY") or []
        skills_lines  = sections.get("SKILLS AND CERTIFICATIONS") or sections.get("SKILLS") or []

        summary    = _extract_summary(summary_lines)
        skills     = _extract_skills(skills_lines, max_skills=8)
        experience = _extract_experience(sections.get("EXPERIENCE", []))
        education  = _extract_education(sections.get("EDUCATION", []))
        additional = _extract_additional(sections.get("ADDITIONAL", []))

        if not name or not experience:
            raise ValueError("Essential fields (name, experience) missing after parse.")

        return {
            "name": name,
            "contact": contact,
            "summary": summary,
            "skills": skills,
            "experience": experience,
            "education": education,
            "additional": additional,
        }

    except Exception as exc:
        print(f"[cv_parser] WARNING: {exc}. Falling back to content/base.py.")
        return _fallback()


def get_all_bullets(cv_path: str = None) -> list[dict]:
    """
    Return all experience bullets with metadata for tailor.py.

    Each item: {"role": slug, "company": name, "text": bullet, "dates": dates}
    """
    content = parse_cv(cv_path)
    bullets = []
    for role in content.get("experience", []):
        slug = re.sub(r"[^a-z0-9]+", "_", role["company"].lower()).strip("_")
        for text in role.get("bullets", []):
            bullets.append({
                "role": slug,
                "company": role["company"],
                "text": text,
                "dates": role.get("dates", ""),
            })
    return bullets


# ── fallback ──────────────────────────────────────────────────────────────────

def _fallback() -> dict:
    """Build content dict from the static content/base.py when cv.md is unavailable."""
    from content.base import NAME, CONTACT, EDUCATION, ADDITIONAL, SKILL_POOL, BULLETS, ROLES

    skills = [s[1] for s in SKILL_POOL[:8]]

    role_bullets: dict[str, list[str]] = {}
    for b in BULLETS.values():
        role_bullets.setdefault(b["role"], []).append(b["text"])

    experience = [
        {
            "company":  meta["company"],
            "location": meta["location"],
            "title":    meta["title"],
            "dates":    meta["dates"],
            "bullets":  role_bullets.get(role_key, []),
        }
        for role_key, meta in ROLES.items()
    ]

    return {
        "name":       NAME,
        "contact":    CONTACT,
        "summary":    "",   # base.py has no canonical summary constant
        "skills":     skills,
        "experience": experience,
        "education":  EDUCATION,
        "additional": ADDITIONAL,
    }


# ── CLI smoke-test ────────────────────────────────────────────────────────────

if __name__ == "__main__":
    d = parse_cv()
    print("name    :", d["name"])
    print("contact :", d["contact"][:60], "...")
    print("summary :", d["summary"][:80], "...")
    print("skills  :", len(d["skills"]))
    print("exp     :", len(d["experience"]), "roles")
    for r in d["experience"]:
        print(f"  {r['company']} — {len(r['bullets'])} bullets")
    print("edu     :", len(d["education"]))
    print("addl    :", len(d["additional"]))
    bullets = get_all_bullets()
    print("bullets :", len(bullets), "total")
