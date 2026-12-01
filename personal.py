"""
personal.py — where your personal files live
=============================================
Nothing personal is committed to this repo. These files stay on your machine (they are gitignored):

    cv.md                 your CV in markdown
    portals.yml           the companies and title filters you scan
    modes/_profile.md     your career profile for the AI modes
    config/personal.yml   contact line and work-authorization line for generated resumes

On Render, add the same files under Environment > Secret Files (name _profile.md as profile.md). Render mounts them read-only at
/etc/secrets/<file name>, and personal_path() finds them there when the local copy is missing.
"""

import os
from pathlib import Path

BASE = Path(__file__).parent
SECRETS_DIR = Path(os.environ.get("SECRETS_DIR", "/etc/secrets"))

PLACEHOLDER_CONTACT = "City, ST  •  phone  •  email  •  linkedin.com/in/your-profile  •  your-portfolio-url"


def personal_path(rel: str) -> Path:
    """Local file if present, else the Render secret file of the same name, else the local path (missing)."""
    local = BASE / rel
    if local.exists():
        return local
    name = Path(rel).name
    for candidate in (name, name.lstrip("_")):     # Render file names can't start with "_" (modes/_profile.md -> profile.md)
        secret = SECRETS_DIR / candidate
        if secret.exists():
            return secret
    return local


def load_personal() -> dict:
    """Read config/personal.yml: {contact: str, work_authorization: str}. Missing keys fall back to placeholders."""
    data: dict = {}
    p = personal_path("config/personal.yml")
    if p.exists():
        try:
            import yaml
            data = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
        except Exception:
            data = {}
    return {
        "contact": data.get("contact") or PLACEHOLDER_CONTACT,
        "work_authorization": data.get("work_authorization") or "",
    }
