"""
web_app.py — PunchCAREER Web Interface (production-ready)
=========================================================
Tabs: Dashboard · Evaluate · Resume · Tracker · Reports · Pipeline · Scanner

Fixes vs. previous version:
  - All tailor/resume_builder imports are LAZY (inside functions only)
  - ensure_data_files() creates missing data files on startup
  - RENDER flag drives hosted-vs-local feature gating
  - X-Accel-Buffering: no on SSE responses
  - /pipeline/remove endpoint
  - /health endpoint
  - gunicorn-compatible (no dev-server workarounds needed)
"""

import os
import re
import json
import subprocess
import threading
import webbrowser
from datetime import datetime
from pathlib import Path

import hashlib
import hmac
import time as _time

from personal import personal_path

from flask import (
    Flask, request, jsonify, send_file,
    render_template_string, session, redirect, Response,
    stream_with_context
)

# ── Config ────────────────────────────────────────────────────────────────────
app = Flask(__name__)
_secret = os.environ.get("SECRET_KEY")
if not _secret:
    import secrets as _sec
    _secret = _sec.token_hex(32)
app.secret_key = _secret
APP_PIN    = os.environ.get("APP_PIN", "")
BASE       = Path(__file__).parent
OUTPUT_DIR = BASE / "output"
OUTPUT_DIR.mkdir(exist_ok=True)

RENDER = os.environ.get("RENDER") is not None
HOSTED = RENDER   # alias for clarity

# ── Startup: ensure required data files exist ─────────────────────────────────

def ensure_data_files():
    """Create required data/config files if missing (fresh Render deploy or first run)."""
    files = {
        "data/applications.md": (
            "# Applications Tracker\n\n"
            "| # | Date | Company | Role | Score | Status | PDF | Report | Notes |\n"
            "|---|------|---------|------|-------|--------|-----|--------|-------|\n"
        ),
        "data/pipeline.md": "# Pipeline — Pending URLs\n\n",
    }
    for rel, default in files.items():
        p = BASE / rel
        p.parent.mkdir(exist_ok=True)
        if not p.exists():
            p.write_text(default, encoding="utf-8")

    # Auto-copy portals.yml from template if missing
    portals = BASE / "portals.yml"
    if personal_path("portals.yml").exists():
        portals = personal_path("portals.yml")
    portals_template = BASE / "templates" / "portals.example.yml"
    if not portals.exists() and portals_template.exists():
        import shutil
        shutil.copy(portals_template, portals)

    # Auto-copy _profile.md from template if missing
    profile = BASE / "modes" / "_profile.md"
    if personal_path("modes/_profile.md").exists():
        profile = personal_path("modes/_profile.md")
    profile_template = BASE / "modes" / "_profile.template.md"
    if not profile.exists() and profile_template.exists():
        import shutil
        shutil.copy(profile_template, profile)

ensure_data_files()

# ── Auth ──────────────────────────────────────────────────────────────────────

_PIN_TOKEN = hashlib.sha256(f"pin:{APP_PIN}".encode()).hexdigest()[:24] if APP_PIN else ""
_FAILS: dict = {}          # ip -> (count, first_fail_time); 5 wrong PINs lock that IP for 10 minutes


def pin_required():
    return bool(APP_PIN) and session.get("authed") != _PIN_TOKEN

import live_tab  # noqa: E402  Live Tracker + Applications tabs (Google Sheet)
live_tab.register(app, pin_required)

def gate():
    if pin_required():
        return redirect("/pin")

# ── Data helpers ──────────────────────────────────────────────────────────────

def read_file(rel):
    p = personal_path(rel)
    return p.read_text(encoding="utf-8") if p.exists() else ""

def parse_tracker():
    """Parse applications.md — columns: # | Date | Company | Role | Score | Status | PDF | Report | Notes"""
    rows = []
    for line in read_file("data/applications.md").splitlines():
        if not line.startswith("|"):
            continue
        stripped = line.strip("|").strip()
        if stripped.startswith("#") or stripped.startswith("---") or stripped.startswith("-|-"):
            continue
        cols = [c.strip() for c in line.strip("|").split("|")]
        if len(cols) >= 8 and cols[0] not in ("#", "---", ""):
            rows.append({
                "num":    cols[0],
                "date":   cols[1],
                "company":cols[2],
                "role":   cols[3],
                "score":  cols[4],   # Score BEFORE Status in applications.md
                "status": cols[5],
                "pdf":    cols[6],
                "report": cols[7],
                "notes":  cols[8] if len(cols) > 8 else "",
            })
    return rows

def parse_pipeline():
    urls = []
    for line in read_file("data/pipeline.md").splitlines():
        line = line.strip()
        if line.startswith("- [ ]"):
            parts = [p.strip() for p in line[5:].strip().split("|")]
            urls.append({
                "url":        parts[0] if len(parts) > 0 else "",
                "company":    parts[1] if len(parts) > 1 else "",
                "title":      parts[2] if len(parts) > 2 else "",
                "department": parts[3] if len(parts) > 3 else "",
                "apply_by":   parts[4] if len(parts) > 4 else "",
                "posted":     parts[5] if len(parts) > 5 else "",
                "score":      parts[6] if len(parts) > 6 else "",
                "reason":     parts[7] if len(parts) > 7 else "",
            })
    return urls

def list_reports():
    reports = []
    d = BASE / "reports"
    if d.exists():
        for f in sorted(d.glob("*.md"), reverse=True)[:60]:
            # extract date from filename like 001-company-2025-01-15.md
            date_match = re.search(r"(\d{4}-\d{2}-\d{2})", f.stem)
            date_str = date_match.group(1) if date_match else ""
            reports.append({"file": f.name, "name": f.stem, "date": date_str})
    return reports

def tracker_stats():
    rows = parse_tracker()
    total = len(rows)
    statuses = {}
    for r in rows:
        s = r["status"]
        statuses[s] = statuses.get(s, 0) + 1
    scores = []
    for r in rows:
        m = re.search(r"(\d+\.?\d*)/5", r["score"])
        if m:
            scores.append(float(m.group(1)))
    avg = round(sum(scores) / len(scores), 1) if scores else 0
    return {
        "total": total,
        "statuses": statuses,
        "avg_score": avg,
        "recent": rows[:5],
        "evaluated": statuses.get("Evaluated", 0),
        "applied": statuses.get("Applied", 0),
    }

def portal_count():
    """Number of companies the scanner covers (companies.yml + portals.yml, each counted once)."""
    try:
        from job_sources import load_targets
        targets, _, _ = load_targets()
        n = len({t["name"].lower() for t in targets})
        return str(n) if n else "0"
    except Exception:
        return "0"

def scan_last_run_count():
    """Return (count, date_str) of unique jobs from the last scan run, or (None, None)."""
    p = BASE / "data" / "scan-history.tsv"
    if not p.exists():
        return None, None
    try:
        lines = p.read_text(encoding="utf-8").splitlines()
        # TSV columns: url, title, company, date_found (or similar)
        # Find the most recent date and count entries from that date
        dates = []
        for line in lines:
            if not line.strip() or line.startswith("#"):
                continue
            parts = line.split("\t")
            if len(parts) >= 4:
                dates.append(parts[3].strip()[:10])
            elif len(parts) >= 1:
                dates.append("")
        if not dates:
            return None, None
        last_date = max(d for d in dates if d) if any(d for d in dates) else None
        if not last_date:
            return len(lines), "unknown date"
        count = sum(1 for d in dates if d == last_date)
        return count, last_date
    except Exception:
        return None, None

def pipeline_url_count():
    """Count lines in pipeline.md that are actual URLs."""
    count = 0
    for line in read_file("data/pipeline.md").splitlines():
        line = line.strip()
        if line.startswith("http"):
            count += 1
        elif line.startswith("- [ ]"):
            inner = line[5:].strip()
            if inner.startswith("http"):
                count += 1
    return count

def render_markdown(md: str) -> str:
    """Convert markdown to HTML for report display."""
    lines = md.splitlines()
    out = []
    i = 0
    while i < len(lines):
        line = lines[i]
        raw = line

        # Headings
        if line.startswith("### "):
            out.append(f"<h3>{_inline(line[4:])}</h3>")
            i += 1; continue
        if line.startswith("## "):
            out.append(f"<h2>{_inline(line[3:])}</h2>")
            i += 1; continue
        if line.startswith("# "):
            out.append(f"<h1>{_inline(line[2:])}</h1>")
            i += 1; continue

        # HR
        if re.match(r"^---+$", line.strip()):
            out.append("<hr>")
            i += 1; continue

        # Table: collect consecutive table lines
        if line.startswith("|"):
            table_lines = []
            while i < len(lines) and lines[i].startswith("|"):
                table_lines.append(lines[i])
                i += 1
            out.append(_render_table(table_lines))
            continue

        # Bullet list: collect consecutive bullet lines
        if line.startswith("- ") or line.startswith("* "):
            out.append("<ul>")
            while i < len(lines) and (lines[i].startswith("- ") or lines[i].startswith("* ")):
                out.append(f"<li>{_inline(lines[i][2:])}</li>")
                i += 1
            out.append("</ul>")
            continue

        # Code block
        if line.startswith("```"):
            code_lines = []
            i += 1
            while i < len(lines) and not lines[i].startswith("```"):
                code_lines.append(lines[i])
                i += 1
            i += 1  # skip closing ```
            out.append("<pre><code>" + "\n".join(code_lines) + "</code></pre>")
            continue

        # Blank line
        if line.strip() == "":
            out.append("<br>")
            i += 1; continue

        # Paragraph / normal line
        out.append(f"<p>{_inline(line)}</p>")
        i += 1

    return "\n".join(out)

def _inline(text: str) -> str:
    """Process inline markdown: bold, italic, code, links."""
    # Score highlight  e.g. **Score: 4.2/5**
    text = re.sub(
        r'\*\*(Score[^*]*?\d+\.?\d*/5[^*]*?)\*\*',
        r'<strong style="color:var(--accent)">\1</strong>',
        text
    )
    text = re.sub(r'\*\*(.+?)\*\*', r'<strong>\1</strong>', text)
    text = re.sub(r'\*(.+?)\*',     r'<em>\1</em>',         text)
    text = re.sub(r'`(.+?)`',       r'<code>\1</code>',     text)
    text = re.sub(r'\[([^\]]+)\]\(([^)]+)\)', r'<a href="\2" target="_blank">\1</a>', text)
    return text

def _render_table(lines: list) -> str:
    """Convert markdown table lines to HTML table."""
    html = ['<table>']
    for idx, line in enumerate(lines):
        cells = [c.strip() for c in line.strip("|").split("|")]
        # skip separator row
        if all(re.match(r"^-+$", c.strip()) for c in cells if c.strip()):
            continue
        tag = "th" if idx == 0 else "td"
        html.append("<tr>" + "".join(f"<{tag}>{_inline(c)}</{tag}>" for c in cells) + "</tr>")
    html.append("</table>")
    return "\n".join(html)

# ── PIN page ──────────────────────────────────────────────────────────────────

PIN_HTML = """<!DOCTYPE html><html><head><meta charset="UTF-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>PunchCAREER · Login</title>
<style>
*{box-sizing:border-box;margin:0;padding:0}
body{font-family:system-ui,sans-serif;background:#f8fafc;display:flex;align-items:center;justify-content:center;min-height:100vh}
.box{background:#f8fafc;border-radius:16px;padding:48px 44px;text-align:center;max-width:360px;width:90%;border:1px solid #e2e8f0}
h1{color:#0f172a;font-size:1.6rem;margin-bottom:8px}p{color:#64748b;margin-bottom:28px}
input{width:100%;padding:14px;font-size:1.4rem;text-align:center;letter-spacing:8px;background:#f8fafc;border:1px solid #cbd5e1;border-radius:8px;color:#0f172a;outline:none;font-family:monospace}
input:focus{border-color:#6366f1}
button{margin-top:16px;width:100%;padding:14px;font-size:1rem;font-weight:600;background:#6366f1;color:white;border:none;border-radius:8px;cursor:pointer}
button:hover{background:#4f46e5}.err{color:#b91c1c;margin-top:12px;font-size:.9rem}
</style></head><body><div class="box">
<h1>PunchCAREER</h1><p>Enter your access PIN</p>
<form method="post">
  <input type="password" name="pin" maxlength="8" autofocus placeholder="••••">
  <button>Unlock</button>
  {% if error %}<p class="err">Wrong PIN — try again</p>{% endif %}
</form></div></body></html>"""

@app.route("/pin", methods=["GET", "POST"])
def pin():
    error = False
    if HOSTED and not APP_PIN:
        return "Set APP_PIN in the Render dashboard (Environment) to open this app.", 503
    ip = request.headers.get("X-Forwarded-For", request.remote_addr or "").split(",")[0].strip()
    n, t0 = _FAILS.get(ip, (0, 0.0))
    if n >= 5 and _time.time() - t0 < 600:
        return "Too many wrong PINs. Try again in 10 minutes.", 429
    if request.method == "POST":
        if hmac.compare_digest(request.form.get("pin", ""), APP_PIN):
            _FAILS.pop(ip, None)
            session["authed"] = _PIN_TOKEN   # a token derived from the PIN, never the PIN itself
            return redirect("/")
        _FAILS[ip] = (n + 1 if _time.time() - t0 < 600 else 1, t0 if n and _time.time() - t0 < 600 else _time.time())
        error = True
    return render_template_string(PIN_HTML, error=error)

# ── Main shell ────────────────────────────────────────────────────────────────

def _shell():
    from ai_client import load_settings, has_valid_config
    hosted_badge = '<span class="badge badge-cloud">☁ Hosted</span>' if HOSTED else ""
    api_warn = ""
    _ai_cfg = load_settings()
    if not has_valid_config(_ai_cfg):
        api_warn = (
            '<div style="background:#fef3c7;border:1px solid #fef3c7;border-radius:8px;'
            'padding:10px 16px;font-size:.82rem;color:#b45309;margin-bottom:16px">'
            '<strong>No AI configured:</strong> Go to <a href="#" onclick="showTab(\'settings\')" '
            'style="color:#b45309;text-decoration:underline">AI Settings</a> — Groq is free and takes 1 minute to set up.</div>'
        )
    return f"""<!DOCTYPE html><html lang="en"><head>
<meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>PunchCAREER</title>
<link rel="preconnect" href="https://fonts.googleapis.com"><link href="https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700&display=swap" rel="stylesheet">
<style>
*{{box-sizing:border-box;margin:0;padding:0}}
:root{{--bg:#f6f7f9;--surface:#ffffff;--border:#e5e7eb;--text:#0f172a;--muted:#64748b;--accent:#4f46e5;--green:#16a34a;--red:#dc2626;--yellow:#d97706}}
body{{font-family:Inter,system-ui,-apple-system,"Segoe UI",sans-serif;background:var(--bg);color:var(--text);display:flex;height:100vh;overflow:hidden;font-size:14px;-webkit-font-smoothing:antialiased}}
a{{color:var(--accent)}}

/* Sidebar */
.sidebar{{width:224px;background:var(--surface);border-right:1px solid var(--border);display:flex;flex-direction:column;flex-shrink:0}}
.logo{{height:56px;padding:0 18px;font-weight:700;font-size:.98rem;letter-spacing:-.01em;display:flex;align-items:center;gap:10px;border-bottom:1px solid var(--border)}}
.logo-mark{{width:28px;height:28px;border-radius:8px;background:var(--accent);color:#fff;display:grid;place-items:center;font-size:.85rem;font-weight:700}}
nav{{flex:1;padding:12px 10px;overflow-y:auto;display:flex;flex-direction:column;gap:2px}}
.nav-btn{{display:flex;align-items:center;gap:10px;width:100%;padding:8px 10px;border:none;background:none;color:#475569;font-size:.86rem;font-weight:500;border-radius:8px;cursor:pointer;text-align:left;transition:background .12s,color .12s;font-family:inherit}}
.nav-btn:hover{{background:#f1f5f9;color:var(--text)}}
.nav-btn.active{{background:#eef2ff;color:var(--accent)}}
.nav-btn .icon{{width:18px;height:18px;flex:none;fill:none;stroke:currentColor;stroke-width:1.8;stroke-linecap:round;stroke-linejoin:round}}

/* Main */
.main{{flex:1;display:flex;flex-direction:column;overflow:hidden;min-width:0}}
.topbar{{height:56px;padding:0 24px;border-bottom:1px solid var(--border);display:flex;align-items:center;justify-content:space-between;background:var(--surface);gap:12px;flex:none}}
.topbar-left{{display:flex;align-items:baseline;gap:16px;min-width:0}}
.topbar h2{{font-size:1.05rem;font-weight:650;letter-spacing:-.01em;white-space:nowrap}}
#page-meta{{display:flex;align-items:center;white-space:nowrap}}
.topbar-right{{display:flex;align-items:center;gap:8px}}
.content{{flex:1;overflow-y:auto;padding:24px}}

/* Cards */
.cards{{display:grid;grid-template-columns:repeat(auto-fill,minmax(160px,1fr));gap:12px;margin-bottom:20px}}
.card{{background:var(--surface);border:1px solid var(--border);border-radius:12px;padding:16px}}
.card .num{{font-size:1.6rem;font-weight:650;color:var(--text)}}
.card .label{{font-size:.76rem;color:var(--muted);margin-top:4px}}

/* Tables */
.tbl-wrap{{overflow-x:auto}}
table{{width:100%;border-collapse:collapse;font-size:.83rem}}
th{{text-align:left;padding:9px 12px;color:var(--muted);border-bottom:1px solid var(--border);font-weight:500;white-space:nowrap}}
td{{padding:9px 12px;border-bottom:1px solid #f1f5f9;vertical-align:middle}}
tr:hover td{{background:#f8fafc}}

/* Status pills */
.pill{{display:inline-block;padding:2px 8px;border-radius:20px;font-size:.72rem;font-weight:600;white-space:nowrap}}
.pill-eval{{background:#eff6ff;color:#1d4ed8}}.pill-applied{{background:#dcfce7;color:#15803d}}
.pill-interview{{background:#f3e8ff;color:#6d28d9}}.pill-offer{{background:#d1fae5;color:#047857}}
.pill-rejected{{background:#fee2e2;color:#b91c1c}}.pill-skip{{background:#fef3c7;color:#b45309}}.pill-default{{background:#f1f5f9;color:var(--muted)}}
.score-high{{color:var(--green);font-weight:600}}.score-mid{{color:var(--yellow);font-weight:600}}.score-low{{color:var(--red);font-weight:600}}

/* Inputs */
.input-card{{background:var(--surface);border:1px solid var(--border);border-radius:12px;padding:20px;margin-bottom:16px}}
.input-card label{{display:block;font-size:.8rem;color:var(--muted);margin-bottom:6px;font-weight:500}}
.input-card h3{{font-size:.92rem;font-weight:600;margin-bottom:12px}}
input[type=text],input[type=url],input[type=password],textarea,select{{width:100%;padding:9px 12px;background:var(--surface);border:1px solid var(--border);border-radius:8px;color:var(--text);font-size:.86rem;font-family:inherit;outline:none;transition:border-color .15s,box-shadow .15s;resize:vertical}}
input:focus,textarea:focus,select:focus{{border-color:var(--accent);box-shadow:0 0 0 3px #4f46e51f}}
select{{cursor:pointer}}

/* Buttons */
.btn{{padding:8px 16px;border:1px solid transparent;border-radius:8px;font-size:.84rem;font-weight:600;cursor:pointer;transition:all .12s;font-family:inherit;display:inline-flex;align-items:center;gap:6px}}
.btn-primary{{background:var(--accent);color:#fff}}.btn-primary:hover{{background:#4338ca}}
.btn-primary:disabled{{background:#e2e8f0;color:var(--muted);cursor:not-allowed}}
.btn-sm{{padding:5px 10px;font-size:.78rem}}
.btn-red{{background:#fee2e2;color:#b91c1c}}.btn-red:hover{{background:#fecaca}}
.btn-ghost{{background:var(--surface);border:1px solid var(--border);color:#334155}}.btn-ghost:hover{{background:#f8fafc}}

/* In-page tabs */
.tabs{{display:inline-flex;gap:2px;margin-bottom:16px;background:#f1f5f9;border-radius:10px;padding:3px}}
.tab{{padding:6px 12px;border:none;border-radius:8px;background:none;color:var(--muted);cursor:pointer;font-size:.82rem;font-family:inherit;font-weight:500}}
.tab.active{{background:var(--surface);color:var(--text);box-shadow:0 1px 2px rgba(15,23,42,.08)}}

/* Stream / report output */
.stream-box{{background:#f8fafc;border:1px solid var(--border);border-radius:8px;padding:14px;font-family:"Cascadia Code","Fira Code",monospace;font-size:.78rem;white-space:pre-wrap;max-height:480px;overflow-y:auto;color:#334155;line-height:1.7}}
.steps{{display:flex;gap:6px;flex-wrap:wrap;margin:12px 0}}
.step-item{{display:flex;align-items:center;gap:5px;font-size:.76rem;padding:4px 10px;border-radius:20px;background:var(--surface);border:1px solid var(--border);color:var(--muted)}}
.step-item.done{{background:#f0fdf4;border-color:#bbf7d0;color:#15803d}}.step-item.active{{background:#eef2ff;border-color:#c7d2fe;color:var(--accent)}}
.dl-row{{display:flex;gap:10px;margin-top:14px;flex-wrap:wrap}}
.dl-btn{{padding:10px 16px;border-radius:8px;font-weight:600;font-size:.86rem;text-decoration:none;display:inline-flex;align-items:center;gap:6px;cursor:pointer;border:none;font-family:inherit}}
.dl-pdf{{background:var(--red);color:#fff}}.dl-docx{{background:#1d4ed8;color:#fff}}
.report-body{{background:var(--surface);border:1px solid var(--border);border-radius:8px;padding:20px;font-size:.84rem;line-height:1.8;overflow-y:auto}}
.report-body h1,.report-body h2,.report-body h3{{color:var(--text);margin:16px 0 8px}}
.report-body h1{{font-size:1.1rem;border-bottom:1px solid var(--border);padding-bottom:6px}}.report-body h2{{font-size:.98rem}}.report-body h3{{font-size:.9rem}}
.report-body table{{margin:10px 0;border-collapse:collapse;width:100%}}
.report-body td,.report-body th{{border:1px solid var(--border);padding:6px 10px;font-size:.8rem}}.report-body th{{background:#f8fafc;color:var(--muted)}}
.report-body hr{{border:none;border-top:1px solid var(--border);margin:14px 0}}
.report-body ul{{padding-left:20px;margin:8px 0}}.report-body li{{margin:3px 0}}.report-body p{{margin:4px 0}}
.report-body pre{{background:#f8fafc;border:1px solid var(--border);border-radius:6px;padding:12px;overflow-x:auto;font-size:.78rem;margin:8px 0}}
.report-body code{{font-family:monospace;font-size:.82rem;background:#f1f5f9;padding:1px 4px;border-radius:3px}}
.report-body a{{color:var(--accent);text-decoration:none}}

.welcome-card{{text-align:center;padding:48px 24px;color:var(--muted)}}
.welcome-card .icon{{font-size:3rem;margin-bottom:16px}}.welcome-card h3{{color:var(--text);margin-bottom:8px;font-size:1.05rem}}
@keyframes spin{{to{{transform:rotate(360deg)}}}}
.spin{{display:inline-block;width:14px;height:14px;border:2px solid var(--border);border-top-color:var(--accent);border-radius:50%;animation:spin .7s linear infinite;vertical-align:middle;margin-right:6px}}
.filter-bar{{display:flex;gap:8px;margin-bottom:16px;flex-wrap:wrap}}.filter-bar input{{flex:1;min-width:160px}}.filter-bar select{{width:auto;min-width:140px}}
.info-banner{{background:#eff6ff;border:1px solid #bfdbfe;border-radius:10px;padding:14px 18px;font-size:.84rem;color:#1e40af;line-height:1.7;margin-bottom:16px}}
.info-banner strong{{color:#1e3a8a}}
::-webkit-scrollbar{{width:8px;height:8px}}::-webkit-scrollbar-track{{background:transparent}}
::-webkit-scrollbar-thumb{{background:#d4d8de;border-radius:8px;border:2px solid transparent;background-clip:content-box}}

@media(max-width:640px){{
  .sidebar{{width:56px}}.sidebar .nav-btn span{{display:none}}.logo span:not(.logo-mark){{display:none}}.logo{{padding:0 14px}}
  .content{{padding:12px}}.topbar{{padding:0 12px}}#page-meta{{display:none}}.cards{{grid-template-columns:repeat(2,1fr)}}
}}

</style>
</head>
<body>

<!-- Sidebar -->
<aside class="sidebar">
  <div class="logo">
    <span class="logo-mark">P</span>
    <span class="logo-text">PunchCAREER</span>
  </div>
  <nav>
    <button class="nav-btn" id="nav-live" onclick="showTab('live')"><svg class="icon" viewBox="0 0 24 24"><path d="M3 12h4l3-8 4 16 3-8h4"/></svg><span>Live Tracker</span></button>
    <button class="nav-btn" id="nav-applications" onclick="showTab('applications')"><svg class="icon" viewBox="0 0 24 24"><rect x="4" y="3" width="16" height="18" rx="2"/><path d="M8 8h8M8 12h8M8 16h5"/></svg><span>Applications</span></button>
    <button class="nav-btn" id="nav-scanner" onclick="showTab('scanner')"><svg class="icon" viewBox="0 0 24 24"><circle cx="11" cy="11" r="7"/><path d="m20 20-3.5-3.5"/></svg><span>Scanner</span></button>
    <button class="nav-btn" id="nav-resume" onclick="showTab('resume')"><svg class="icon" viewBox="0 0 24 24"><path d="M14 3H6a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V9z"/><path d="M14 3v6h6M8 13h8M8 17h6"/></svg><span>Resume Builder</span></button>
    <button class="nav-btn" id="nav-cvmd" onclick="showTab('cvmd')"><svg class="icon" viewBox="0 0 24 24"><path d="M12 20h9"/><path d="M16.5 3.5a2.1 2.1 0 0 1 3 3L7 19l-4 1 1-4z"/></svg><span>My CV</span></button>
    <button class="nav-btn" id="nav-settings" onclick="showTab('settings')"><svg class="icon" viewBox="0 0 24 24"><circle cx="12" cy="12" r="3"/><path d="M12 2v3M12 19v3M4.2 4.2l2.1 2.1M17.7 17.7l2.1 2.1M2 12h3M19 12h3M4.2 19.8l2.1-2.1M17.7 6.3l2.1-2.1"/></svg><span>AI Settings</span></button>
  </nav>
</aside>

<!-- Main -->
<div class="main">
  <div class="topbar">
    <div class="topbar-left"><h2 id="page-title">Live Tracker</h2><div id="page-meta"></div></div>
    <div class="topbar-right" id="page-actions"></div>
  </div>
  <div class="content" id="content">

    <div style="color:var(--muted);padding:40px;text-align:center"><span class="spin"></span> Loading…</div>
  </div>
</div>

<script>
const HOSTED = {'true' if HOSTED else 'false'};
const TABS = ['live','applications','scanner','settings','resume','cvmd'];
let activeTab = '';

function showTab(tab) {{
  activeTab = tab;
  TABS.forEach(t => document.getElementById('nav-'+t)?.classList.toggle('active', t===tab));
  const titles = {{
    live:'Live Tracker', applications:'Applications', dashboard:'Dashboard', evaluate:'Evaluate Job Description',
    resume:'Resume Builder', tracker:'Application Tracker',
    reports:'Evaluation Reports', pipeline:'Pipeline Inbox', scanner:'Scanner',
    settings:'AI Provider Settings', cvmd:'My CV'
  }};
  document.getElementById('page-title').textContent = titles[tab] || tab;
  document.getElementById('page-meta').innerHTML = ''; document.getElementById('page-actions').innerHTML = '';
  loadTab(tab);
}}

async function loadTab(tab) {{
  document.getElementById('content').innerHTML =
    '<div style="color:var(--muted);padding:40px;text-align:center"><span class="spin"></span> Loading…</div>';
  try {{
    const r = await fetch('/tab/'+tab);
    const html = await r.text();
    const el = document.getElementById('content');
    el.innerHTML = html;
    // Re-execute any <script> tags injected via innerHTML (browsers skip them)
    el.querySelectorAll('script').forEach(old => {{
      const s = document.createElement('script');
      s.textContent = old.textContent;
      document.head.appendChild(s).remove();
    }});
  }} catch(e) {{
    document.getElementById('content').innerHTML =
      '<p style="color:var(--red);padding:20px">Error loading tab: '+e.message+'</p>';
  }}
}}

// ── Evaluate ──────────────────────────────────────────────────────────────────
function startEval() {{
  const url  = document.getElementById('ev-url')?.value.trim() || '';
  const text = document.getElementById('ev-text')?.value.trim() || '';
  const mode = document.getElementById('ev-mode')?.value || 'pipeline';
  const input = url || text;
  if (!input) {{ alert('Paste a job URL or description first.'); return; }}

  const btn = document.getElementById('ev-btn');
  btn.disabled = true;
  document.getElementById('ev-output').style.display = 'block';
  const box = document.getElementById('ev-stream');
  box.textContent = '';
  document.getElementById('ev-downloads').style.display = 'none';

  // Reset steps
  ['step-fetch','step-eval','step-resume','step-done'].forEach(id => {{
    const el = document.getElementById(id);
    if (el) {{ el.className = 'step-item'; }}
  }});

  const qs = new URLSearchParams({{url, text, mode}});
  const es = new EventSource('/stream/evaluate?' + qs.toString());

  es.onmessage = e => {{
    try {{
      const d = JSON.parse(e.data);
      if (d.type === 'step') {{
        const el = document.getElementById('step-'+d.step);
        if (el) el.className = 'step-item ' + (d.done ? 'done' : 'active');
      }}
      if (d.type === 'chunk') {{
        box.textContent += d.text;
        box.scrollTop = box.scrollHeight;
      }}
      if (d.type === 'resume') {{
        const dl = document.getElementById('ev-downloads');
        dl.style.display = 'flex';
        const pdfBtn = document.getElementById('ev-dl-pdf');
        const docxBtn = document.getElementById('ev-dl-docx');
        if (d.pdf && !HOSTED) {{
          pdfBtn.href = '/download?file='+encodeURIComponent(d.pdf);
          pdfBtn.style.display = 'inline-flex';
        }} else {{
          pdfBtn.style.display = 'none';
        }}
        if (d.docx) {{
          docxBtn.href = '/download?file='+encodeURIComponent(d.docx);
          docxBtn.style.display = 'inline-flex';
        }}
        const stepEl = document.getElementById('step-resume');
        if (stepEl) stepEl.className = 'step-item done';
      }}
      if (d.type === 'done') {{
        btn.disabled = false;
        const stepEl = document.getElementById('step-done');
        if (stepEl) stepEl.className = 'step-item done';
        es.close();
      }}
      if (d.type === 'error') {{
        box.textContent += '\\n\\nERROR: ' + d.msg;
        btn.disabled = false;
        es.close();
      }}
    }} catch(err) {{}}
  }};
  es.onerror = () => {{
    box.textContent += '\\n\\n[Connection closed]';
    btn.disabled = false;
    es.close();
  }};
}}

// ── Resume builder ────────────────────────────────────────────────────────────
async function buildResume() {{
  const btn = document.getElementById('rb-btn');
  btn.disabled = true;
  btn.textContent = '⏳ Building…';
  document.getElementById('resume-results').style.display = 'none';

  const url  = document.getElementById('rb-url')?.value.trim() || '';
  const jd   = document.getElementById('rb-text')?.value.trim() || '';
  if (!url && !jd) {{
    alert('Paste a job URL or description first.');
    btn.disabled = false;
    btn.textContent = '📄 Build Resume';
    return;
  }}

  try {{
    const r = await fetch('/generate', {{
      method: 'POST',
      headers: {{'Content-Type': 'application/json'}},
      body: JSON.stringify({{url, jd_text: jd}})
    }});
    const d = await r.json();
    if (d.error) {{
      alert('❌ ' + d.error);
    }} else {{
      document.getElementById('resume-results').style.display = 'block';

      const archetypeMap = {{
        supply_chain: '🏭 Supply Chain',
        ops_manager:  '⚙️ Operations',
        consulting:   '📊 Consulting',
        analyst:      '📈 Analyst'
      }};
      document.getElementById('resume-archetype').textContent =
        archetypeMap[d.archetype] || '🎯 ' + (d.archetype || 'General');

      const pct = d.coverage_pct || 0;
      const fill = document.getElementById('resume-coverage-fill');
      fill.style.width = pct + '%';
      fill.style.background = pct >= 70 ? '#16a34a' : pct >= 50 ? '#d97706' : '#dc2626';
      document.getElementById('resume-coverage-pct').textContent = pct + '%';

      const chip = (k, bg, fg) =>
        `<span style="background:${{bg}};color:${{fg}};border-radius:4px;padding:2px 8px;font-size:.75rem">${{k}}</span>`;
      document.getElementById('resume-matched').innerHTML =
        (d.matched || []).map(k => chip(k, '#dcfce7', '#ffffff')).join(' ');
      document.getElementById('resume-missing').innerHTML =
        (d.missing || []).map(k => chip(k, '#fee2e2', '#b91c1c')).join(' ');

      const dlLink = document.getElementById('resume-download');
      if (d.docx_file) {{
        dlLink.href = '/download?file=' + encodeURIComponent(d.docx_file);
        dlLink.style.display = 'inline-flex';
      }}
    }}
  }} catch(e) {{
    alert('❌ Request failed: ' + e.message);
  }}
  btn.disabled = false;
  btn.textContent = '📄 Build Resume';
}}

// ── Pipeline ──────────────────────────────────────────────────────────────────
async function addPipeline() {{
  const url     = document.getElementById('pl-url').value.trim();
  if (!url) return;
  const company = document.getElementById('pl-company')?.value.trim() || '';
  const title   = document.getElementById('pl-title')?.value.trim()   || '';
  const dept    = document.getElementById('pl-dept')?.value.trim()    || '';
  const apply_by = document.getElementById('pl-applyby')?.value.trim() || '';
  const r = await fetch('/pipeline/add', {{
    method: 'POST',
    headers: {{'Content-Type': 'application/json'}},
    body: JSON.stringify({{url, company, title, department: dept, apply_by}})
  }});
  const d = await r.json();
  if (d.ok) {{
    ['pl-url','pl-company','pl-title','pl-dept','pl-applyby'].forEach(id => {{
      const el = document.getElementById(id); if (el) el.value = '';
    }});
    loadTab('pipeline');
  }}
}}

async function removePipeline(url) {{
  await fetch('/pipeline/remove', {{
    method: 'POST',
    headers: {{'Content-Type': 'application/json'}},
    body: JSON.stringify({{url}})
  }});
  loadTab('pipeline');
}}

function evalFromPipeline(url) {{
  showTab('evaluate');
  setTimeout(() => {{
    const el = document.getElementById('ev-url');
    if (el) {{ el.value = url; }}
  }}, 300);
}}

// ── Scanner ───────────────────────────────────────────────────────────────────
async function runScan() {{
  const btn = document.getElementById('scan-btn');
  btn.disabled = true;
  const out = document.getElementById('scan-out');
  out.textContent = 'Running scanner…\\n';
  try {{
    const r = await fetch('/scanner/run', {{method: 'POST'}});
    const d = await r.json();
    out.textContent = d.output || d.error || 'Done.';
  }} catch(e) {{
    out.textContent = 'Error: ' + e.message;
  }}
  btn.disabled = false;
}}

// ── Reports ───────────────────────────────────────────────────────────────────
async function loadReport(file) {{
  const view = document.getElementById('report-view');
  if (!view) return;
  view.innerHTML = '<span class="spin"></span> Loading…';
  const r = await fetch('/reports/read?file='+encodeURIComponent(file));
  const d = await r.json();
  view.innerHTML = d.html || '<p style="color:var(--red)">Not found</p>';

  // Highlight active report in list
  document.querySelectorAll('.report-list-btn').forEach(b =>
    b.classList.toggle('active', b.dataset.file === file)
  );
}}

// ── Input panel toggle ────────────────────────────────────────────────────────
function switchInput(prefix, which) {{
  ['url','text'].forEach(t => {{
    const panel = document.getElementById(prefix+'-panel-'+t);
    if (panel) panel.style.display = (t===which ? 'block' : 'none');
  }});
  document.querySelectorAll('#'+prefix+'-tabs .tab').forEach((b,i) =>
    b.classList.toggle('active', i === (which==='url' ? 0 : 1))
  );
}}

// ── Tracker filter ────────────────────────────────────────────────────────────
function filterTracker() {{
  const q   = (document.getElementById('tr-search')?.value || '').toLowerCase();
  const st  = document.getElementById('tr-status')?.value || '';
  document.querySelectorAll('#tracker-tbody tr').forEach(row => {{
    const txt = row.textContent.toLowerCase();
    const statusCell = row.querySelector('.tracker-status')?.textContent.trim() || '';
    const matchQ  = !q  || txt.includes(q);
    const matchSt = !st || statusCell === st;
    row.style.display = (matchQ && matchSt) ? '' : 'none';
  }});
}}

// ── Boot ──────────────────────────────────────────────────────────────────────
showTab('live');
</script>
</body></html>"""

def _setup_status_card():
    """Status card shown on dashboard: setup health + data storage info."""
    from ai_client import load_settings, has_valid_config, get_active_provider
    _ai_cfg  = load_settings()
    _provider = get_active_provider(_ai_cfg)
    _provider_labels = {"anthropic": "Anthropic Claude", "openai": "OpenAI", "ollama": "Ollama (local)"}
    has_ai      = has_valid_config(_ai_cfg)
    has_cv      = personal_path("cv.md").exists()
    has_portals = personal_path("portals.yml").exists()
    has_profile = personal_path("modes/_profile.md").exists()
    storage_msg = (
        "Data is stored on this server but <strong>resets on redeploy</strong>. "
        "Run locally for persistent tracker/reports."
        if HOSTED else
        f"Data stored locally in <code>{BASE}/data/</code>"
    )

    def _row(label, ok, fix=""):
        icon  = "✅" if ok else "⚠️"
        color = "var(--green)" if ok else "var(--yellow)"
        note  = f' <span style="color:var(--muted);font-size:.75rem">— {fix}</span>' if (not ok and fix) else ""
        return f'<div style="padding:4px 0;font-size:.82rem"><span style="color:{color}">{icon}</span> {label}{note}</div>'

    ai_label = _provider_labels.get(_provider, _provider)
    rows = (
        _row(f"AI provider ({ai_label})", has_ai,
             '<a href="#" onclick="showTab(\'settings\')" style="color:var(--yellow)">Configure in AI Settings</a>')
        + _row("CV (cv.md)", has_cv, "Add cv.md to the project root")
        + _row("portals.yml", has_portals, "Auto-copied from template on next startup")
        + _row("modes/_profile.md", has_profile, "Auto-copied from template on next startup")
    )
    return f"""
    <div class="input-card" style="margin-top:0">
      <div style="display:flex;align-items:center;justify-content:space-between;margin-bottom:10px">
        <h3 style="margin:0;font-size:.9rem">Setup Status</h3>
        <span style="font-size:.75rem;color:var(--muted)">{storage_msg}</span>
      </div>
      {rows}
    </div>"""

# ── Routes: shell + health ────────────────────────────────────────────────────

@app.route("/")
def index():
    if g := gate(): return g
    return _shell()

@app.route("/health")
def health():
    from ai_client import load_settings, has_valid_config, get_active_provider
    _s = load_settings()
    return jsonify(
        ok=True,
        hosted=HOSTED,
        cv=personal_path("cv.md").exists(),
        ai_provider=get_active_provider(_s),
        ai_configured=has_valid_config(_s),
    )

# ── Tab: Dashboard ────────────────────────────────────────────────────────────

@app.route("/tab/dashboard")
def tab_dashboard():
    if g := gate(): return g
    s = tracker_stats()

    # ── Stat tiles data ───────────────────────────────────────────────────────
    scan_count, scan_date = scan_last_run_count()
    if scan_count is None:
        jobs_found_num = "—"
        jobs_found_sub = "Run a scan"
    else:
        jobs_found_num = str(scan_count)
        jobs_found_sub = f"last scan · {scan_date}" if scan_date and scan_date != "unknown date" else "last scan"

    rows_all = parse_tracker()
    active_statuses = {"Applied", "Interview", "Offer"}
    applied_count = sum(1 for r in rows_all if r["status"] in active_statuses)

    pipe_count = pipeline_url_count()

    # Count unscored pipeline jobs
    pipeline_jobs = parse_pipeline()
    unscored = [j for j in pipeline_jobs if not j.get("score")]
    unscored_count = len(unscored)

    if unscored_count > 0:
        cta_tile = f"""
      <div style="background:#eff6ff;border:1px solid #3b82f6;border-radius:10px;padding:18px 20px;cursor:pointer"
           onclick="showTab('pipeline')">
        <div style="font-size:2rem;font-weight:700;color:#1d4ed8">{unscored_count}</div>
        <div style="font-size:.8rem;color:#1d4ed8;margin-top:4px">Unscored jobs → Score now</div>
      </div>"""
    else:
        cta_tile = ""

    stat_tiles = f"""
    <div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(140px,1fr));gap:12px;margin-bottom:20px">
      <div style="background:var(--surface);border:1px solid var(--border);border-radius:10px;padding:18px 20px">
        <div style="font-size:2rem;font-weight:700;color:var(--accent)">{jobs_found_num}</div>
        <div style="font-size:.8rem;color:var(--muted);margin-top:4px">{jobs_found_sub}</div>
      </div>
      <div style="background:var(--surface);border:1px solid var(--border);border-radius:10px;padding:18px 20px">
        <div style="font-size:2rem;font-weight:700;color:var(--green)">{applied_count}</div>
        <div style="font-size:.8rem;color:var(--muted);margin-top:4px">Applied / Active</div>
      </div>
      <div style="background:var(--surface);border:1px solid var(--border);border-radius:10px;padding:18px 20px">
        <div style="font-size:2rem;font-weight:700;color:var(--yellow)">{pipe_count}</div>
        <div style="font-size:.8rem;color:var(--muted);margin-top:4px">In pipeline</div>
      </div>
      {cta_tile}
    </div>"""

    # ── Recent Applied / Active jobs ──────────────────────────────────────────
    recent_applied = [r for r in rows_all if r["status"] in active_statuses][:5]
    applied_pill_map = {
        "Applied": "pill-applied", "Interview": "pill-interview", "Offer": "pill-offer",
    }
    if recent_applied:
        applied_items = ""
        for r in recent_applied:
            pcls = applied_pill_map.get(r["status"], "pill-default")
            applied_items += (
                f'<div style="display:flex;align-items:center;justify-content:space-between;'
                f'padding:10px 0;border-bottom:1px solid var(--border)">'
                f'<div>'
                f'<div style="font-weight:500;font-size:.88rem">{r["company"]}</div>'
                f'<div style="color:var(--muted);font-size:.78rem">{r["role"][:60]}</div>'
                f'</div>'
                f'<div style="display:flex;align-items:center;gap:10px;flex-shrink:0">'
                f'<span style="font-size:.75rem;color:var(--muted)">{r["date"]}</span>'
                f'<span class="pill {pcls}">{r["status"]}</span>'
                f'</div>'
                f'</div>'
            )
        recent_applied_section = f"""
    <div class="input-card" style="margin-bottom:16px">
      <div style="display:flex;align-items:center;justify-content:space-between;margin-bottom:14px">
        <h3 style="margin:0">Recent Applications</h3>
        <button class="btn btn-ghost btn-sm" onclick="showTab('applications')">View all →</button>
      </div>
      {applied_items}
    </div>"""
    else:
        recent_applied_section = """
    <div class="input-card" style="margin-bottom:16px">
      <h3 style="margin-bottom:10px">Recent Applications</h3>
      <p style="color:var(--muted);font-size:.85rem">No active applications yet — evaluate a JD and apply to get started.</p>
    </div>"""

    if s["total"] == 0:
        return stat_tiles + recent_applied_section + """
        <div class="welcome-card">
          <div class="icon">🚀</div>
          <h3>Welcome to PunchCAREER!</h3>
          <p style="margin-bottom:24px;line-height:1.7">No applications yet — start by evaluating a job description.<br>
          Paste a job URL or description in the Evaluate tab to begin.</p>
          <button class="btn btn-primary" onclick="showTab('evaluate')">⚡ Evaluate a JD</button>
        </div>"""

    status_pills = ""
    for st, cnt in sorted(s["statuses"].items(), key=lambda x: -x[1]):
        cls = {
            "Evaluated": "pill-eval", "Applied": "pill-applied",
            "Interview": "pill-interview", "Offer": "pill-offer",
            "Rejected": "pill-rejected", "SKIP": "pill-skip",
        }.get(st, "pill-default")
        status_pills += f'<span class="pill {cls}" style="margin:3px">{st}: {cnt}</span> '

    recent_rows = ""
    for r in s["recent"]:
        sc_val = 0.0
        m = re.search(r"(\d+\.?\d*)/5", r["score"])
        if m:
            sc_val = float(m.group(1))
        sc_cls = "score-high" if sc_val >= 4.0 else "score-mid" if sc_val >= 3.0 else "score-low"
        st = r["status"]
        pill_cls = {
            "Evaluated": "pill-eval", "Applied": "pill-applied",
            "Interview": "pill-interview", "Offer": "pill-offer",
            "Rejected": "pill-rejected", "SKIP": "pill-skip",
        }.get(st, "pill-default")
        recent_rows += f"""<tr>
          <td style="color:var(--muted);font-size:.78rem">{r['num']}</td>
          <td style="font-weight:500">{r['company']}</td>
          <td style="color:var(--muted);font-size:.8rem">{r['role'][:45]}</td>
          <td><span class="pill {pill_cls}">{st}</span></td>
          <td class="{sc_cls}">{r['score']}</td>
        </tr>"""

    return stat_tiles + recent_applied_section + f"""
    <div class="cards">
      <div class="card"><div class="num">{s['total']}</div><div class="label">Total Applications</div></div>
      <div class="card card-green"><div class="num">{s['avg_score']}</div><div class="label">Avg Score /5</div></div>
      <div class="card card-yellow"><div class="num">{s['evaluated']}</div><div class="label">Evaluated</div></div>
      <div class="card card-green"><div class="num">{s['applied']}</div><div class="label">Applied</div></div>
    </div>

    <div class="input-card" style="margin-bottom:16px">
      <h3>Status Breakdown</h3>
      <div style="display:flex;flex-wrap:wrap;gap:4px">{status_pills or '<span style="color:var(--muted);font-size:.85rem">No data yet</span>'}</div>
    </div>

    <div class="input-card">
      <div style="display:flex;align-items:center;justify-content:space-between;margin-bottom:14px">
        <h3 style="margin:0">All Recent</h3>
        <button class="btn btn-ghost btn-sm" onclick="showTab('applications')">View all →</button>
      </div>
      <div class="tbl-wrap"><table>
        <thead><tr><th>#</th><th>Company</th><th>Role</th><th>Status</th><th>Score</th></tr></thead>
        <tbody>{recent_rows}</tbody>
      </table></div>
    </div>

    <div style="display:flex;gap:10px;flex-wrap:wrap;margin-bottom:20px">
      <button class="btn btn-primary" onclick="showTab('evaluate')">⚡ Evaluate a JD</button>
      <button class="btn btn-ghost" onclick="showTab('applications')">📊 Full Tracker</button>
      <button class="btn btn-ghost" onclick="showTab('pipeline')">📥 Pipeline Inbox</button>
    </div>
    {_setup_status_card()}"""

# ── Tab: Evaluate ─────────────────────────────────────────────────────────────

@app.route("/tab/evaluate")
def tab_evaluate():
    if g := gate(): return g
    has_key = bool(os.environ.get("ANTHROPIC_API_KEY"))
    mode_note = ""
    if not has_key:
        mode_note = (
            '<p style="font-size:.78rem;color:var(--yellow);margin-bottom:12px">'
            '⚠ No API key — evaluation skipped, resume generation only. '
            + ('Set <strong>ANTHROPIC_API_KEY</strong> in Render dashboard → Environment.' if HOSTED else 'Set <strong>ANTHROPIC_API_KEY</strong> env var.')
            + '</p>'
        )

    return f"""
    <div class="input-card">
      <div style="display:flex;align-items:center;justify-content:space-between;margin-bottom:14px;flex-wrap:wrap;gap:8px">
        <h3 style="margin:0">Job Description Input</h3>
        <select id="ev-mode" style="width:auto;padding:7px 12px;font-size:.82rem">
          <option value="pipeline">Full Pipeline (Eval + Resume)</option>
          <option value="evaluate_only">Evaluate Only (no resume)</option>
          <option value="resume_only">Resume Only (no evaluation)</option>
        </select>
      </div>
      {mode_note}

      <div class="tabs" id="evaluate-tabs">
        <button class="tab active" onclick="switchInput('ev','url')">🔗 Job URL</button>
        <button class="tab" onclick="switchInput('ev','text')">📋 Paste Text</button>
      </div>

      <div id="ev-panel-url">
        <label>Job posting URL</label>
        <input type="url" id="ev-url" placeholder="https://careers.company.com/jobs/...">
      </div>
      <div id="ev-panel-text" style="display:none">
        <label>Paste full job description</label>
        <textarea id="ev-text" rows="8" placeholder="Paste the complete job description here…"></textarea>
      </div>

      <button class="btn btn-primary" id="ev-btn" onclick="startEval()"
        style="margin-top:16px;width:100%;padding:13px;justify-content:center;font-size:.95rem">
        ⚡ Run Pipeline
      </button>
    </div>

    <div id="ev-output" style="display:none">
      <div class="input-card">
        <div class="steps">
          <div class="step-item" id="step-fetch">1 Fetch JD</div>
          <div class="step-item" id="step-eval">2 Evaluate</div>
          <div class="step-item" id="step-resume">3 Resume</div>
          <div class="step-item" id="step-done">4 Done</div>
        </div>
        <div style="font-size:.78rem;color:var(--muted);margin-bottom:8px">Live output</div>
        <div class="stream-box" id="ev-stream"></div>
        <div class="dl-row" id="ev-downloads" style="display:none">
          <a class="dl-btn dl-pdf"  id="ev-dl-pdf"  download>⬇ Download PDF</a>
          <a class="dl-btn dl-docx" id="ev-dl-docx" download>⬇ Download DOCX</a>
        </div>
        {"<p style='font-size:.78rem;color:var(--muted);margin-top:8px'>PDF generation requires local install. Download DOCX and open in Word.</p>" if HOSTED else ""}
      </div>
    </div>"""

# ── Tab: Resume ───────────────────────────────────────────────────────────────

@app.route("/tab/resume")
def tab_resume():
    if g := gate(): return g
    hosted_note = ""
    if HOSTED:
        hosted_note = (
            '<div class="info-banner">'
            '<strong>PDF on hosted version:</strong> PDF generation requires a local LibreOffice/Word install. '
            'Download the DOCX file and open it in Microsoft Word to save as PDF.</div>'
        )
    return f"""{hosted_note}
    <div class="input-card">
      <h3>📄 Resume Builder</h3>
      <p style="color:var(--muted);margin:0 0 14px;font-size:.88rem">
        Paste a job description or URL to generate a tailored, ATS-optimised resume.
      </p>
      <div class="tabs" id="rb-tabs">
        <button class="tab active" onclick="switchInput('rb','url')">🔗 Job URL</button>
        <button class="tab" onclick="switchInput('rb','text')">📋 Paste JD</button>
      </div>
      <div id="rb-panel-url">
        <label>Job posting URL</label>
        <input type="url" id="rb-url" placeholder="https://careers.company.com/jobs/...">
      </div>
      <div id="rb-panel-text" style="display:none">
        <label>Paste full job description</label>
        <textarea id="rb-text" rows="8" placeholder="Paste the complete job description here…"></textarea>
      </div>
      <button class="btn btn-primary" id="rb-btn" onclick="buildResume()"
        style="margin-top:16px;width:100%;padding:13px;justify-content:center">
        📄 Build Resume
      </button>
    </div>

    <div id="resume-results" style="display:none;margin-top:16px">
      <div class="input-card" style="padding:20px">
        <div style="display:flex;align-items:center;gap:10px;margin-bottom:16px">
          <span style="color:var(--muted);font-size:.82rem">🎯 Archetype</span>
          <span id="resume-archetype" style="background:var(--accent);color:white;border-radius:6px;
            padding:3px 12px;font-size:.82rem;font-weight:600"></span>
        </div>

        <div style="margin-bottom:16px">
          <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:4px">
            <span style="font-size:.82rem;color:var(--muted)">ATS Match</span>
            <span id="resume-coverage-pct" style="font-weight:700;font-size:.9rem">0%</span>
          </div>
          <div style="background:var(--border);border-radius:4px;height:8px">
            <div id="resume-coverage-fill" style="height:100%;border-radius:4px;width:0%;transition:width .5s"></div>
          </div>
        </div>

        <div style="margin-bottom:12px">
          <div style="font-size:.78rem;color:var(--muted);margin-bottom:6px">✅ Matched</div>
          <div id="resume-matched" style="display:flex;flex-wrap:wrap;gap:4px"></div>
        </div>

        <div style="margin-bottom:18px">
          <div style="font-size:.78rem;color:var(--muted);margin-bottom:6px">❌ Missing</div>
          <div id="resume-missing" style="display:flex;flex-wrap:wrap;gap:4px;margin-bottom:6px"></div>
          <div style="font-size:.75rem;color:var(--muted)">→ Add these to your cv.md to improve your score</div>
        </div>

        <div style="display:flex;gap:10px">
          <a id="resume-download" class="btn btn-primary" download style="display:none;text-decoration:none">
            ⬇ Download DOCX
          </a>
          <button class="btn" onclick="buildResume()" style="color:var(--muted)">🔄 Regenerate</button>
        </div>
      </div>
    </div>"""

# ── Tab: Tracker ──────────────────────────────────────────────────────────────

@app.route("/tab/tracker")
def tab_tracker():
    if g := gate(): return g
    rows = parse_tracker()

    status_options = '<option value="">All Statuses</option>'
    for s in ["Evaluated", "Applied", "Interview", "Offer", "Rejected", "SKIP", "Discarded"]:
        status_options += f'<option value="{s}">{s}</option>'

    trs = ""
    for r in rows:
        sc_val = 0.0
        m = re.search(r"(\d+\.?\d*)/5", r["score"])
        if m:
            sc_val = float(m.group(1))
        sc_cls = "score-high" if sc_val >= 4.0 else "score-mid" if sc_val >= 3.0 else "score-low"
        st = r["status"]
        pill_cls = {
            "Evaluated": "pill-eval", "Applied": "pill-applied",
            "Interview": "pill-interview", "Offer": "pill-offer",
            "Rejected": "pill-rejected", "SKIP": "pill-skip",
        }.get(st, "pill-default")
        rpt = r["report"]
        rpt_match = re.search(r'\(([^)]+\.md)\)', rpt)
        rpt_link = ""
        if rpt_match:
            rpt_file = rpt_match.group(1)
            # strip leading reports/ if present
            rpt_name = Path(rpt_file).name
            rpt_link = (
                f'<button class="btn btn-sm btn-ghost" '
                f'onclick="showTab(\'reports\');setTimeout(()=>loadReport(\'{rpt_name}\'),400)">'
                f'View</button>'
            )
        trs += f"""<tr>
          <td style="color:var(--muted);font-size:.78rem">{r['num']}</td>
          <td style="font-size:.78rem;color:var(--muted)">{r['date']}</td>
          <td style="font-weight:500">{r['company']}</td>
          <td style="color:var(--muted);font-size:.8rem">{r['role'][:42]}</td>
          <td><span class="pill {pill_cls} tracker-status">{st}</span></td>
          <td class="{sc_cls}">{r['score']}</td>
          <td>{rpt_link}</td>
        </tr>"""

    empty = '<tr><td colspan="7" style="color:var(--muted);text-align:center;padding:48px">No applications yet</td></tr>'
    return f"""
    <div class="filter-bar">
      <input type="text" id="tr-search" placeholder="Search company or role…" oninput="filterTracker()">
      <select id="tr-status" onchange="filterTracker()">{status_options}</select>
    </div>
    <div class="tbl-wrap"><table>
      <thead><tr><th>#</th><th>Date</th><th>Company</th><th>Role</th><th>Status</th><th>Score</th><th></th></tr></thead>
      <tbody id="tracker-tbody">{trs if trs else empty}</tbody>
    </table></div>"""

# ── Tab: Reports ──────────────────────────────────────────────────────────────

@app.route("/tab/cvmd")
def tab_cvmd():
    if g := gate(): return g
    content = read_file("cv.md")
    char_count = len(content)
    return f"""
    <div style="display:flex;align-items:center;justify-content:space-between;margin-bottom:14px;flex-wrap:wrap;gap:10px">
      <div>
        <h3 style="margin:0 0 4px">My CV <span style="font-size:.75rem;color:var(--muted);font-weight:400">— source of truth for all resume generation</span></h3>
        <p style="font-size:.78rem;color:var(--muted);margin:0">{char_count:,} characters · Edit here to update what gets tailored into every resume</p>
      </div>
      <div style="display:flex;gap:8px">
        <button class="btn btn-primary" onclick="saveCvMd()">💾 Save</button>
        <span id="cv-save-msg" style="font-size:.8rem;color:var(--green);display:none;align-self:center">✅ Saved</span>
      </div>
    </div>
    <textarea id="cvmd-editor" spellcheck="false"
      style="width:100%;height:calc(100vh - 220px);background:var(--surface);border:1px solid var(--border);
             border-radius:8px;color:var(--text);font-family:monospace;font-size:.82rem;padding:14px;
             resize:vertical;line-height:1.6;tab-size:2"
    >{content}</textarea>
    <script>
    async function saveCvMd() {{
      const text = document.getElementById('cvmd-editor').value;
      const r = await fetch('/api/cvmd', {{
        method: 'POST',
        headers: {{'Content-Type': 'application/json'}},
        body: JSON.stringify({{content: text}})
      }});
      const d = await r.json();
      const msg = document.getElementById('cv-save-msg');
      if (d.ok) {{
        msg.style.display = 'inline';
        setTimeout(() => msg.style.display = 'none', 2500);
      }}
    }}
    document.getElementById('cvmd-editor').addEventListener('keydown', e => {{
      if ((e.ctrlKey || e.metaKey) && e.key === 's') {{ e.preventDefault(); saveCvMd(); }}
    }});
    </script>"""

@app.route("/api/cvmd", methods=["POST"])
def api_cvmd():
    if pin_required():
        return jsonify(error="Not authorised"), 403
    content = request.get_json(force=True).get("content", "")
    p = BASE / "cv.md"
    p.write_text(content, encoding="utf-8")
    return jsonify(ok=True)

@app.route("/tab/reports")
def tab_reports():
    if g := gate(): return g
    reports = list_reports()
    btns = ""
    for rep in reports:
        date_display = f'<span style="color:var(--muted);font-size:.72rem;display:block">{rep["date"]}</span>' if rep["date"] else ""
        btns += (
            f'<button class="report-list-btn" data-file="{rep["file"]}" onclick="loadReport(\'{rep["file"]}\')" '
            f'style="display:block;width:100%;text-align:left;padding:10px 14px;background:none;'
            f'border:none;border-bottom:1px solid var(--border);color:var(--muted);cursor:pointer;'
            f'font-size:.79rem;font-family:inherit;transition:background .15s;line-height:1.5" '
            f'onmouseover="this.style.background=\'#ffffff08\'" onmouseout="this.style.background=\'none\'">'
            f'{rep["name"]}{date_display}</button>'
        )

    return f"""
    <div style="display:grid;grid-template-columns:270px 1fr;gap:16px;height:calc(100vh - 130px)">
      <div style="background:var(--surface);border:1px solid var(--border);border-radius:12px;overflow-y:auto;display:flex;flex-direction:column">
        <div style="padding:10px 14px;font-size:.78rem;color:var(--muted);border-bottom:1px solid var(--border);flex-shrink:0">
          {len(reports)} report{"s" if len(reports) != 1 else ""}
        </div>
        <div style="flex:1;overflow-y:auto">
          {btns if btns else '<p style="padding:20px;color:var(--muted);font-size:.85rem">No reports yet</p>'}
        </div>
      </div>
      <div class="report-body" id="report-view" style="height:100%">
        <p style="color:var(--muted)">← Select a report to read</p>
      </div>
    </div>
    <style>
    .report-list-btn.active {{ background: #eff6ff !important; color: #1d4ed8 !important; }}
    </style>"""

# ── Tab: Pipeline ─────────────────────────────────────────────────────────────

@app.route("/tab/pipeline")
def tab_pipeline():
    if g := gate(): return g
    urls = parse_pipeline()

    rows = ""
    unscored_count = sum(1 for u in urls if not u["score"])
    for u in urls:
        safe_url    = u["url"].replace("'", "\\'").replace('"', '&quot;')
        safe_title  = (u["title"] or "").replace("'", "\\'").replace('"', '')[:60]
        safe_co     = (u["company"] or "").replace("'", "\\'").replace('"', '')[:40]
        display_url = u["url"][:50] + ("…" if len(u["url"]) > 50 else "")
        company     = u["company"]  or "—"
        title       = u["title"]    or "<em style='color:var(--muted)'>Unknown</em>"
        dept        = u["department"] or ""
        apply_by    = u["apply_by"]
        posted      = u["posted"]
        score_val   = u["score"]
        reason      = u["reason"]

        # Score badge
        if score_val:
            try:
                s = int(score_val)
                sc = "#16a34a" if s >= 70 else "#d97706" if s >= 50 else "#dc2626"
                score_badge = (f'<span title="{reason}" style="display:inline-block;min-width:44px;text-align:center;'
                               f'background:{sc}22;color:{sc};border:1px solid {sc}55;'
                               f'border-radius:6px;padding:2px 8px;font-size:.82rem;font-weight:700;cursor:help">'
                               f'{s}/100</span>')
            except Exception:
                score_badge = f'<span style="color:var(--muted);font-size:.78rem">{score_val}</span>'
        else:
            score_badge = (f'<button class="btn btn-sm btn-ghost" style="font-size:.72rem;padding:2px 8px;white-space:nowrap" '
                           f'onclick="scoreOne(\'{safe_url}\',\'{safe_title}\',\'{safe_co}\')">⚡ Score</button>')

        # Apply-by badge
        if apply_by:
            try:
                from datetime import date as _date
                delta = (datetime.strptime(apply_by, "%Y-%m-%d").date() - _date.today()).days
                ab_color = "#dc2626" if delta <= 3 else "#d97706" if delta <= 7 else "#16a34a"
                ab_badge = (f'<span style="background:{ab_color}22;color:{ab_color};border-radius:4px;'
                            f'padding:1px 7px;font-size:.72rem;font-weight:600">{apply_by}</span>')
            except Exception:
                ab_badge = f'<span style="font-size:.78rem;color:var(--muted)">{apply_by}</span>'
        else:
            ab_badge = '<span style="color:var(--muted);font-size:.75rem">—</span>'

        posted_badge = (f'<span style="background:#eff6ff;color:#1d4ed8;border-radius:4px;'
                        f'padding:1px 6px;font-size:.72rem">{posted}</span>') if posted else ""

        row_id = abs(hash(u['url'])) % 10**9
        rows += f"""<tr id="pl-row-{row_id}">
          <td style="min-width:160px">
            <div style="font-weight:600;font-size:.85rem;margin-bottom:2px">{title}</div>
            <div style="font-size:.76rem;color:var(--muted)">{company}{(' · ' + dept) if dept else ''}</div>
            <div style="margin-top:3px;display:flex;gap:5px;flex-wrap:wrap">{posted_badge}</div>
          </td>
          <td style="text-align:center;white-space:nowrap" id="score-cell-{row_id}">{score_badge}</td>
          <td style="text-align:center;white-space:nowrap">{ab_badge}</td>
          <td>
            <a href="{u['url']}" target="_blank"
               style="font-size:.72rem;color:#1d4ed8;word-break:break-all">{display_url}</a>
          </td>
          <td style="white-space:nowrap;text-align:right">
            <button class="btn btn-sm btn-primary" onclick="tailorResume('{safe_url}','{safe_title}','{safe_co}')" style="margin-right:4px">📄 Resume</button>
            <button class="btn btn-sm" onclick="markApplied('{safe_url}','{safe_co}','{safe_title}')" style="background:#16a34a;color:#ffffff;border:none;margin-right:4px">✓ Applied</button>
            <button class="btn btn-sm btn-red" onclick="removePipeline('{safe_url}')">✕</button>
          </td>
        </tr>
        <tr id="score-detail-{row_id}" style="border:none"><td colspan="5" style="padding:0"></td></tr>"""

    empty = (
        '<tr><td colspan="5" style="color:var(--muted);text-align:center;padding:48px;line-height:1.8">'
        'Pipeline is empty.<br><span style="font-size:.82rem">Scan for jobs and click '
        '<strong>+ Pipeline</strong> to add them here.</span></td></tr>'
    )

    score_all_btn = ""
    if unscored_count > 0:
        score_all_btn = (f'<button class="btn btn-primary btn-sm" id="score-all-btn" '
                         f'onclick="scoreAll()" style="white-space:nowrap">'
                         f'⚡ Score all ({unscored_count})</button>')

    return f"""
    <div class="input-card" style="margin-bottom:16px">
      <div style="display:flex;align-items:flex-end;gap:8px;flex-wrap:wrap">
        <div style="flex:1;min-width:200px">
          <label style="font-size:.78rem;color:var(--muted);display:block;margin-bottom:4px">Job URL</label>
          <input type="url" id="pl-url" placeholder="https://careers.company.com/jobs/…"
            onkeydown="if(event.key==='Enter')addPipeline()">
        </div>
        <div style="min-width:130px">
          <label style="font-size:.78rem;color:var(--muted);display:block;margin-bottom:4px">Company</label>
          <input type="text" id="pl-company" placeholder="Company name">
        </div>
        <div style="min-width:150px">
          <label style="font-size:.78rem;color:var(--muted);display:block;margin-bottom:4px">Job Title</label>
          <input type="text" id="pl-title" placeholder="Job title">
        </div>
        <div style="min-width:120px">
          <label style="font-size:.78rem;color:var(--muted);display:block;margin-bottom:4px">Department</label>
          <input type="text" id="pl-dept" placeholder="e.g. Operations">
        </div>
        <div style="min-width:120px">
          <label style="font-size:.78rem;color:var(--muted);display:block;margin-bottom:4px">Apply By</label>
          <input type="date" id="pl-applyby">
        </div>
        <button class="btn btn-primary" onclick="addPipeline()" style="white-space:nowrap;align-self:flex-end">+ Add</button>
      </div>
    </div>

    <div style="display:flex;align-items:center;justify-content:space-between;margin-bottom:10px;flex-wrap:wrap;gap:8px">
      <span style="font-size:.82rem;color:var(--muted)">{len(urls)} job{"s" if len(urls)!=1 else ""} in pipeline
        · Score = AI match vs your resume (0-100)</span>
      <div style="display:flex;gap:8px">{score_all_btn}</div>
    </div>
    <div id="score-status" style="font-size:.78rem;color:var(--muted);min-height:16px;margin-bottom:6px"></div>

    <div class="tbl-wrap"><table>
      <thead><tr>
        <th>Job</th>
        <th style="text-align:center">Score</th>
        <th style="text-align:center">Apply By</th>
        <th>URL</th>
        <th></th>
      </tr></thead>
      <tbody>{rows if rows else empty}</tbody>
    </table></div>

    <script>
    async function scoreOne(url, title, company) {{
      const rowId  = Math.abs(hashCode(url)) % 1000000000;
      const cell   = document.getElementById('score-cell-' + rowId);
      const detailId = 'score-detail-' + rowId;
      if (cell) cell.innerHTML = '<span style="color:var(--muted);font-size:.75rem;animation:pulse 1s infinite">⏳ Scoring…</span>';
      document.getElementById('score-status').textContent = 'Scoring: ' + (title||url) + '…';
      try {{
        const r = await fetch('/pipeline/score', {{
          method: 'POST',
          headers: {{'Content-Type':'application/json'}},
          body: JSON.stringify({{url, title, company}})
        }});
        const d = await r.json();
        if (d.score !== undefined) {{
          const s   = d.score;
          const c   = s >= 70 ? '#16a34a' : s >= 50 ? '#d97706' : '#dc2626';
          const src = d.jd_source === 'full-jd' ? '📄' : '⚠️';
          const srcTip = d.jd_source === 'full-jd' ? 'Scored from full job description' : 'Title-only — JD page could not be fetched';
          const tooltip = (d.reason||'') + ' | ' + srcTip;

          // Score badge
          if (cell) cell.innerHTML =
            `<div style="display:flex;flex-direction:column;align-items:center;gap:3px">
              <span title="${{tooltip}}" style="display:inline-block;min-width:52px;text-align:center;
                background:${{c}}22;color:${{c}};border:1px solid ${{c}}55;border-radius:6px;
                padding:3px 8px;font-size:.88rem;font-weight:700;cursor:help">${{s}}/100</span>
              <span style="font-size:.65rem;color:var(--muted)">${{src}} ${{d.jd_source==='full-jd'?'full JD':'title only'}}</span>
            </div>`;

          // Keyword breakdown below the row
          let detail = document.getElementById(detailId);
          if (detail) {{
            const matched = (d.matched||[]).map(k=>`<span style="background:#dcfce7;color:#ffffff;border-radius:3px;padding:1px 6px;font-size:.7rem">${{k}}</span>`).join(' ');
            const missing = (d.missing||[]).map(k=>`<span style="background:#fee2e2;color:#b91c1c;border-radius:3px;padding:1px 6px;font-size:.7rem">${{k}}</span>`).join(' ');
            const level   = d.level_fit ? `<span style="font-size:.7rem;color:var(--muted);margin-left:8px">Level: ${{d.level_fit}}</span>` : '';
            detail.innerHTML = matched || missing
              ? `<td colspan="5" style="padding:4px 8px 10px 8px;font-size:.75rem">
                  ${{matched ? '<span style="color:var(--muted);margin-right:4px">✅</span>' + matched : ''}}
                  ${{missing ? '<span style="color:var(--muted);margin-left:8px;margin-right:4px">❌ Missing:</span>' + missing : ''}}
                  ${{level}}
                </td>`
              : '';
          }}

          document.getElementById('score-status').textContent =
            (title||'Job') + ': ' + s + '/100' +
            (d.missing?.length ? ' · Missing: ' + d.missing.join(', ') : '');
        }} else {{
          if (cell) cell.innerHTML = '<span style="color:#dc2626;font-size:.75rem">⚠️ Error</span>';
          document.getElementById('score-status').textContent = 'Error: ' + (d.error||'unknown');
        }}
      }} catch(e) {{
        if (cell) cell.innerHTML = '<span style="color:#dc2626;font-size:.75rem">⚠️ Error</span>';
        document.getElementById('score-status').textContent = 'Error: ' + e;
      }}
    }}

    async function scoreAll() {{
      const btn = document.getElementById('score-all-btn');
      if (btn) btn.disabled = true;
      const scoreBtns = Array.from(document.querySelectorAll('[onclick^="scoreOne"]'));
      document.getElementById('score-status').textContent = 'Scoring ' + scoreBtns.length + ' jobs in parallel…';
      const tasks = scoreBtns.map(b => {{
        const m = b.getAttribute('onclick').match(/scoreOne\('([^']+)','([^']*)','([^']*)'\)/);
        return m ? scoreOne(m[1], m[2], m[3]) : Promise.resolve();
      }});
      await Promise.all(tasks);
      document.getElementById('score-status').textContent = 'All ' + scoreBtns.length + ' jobs scored.';
      if (btn) btn.disabled = false;
    }}

    function hashCode(str) {{
      let h = 0;
      for (let i = 0; i < str.length; i++) {{
        h = Math.imul(31, h) + str.charCodeAt(i) | 0;
      }}
      return Math.abs(h);
    }}

    async function tailorResume(url, title, company) {{
      showTab('resume');
      await new Promise(r => setTimeout(r, 400));
      const urlEl = document.getElementById('resume-url');
      if (urlEl) {{ urlEl.value = url; }}
      const urlTabBtn = document.querySelector('#rb-tabs button[data-tab="url"]');
      if (urlTabBtn) urlTabBtn.click();
      const buildBtn = document.getElementById('resume-build-btn');
      if (buildBtn) buildBtn.click();
    }}

    async function markApplied(url, company, title) {{
      const r = await fetch('/pipeline/mark-applied', {{
        method: 'POST',
        headers: {{'Content-Type': 'application/json'}},
        body: JSON.stringify({{url, company, title}})
      }});
      const d = await r.json();
      if (d.ok) {{
        const rowId = Math.abs(hashCode(url)) % 1000000000;
        const row = document.getElementById('pl-row-' + rowId);
        if (row) row.style.opacity = '0.4';
        document.getElementById('score-status').textContent = '✓ Marked as Applied: ' + (title || company);
      }}
    }}
    </script>"""

# ── Tab: Scanner ──────────────────────────────────────────────────────────────

@app.route("/tab/scanner")
def tab_scanner():
    if g := gate(): return g
    count = portal_count()
    return f"""
    <div class="input-card" style="margin-bottom:16px">
      <div style="display:flex;align-items:center;justify-content:space-between;flex-wrap:wrap;gap:12px;margin-bottom:14px">
        <div>
          <h3 style="margin:0 0 4px">Job Scanner</h3>
          <p style="font-size:.82rem;color:var(--muted);margin:0">
            Scans <strong>{count} companies</strong> across the US and Canada: Workday, Oracle, iCIMS, SuccessFactors, UKG, Greenhouse, Lever, Ashby and more · one row per job
          </p>
        </div>
        <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap">
          <label style="font-size:.82rem;color:var(--muted)">Posted within:</label>
          <select id="scan-hours" style="width:auto;padding:6px 10px;background:var(--surface);border:1px solid var(--border);
            border-radius:6px;color:var(--text);font-size:.85rem">
            <option value="24">Today (24h)</option>
            <option value="48">Last 48h</option>
            <option value="72" selected>Last 3 days</option>
            <option value="168">Last week</option>
            <option value="0">All open jobs</option>
          </select>
          <button class="btn btn-primary" id="scan-btn" onclick="startScan()">🔍 Scan Now</button>
        </div>
      </div>
      <div id="scan-progress-bar" style="display:none;height:3px;background:var(--border);border-radius:2px;overflow:hidden;margin-bottom:8px">
        <div id="scan-progress-fill" style="height:100%;background:var(--accent);width:0%;transition:width .3s"></div>
      </div>
      <div id="scan-status-line" style="font-size:.8rem;color:var(--muted);min-height:18px"></div>
    </div>

    <div id="scan-results-card" style="display:none">
      <div style="display:flex;align-items:center;justify-content:space-between;margin-bottom:10px;flex-wrap:wrap;gap:8px">
        <h3 style="margin:0;font-size:.95rem">
          Results <span id="scan-found-count" style="color:var(--accent);font-weight:700"></span>
        </h3>
        <div style="display:flex;gap:8px">
          <button class="btn btn-ghost btn-sm" onclick="evaluateAllJobs()" id="eval-all-btn" style="display:none">
            ⚡ Evaluate all
          </button>
          <button class="btn btn-sm" style="background:#16a34a;color:#ffffff;border:none"
            onclick="addAllToShortlist()" id="scan-add-all" style="display:none">
            + Add all to Shortlist
          </button>
        </div>
      </div>
      <div id="scan-results-list"></div>
    </div>

    <div id="scan-errors-card" style="display:none;margin-top:12px">
      <details>
        <summary style="font-size:.78rem;color:var(--muted);cursor:pointer">
          Show errors / companies that failed (<span id="err-count">0</span>)
        </summary>
        <div id="scan-errors-list" style="margin-top:8px;font-size:.77rem;color:var(--muted);
          font-family:monospace;white-space:pre-wrap;max-height:200px;overflow-y:auto"></div>
      </details>
    </div>

    <script>
    let _scanJobs = [];
    let _scanErrors = [];
    let _scanTotal = 0;
    let _scanDone = 0;

    function startScan() {{
      const btn = document.getElementById('scan-btn');
      const hours = document.getElementById('scan-hours').value;
      btn.disabled = true;
      _scanJobs = []; _scanErrors = []; _scanTotal = 0; _scanDone = 0;

      document.getElementById('scan-results-card').style.display = 'none';
      document.getElementById('scan-errors-card').style.display = 'none';
      document.getElementById('scan-results-list').innerHTML = '';
      document.getElementById('scan-errors-list').textContent = '';
      document.getElementById('scan-found-count').textContent = '';
      document.getElementById('scan-add-all').style.display = 'none';
      document.getElementById('eval-all-btn').style.display = 'none';
      document.getElementById('scan-progress-bar').style.display = 'block';
      document.getElementById('scan-progress-fill').style.width = '0%';
      document.getElementById('scan-status-line').textContent = 'Starting…';

      const es = new EventSource('/stream/scan?hours=' + hours);
      es.onmessage = e => {{
        const d = JSON.parse(e.data);

        if (d.type === 'start') {{
          _scanTotal = d.total;
          document.getElementById('scan-status-line').textContent =
            'Scanning ' + d.total + ' companies · filter: ' + d.hours_filter;

        }} else if (d.type === 'progress') {{
          _scanDone++;
          const pct = _scanTotal ? Math.round((_scanDone / _scanTotal) * 100) : 0;
          document.getElementById('scan-progress-fill').style.width = pct + '%';
          document.getElementById('scan-status-line').textContent =
            '[' + _scanDone + '/' + _scanTotal + '] ' + d.company + '…';

        }} else if (d.type === 'found') {{
          _scanJobs.push(d);
          _renderJob(d);
          _saveScan();
          document.getElementById('scan-results-card').style.display = 'block';
          document.getElementById('scan-found-count').textContent = _scanJobs.length + ' found';
          if (_scanJobs.length > 1) {{
            document.getElementById('scan-add-all').style.display = 'inline-block';
            document.getElementById('eval-all-btn').style.display = 'inline-block';
          }}

        }} else if (d.type === 'error') {{
          _scanErrors.push(d);
          document.getElementById('err-count').textContent = _scanErrors.length;
          document.getElementById('scan-errors-list').textContent += '✗ ' + d.company + ': ' + d.msg + '\\n';
          document.getElementById('scan-errors-card').style.display = 'block';

        }} else if (d.type === 'summary') {{
          document.getElementById('scan-progress-fill').style.width = '100%';
          const label = d.total_found === 0
            ? 'No matching jobs found in this time window — try "Last 48h" or "All open jobs"'
            : d.total_found + ' job' + (d.total_found===1?'':'s') + ' found across ' + d.companies_scanned + ' companies';
          document.getElementById('scan-status-line').textContent = label;
          btn.disabled = false;
          es.close();
        }}
      }};
      es.onerror = () => {{
        document.getElementById('scan-status-line').textContent = 'Connection closed.';
        btn.disabled = false;
        es.close();
      }};
    }}

    function _renderJob(d) {{
      const list = document.getElementById('scan-results-list');
      const safeUrl = encodeURIComponent(d.url);
      const postedBadge = d.posted
        ? '<span style="background:#eff6ff;color:#1d4ed8;border-radius:4px;padding:1px 6px;font-size:.72rem">' + d.posted + '</span>'
        : '';
      const sourceBadge = '<span style="background:#f3e8ff;color:#6d28d9;border-radius:4px;padding:1px 6px;font-size:.72rem">' + d.source + '</span>';
      list.insertAdjacentHTML('beforeend',
        '<div style="padding:12px 0;border-bottom:1px solid var(--border);display:flex;align-items:flex-start;justify-content:space-between;gap:12px">'
        + '<div style="flex:1;min-width:0">'
        + '<div style="font-weight:600;font-size:.88rem;margin-bottom:4px">' + d.title + '</div>'
        + '<div style="font-size:.78rem;color:var(--muted);display:flex;align-items:center;gap:6px;flex-wrap:wrap">'
        + '<span>' + d.company + '</span>'
        + '<span>·</span><span>' + (d.location || 'Location TBD') + '</span>'
        + '<span>·</span>' + postedBadge + sourceBadge
        + '</div></div>'
        + '<div style="display:flex;gap:6px;flex-shrink:0;align-items:center">'
        + '<a href="' + d.url + '" target="_blank" class="btn btn-sm btn-ghost" style="text-decoration:none">View</a>'
        + '<button class="btn btn-sm" style="background:#16a34a;color:#ffffff;border:none" '
        + 'onclick="addToShortlist(decodeURIComponent(\\'' + safeUrl + '\\'), this)">+ Shortlist</button>'
        + '</div></div>'
      );
    }}

    function evaluateJob(url) {{
      document.getElementById('ev-url').value = url;
      document.getElementById('ev-mode').value = 'evaluate_only';
      showTab('evaluate');
      setTimeout(startEval, 300);
    }}

    function evaluateAllJobs() {{
      if (!_scanJobs.length) return;
      // Navigate to evaluate tab with first job; user can queue the rest
      evaluateJob(_scanJobs[0].url);
    }}

    function _saveScan() {{
      try {{ localStorage.setItem('pc_scan', JSON.stringify({{at: new Date().toLocaleString(), jobs: _scanJobs}})); }} catch (e) {{}}
    }}
    (function restoreScan() {{                       // results stay when you come back to this tab
      try {{
        const saved = JSON.parse(localStorage.getItem('pc_scan') || 'null');
        if (!saved || !saved.jobs.length) return;
        _scanJobs = saved.jobs; _scanJobs.forEach(_renderJob);
        document.getElementById('scan-results-card').style.display = 'block';
        document.getElementById('scan-found-count').textContent = _scanJobs.length + ' found';
        document.getElementById('scan-add-all').style.display = 'inline-block';
        document.getElementById('scan-status-line').textContent = 'Last scan: ' + saved.at + ' (kept until you scan again)';
      }} catch (e) {{}}
    }})();
    async function _shortlist(jobs) {{
      const r = await fetch('/api/shortlist/add', {{method:'POST', headers:{{'Content-Type':'application/json'}},
        body: JSON.stringify({{jobs: jobs.map(j => ({{url:j.url, company:j.company||'', title:j.title||'', location:j.location||'', posted:j.posted||''}}))}})}});
      return r.json();
    }}
    async function addToShortlist(url, btn) {{
      btn.disabled = true; btn.textContent = '…';
      const d = await _shortlist(_scanJobs.filter(j => j.url === url));
      btn.textContent = d.ok ? (d.added ? '✓ Shortlisted' : '✓ Already there') : '✗ ' + (d.error || 'failed');
    }}
    async function addAllToShortlist() {{
      const d = await _shortlist(_scanJobs);
      document.getElementById('scan-status-line').textContent = d.ok ? d.added + ' new roles added to Shortlist (Claude applies from there).' : 'Failed: ' + d.error;
    }}

    async function addJobToPipeline(url) {{
      const job = _scanJobs.find(j => j.url === url) || {{}};
      await fetch('/pipeline/add', {{method:'POST',headers:{{'Content-Type':'application/json'}},
        body:JSON.stringify({{url, company:job.company||'', title:job.title||'',
          department:job.location||'', posted:job.posted||''}})}});
    }}

    async function addAllToPipeline() {{
      for (const job of _scanJobs) {{
        await fetch('/pipeline/add', {{method:'POST',headers:{{'Content-Type':'application/json'}},
          body:JSON.stringify({{url:job.url, company:job.company||'', title:job.title||'',
            department:job.location||'', posted:job.posted||''}})}});
      }}
      document.getElementById('scan-status-line').textContent = _scanJobs.length + ' jobs added to Pipeline.';
      setTimeout(() => showTab('pipeline'), 800);
    }}

    async function runScanDebug() {{
      document.getElementById('scan-status-line').textContent = 'Running API connectivity test…';
      try {{
        const r = await fetch('/api/scan-test');
        const d = await r.json();
        let msg = 'portals.yml exists: ' + d.portals_exists + ' | ';
        for (const [name, info] of Object.entries(d.greenhouse_test)) {{
          if (info.error) msg += name + ': ERROR(' + info.error + ') ';
          else msg += name + ': HTTP ' + info.status + ', ' + info.total_jobs + ' total jobs ';
        }}
        document.getElementById('scan-status-line').textContent = msg;
        console.log('Scan debug:', d);
        alert('Debug result (also in console):\\n\\n' + msg + '\\n\\nSample DoorDash titles: ' + JSON.stringify((d.greenhouse_test.DoorDash||{{}}).sample));
      }} catch(e) {{
        document.getElementById('scan-status-line').textContent = 'Debug failed: ' + e;
      }}
    }}
    </script>"""

# ── SSE: Evaluate ─────────────────────────────────────────────────────────────

@app.route("/stream/evaluate")
def stream_evaluate():
    if pin_required():
        return Response(
            'data: {"type":"error","msg":"Not authorised"}\n\n',
            mimetype="text/event-stream"
        )

    url     = request.args.get("url", "").strip()
    text    = request.args.get("text", "").strip()
    mode    = request.args.get("mode", "pipeline")
    from ai_client import load_settings, has_valid_config
    _ai_settings = load_settings()
    _ai_ready    = has_valid_config(_ai_settings)

    def _sse(payload):
        return "data: " + json.dumps(payload) + "\n\n"

    def generate():
        try:
            jd = text

            # Step 1: Fetch JD
            yield _sse({"type": "step", "step": "fetch", "done": False})
            if url and not jd:
                yield _sse({"type": "chunk", "text": "Fetching job description…\n"})
                # Lazy import
                from tailor import scrape_jd
                jd = scrape_jd(url)
                if not jd:
                    yield _sse({"type": "error", "msg": "Could not scrape URL — try pasting the text instead"})
                    return
                yield _sse({"type": "chunk", "text": f"Fetched {len(jd)} characters.\n\n"})
            yield _sse({"type": "step", "step": "fetch", "done": True})

            # Step 2: Evaluate
            if mode != "resume_only":
                yield _sse({"type": "step", "step": "eval", "done": False})
                if _ai_ready:
                    from ai_client import stream_chat
                    cv      = read_file("cv.md")
                    profile = read_file("modes/_profile.md")

                    # Build a lean, focused system prompt that works even if
                    # optional mode files are missing
                    system_prompt = (
                        "You are a career advisor evaluating job fit.\n\n"
                        "## Candidate Profile\n" + (profile or "See CV below.") + "\n\n"
                        "## Candidate CV\n" + (cv or "(CV not loaded — evaluate based on job posting only)") + "\n\n"
                        "## Evaluation Instructions\n"
                        "Score this job posting on a scale of 1.0–5.0 and produce a structured report with these sections:\n\n"
                        "**A. Role Fit** — Does the role match the candidate's background and target archetypes?\n"
                        "**B. Compensation** — Is the comp competitive? Flag if missing or below target.\n"
                        "**C. Sponsorship** — Does this company sponsor STEM OPT / H-1B? Flag if unclear or denied.\n"
                        "**D. Company Quality** — Stage, growth, stability, brand. Is it a good career move?\n"
                        "**E. Location** — Is it USA-based? Remote, hybrid, or on-site? Relocation required?\n"
                        "**F. Growth Path** — Is there a clear path from this role in 2–3 years?\n"
                        "**G. Legitimacy** — Is this a real posting from a real company? Any red flags?\n\n"
                        "**Overall Score: X.X/5** — Apply / Skip / Strong Yes\n\n"
                        "End with 3 bullet points: top strengths of fit, top gaps, recommended next step."
                    )
                    user_msg = (
                        "Evaluate this job posting:\n\n" + (jd or "(no JD provided)")
                    )

                    for chunk in stream_chat(system_prompt, user_msg, _ai_settings):
                        yield _sse({"type": "chunk", "text": chunk})
                else:
                    yield _sse({"type": "chunk", "text": "No AI provider configured — go to AI Settings to set one up.\n"})
                yield _sse({"type": "step", "step": "eval", "done": True})

            # Step 3: Generate resume
            if mode not in ("evaluate_only",):
                yield _sse({"type": "step", "step": "resume", "done": False})
                yield _sse({"type": "chunk", "text": "\n\n---\nGenerating tailored resume…\n"})
                # Lazy imports
                from tailor import tailor_for_jd
                from resume_builder import build_resume

                content  = tailor_for_jd(url=url, jd_text=jd)
                slug     = re.sub(r"[^a-z0-9]+", "-",
                                  (url.rstrip("/").split("/")[-1] or "resume").lower())[:30]
                date_str = datetime.now().strftime("%Y-%m-%d")
                docx_path = str(OUTPUT_DIR / f"resume-{slug}-{date_str}.docx")
                build_resume(content, docx_path=docx_path, pdf=not HOSTED)
                pdf_name  = Path(docx_path.replace(".docx", ".pdf")).name if not HOSTED else None
                docx_name = Path(docx_path).name
                yield _sse({"type": "chunk", "text": f"Resume saved: {docx_name}\n"})
                yield _sse({"type": "resume", "docx": docx_name, "pdf": pdf_name})
                yield _sse({"type": "step", "step": "resume", "done": True})

            yield _sse({"type": "step", "step": "done", "done": True})
            yield _sse({"type": "done"})

        except Exception as exc:
            import traceback
            traceback.print_exc()
            yield _sse({"type": "error", "msg": str(exc)})

    return Response(
        stream_with_context(generate()),
        mimetype="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
            "Connection": "keep-alive",
        },
    )

# ── POST: generate resume (resume-builder tab) ────────────────────────────────

@app.route("/generate", methods=["POST"])
def generate_resume():
    if pin_required():
        return jsonify(error="Not authorised"), 403

    data    = request.get_json(force=True)
    url     = data.get("url", "").strip()
    jd_text = data.get("jd_text", "").strip()

    try:
        # Lazy imports
        from tailor import scrape_jd, tailor_for_jd
        from resume_builder import build_resume

        if url and not jd_text:
            jd_text = scrape_jd(url)
            if not jd_text:
                return jsonify(error="Could not read the job posting. Try pasting the text instead."), 400
        if not jd_text:
            return jsonify(error="No job description provided."), 400

        content   = tailor_for_jd(url=url, jd_text=jd_text)
        slug      = re.sub(r"[^a-z0-9]+", "-",
                           (url.rstrip("/").split("/")[-1] or "resume").lower())[:30]
        date_str  = datetime.now().strftime("%Y-%m-%d")
        docx_path = str(OUTPUT_DIR / f"resume-{slug}-{date_str}.docx")
        build_resume(content, docx_path=docx_path, pdf=not HOSTED)
        pdf_name  = Path(docx_path.replace(".docx", ".pdf")).name if not HOSTED else None

        # Best-effort company name from JD
        company = "the company"
        m = re.search(r"(?:at|join)\s+([A-Z][A-Za-z &]{2,30}?)[\s,\u2013\-]", jd_text[:600])
        if m:
            company = m.group(1).strip()
        if url:
            slug2 = url.rstrip("/").split("/")[-1].replace("-", " ").title()
            if slug2:
                company = slug2[:40]

        docx_name = Path(docx_path).name
        return jsonify(
            pdf_file=pdf_name,
            docx_file=docx_name,
            company=company,
            coverage_pct=content.get("coverage_pct", 0),
            matched=content.get("matched_keywords", []),
            missing=content.get("missing_keywords", []),
            archetype=content.get("archetype", ""),
        )

    except Exception as exc:
        import traceback
        traceback.print_exc()
        return jsonify(error=str(exc)), 500

# ── POST: pipeline add ────────────────────────────────────────────────────────

@app.route("/pipeline/add", methods=["POST"])
def pipeline_add():
    if pin_required():
        return jsonify(error="Not authorised"), 403
    body      = request.get_json(force=True)
    url       = body.get("url", "").strip()
    company   = body.get("company", "").strip().replace("|", "-")
    title     = body.get("title", "").strip().replace("|", "-")
    dept      = body.get("department", "").strip().replace("|", "-")
    apply_by  = body.get("apply_by", "").strip().replace("|", "-")
    posted    = body.get("posted", "").strip().replace("|", "-")
    if not url:
        return jsonify(ok=False, error="No URL")
    p = BASE / "data" / "pipeline.md"
    content = p.read_text(encoding="utf-8") if p.exists() else "# Pipeline — Pending URLs\n\n"
    # Check for duplicate
    if url in content:
        return jsonify(ok=True, duplicate=True)
    entry = f"- [ ] {url} | {company} | {title} | {dept} | {apply_by} | {posted}\n"
    content += entry
    p.write_text(content, encoding="utf-8")
    return jsonify(ok=True)

# ── POST: pipeline score (AI match vs resume) ─────────────────────────────────

@app.route("/pipeline/score", methods=["POST"])
def pipeline_score():
    if pin_required():
        return jsonify(error="Not authorised"), 403
    body    = request.get_json(force=True)
    url     = body.get("url", "").strip()
    title   = body.get("title", "").strip()
    company = body.get("company", "").strip()
    if not url:
        return jsonify(error="No URL"), 400

    # ── Step 1: Fetch JD text ─────────────────────────────────────────────────
    jd_text  = ""
    jd_source = "title-only"
    try:
        import requests as req
        from bs4 import BeautifulSoup
        resp = req.get(url, timeout=10,
                       headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"})
        if resp.status_code == 200:
            soup = BeautifulSoup(resp.text, "html.parser")
            for tag in soup(["script", "style", "nav", "header", "footer", "aside"]):
                tag.decompose()
            raw = soup.get_text(separator=" ", strip=True)
            # Detect JS-rendered empty shells — real JDs have >300 meaningful chars
            if len(raw) > 300:
                jd_text   = raw[:5000]
                jd_source = "full-jd"
    except Exception:
        pass

    # ── Step 2: Read CV fresh from disk ───────────────────────────────────────
    cv_text = read_file("cv.md")[:3500]

    # ── Step 3: Build structured scoring prompt ───────────────────────────────
    if jd_source == "full-jd":
        prompt = f"""You are an ATS resume scorer. Compare this resume to the job description and return ONLY valid JSON.

RESUME:
{cv_text}

JOB: {title} at {company}
JOB DESCRIPTION:
{jd_text}

Return this exact JSON (no markdown, no explanation):
{{"score": <integer 0-100>, "reason": "<one sentence summary>", "matched": ["<keyword1>", "<keyword2>", "<keyword3>"], "missing": ["<keyword1>", "<keyword2>", "<keyword3>"], "level_fit": "<overqualified|good|underqualified>"}}

Scoring guide: 70-100=strong fit, 50-69=partial fit, 0-49=weak fit.
matched = top 3 resume keywords that match JD requirements.
missing = top 3 JD keywords NOT found in resume (most impactful gaps).
level_fit = seniority alignment between resume and role."""
    else:
        prompt = f"""You are an ATS resume scorer. Score this resume against the job title only (no JD available).

RESUME:
{cv_text}

JOB TITLE: {title}
COMPANY: {company}

Return this exact JSON (no markdown, no explanation):
{{"score": <integer 0-100>, "reason": "<one sentence>", "matched": ["<skill1>", "<skill2>", "<skill3>"], "missing": ["<likely_gap1>", "<likely_gap2>", "<likely_gap3>"], "level_fit": "<overqualified|good|underqualified>"}}

Note: scoring on title only — estimate based on role type vs resume background."""

    try:
        from ai_client import load_settings, has_valid_config, stream_chat
        settings = load_settings()
        if not has_valid_config(settings):
            return jsonify(error="No AI configured — go to AI Settings"), 400

        full_response = ""
        for chunk in stream_chat("You are an ATS resume scorer. Reply only with valid JSON, no markdown.", prompt, settings):
            full_response += chunk

        # ── Step 4: Parse structured JSON response ────────────────────────────
        # Strip markdown fences if model wraps in ```json
        clean = re.sub(r"```json|```", "", full_response).strip()
        m = re.search(r'\{.*\}', clean, re.S)
        if not m:
            return jsonify(error="AI did not return valid JSON", raw=full_response[:300]), 500

        data       = json.loads(m.group())
        score      = max(0, min(100, int(data.get("score", 0))))
        reason     = data.get("reason", "")
        matched    = data.get("matched", [])
        missing    = data.get("missing", [])
        level_fit  = data.get("level_fit", "")

        # ── Step 5: Persist score + reason back to pipeline.md ───────────────
        p = BASE / "data" / "pipeline.md"
        if p.exists():
            lines = p.read_text(encoding="utf-8").splitlines(keepends=True)
            new_lines = []
            for line in lines:
                if line.strip().startswith("- [ ]") and url in line:
                    line = line.rstrip()
                    parts = [x.strip() for x in line[5:].strip().split("|")]
                    while len(parts) < 8:
                        parts.append("")
                    parts[6] = str(score)
                    parts[7] = reason.replace("|", "-")
                    line = "- [ ] " + " | ".join(parts) + "\n"
                new_lines.append(line)
            p.write_text("".join(new_lines), encoding="utf-8")

        return jsonify(score=score, reason=reason, matched=matched,
                       missing=missing, level_fit=level_fit, jd_source=jd_source)

    except Exception as exc:
        import traceback
        traceback.print_exc()
        return jsonify(error=str(exc)[:300]), 500

# ── POST: pipeline remove ─────────────────────────────────────────────────────

@app.route("/pipeline/remove", methods=["POST"])
def pipeline_remove():
    if pin_required():
        return jsonify(error="Not authorised"), 403
    url_to_remove = request.get_json(force=True).get("url", "").strip()
    p = BASE / "data" / "pipeline.md"
    if p.exists() and url_to_remove:
        lines = p.read_text(encoding="utf-8").splitlines(keepends=True)
        lines = [ln for ln in lines if url_to_remove not in ln]
        p.write_text("".join(lines), encoding="utf-8")
    return jsonify(ok=True)

@app.route("/pipeline/mark-applied", methods=["POST"])
def pipeline_mark_applied():
    if pin_required():
        return jsonify(error="Not authorised"), 403
    body    = request.get_json(force=True)
    url     = body.get("url", "").strip()
    company = body.get("company", "").strip()
    title   = body.get("title", "").strip()
    if not url:
        return jsonify(ok=False, error="No URL"), 400

    # Write to applications.md tracker
    p = BASE / "data" / "applications.md"
    content = p.read_text(encoding="utf-8") if p.exists() else ""
    # Skip if already exists
    if company and company in content and title and title[:20] in content:
        return jsonify(ok=True, duplicate=True)
    date_str = datetime.now().strftime("%Y-%m-%d")
    # Count existing rows for sequential number
    existing = len([l for l in content.splitlines() if l.startswith("|") and not l.startswith("| #") and not l.startswith("|---")])
    num = existing + 1
    row = f"| {num} | {date_str} | {company[:30]} | {title[:50]} | — | Applied | ❌ | — | From pipeline |\n"
    p.write_text(content + row, encoding="utf-8")
    return jsonify(ok=True)

# ── GET: reports read ─────────────────────────────────────────────────────────

@app.route("/reports/read")
def reports_read():
    if pin_required():
        return jsonify(error="Not authorised"), 403
    file = request.args.get("file", "")
    p = BASE / "reports" / Path(file).name
    if not p.exists():
        return jsonify(html="<p style='color:var(--red)'>Report not found.</p>")
    md   = p.read_text(encoding="utf-8")
    html = render_markdown(md)
    return jsonify(html=html)

# ── GET: Scanner quick-test (one company, raw JSON) ──────────────────────────

@app.route("/api/scan-test")
def scan_test():
    """Hit one Greenhouse endpoint directly and return raw result — for debugging."""
    if g := gate(): return g
    import requests as req
    results = {}
    slugs = [("doordashusa", "DoorDash"), ("instacart", "Instacart"), ("stripe", "Stripe")]
    for slug, name in slugs:
        url = f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs"
        try:
            r = req.get(url, timeout=10, headers={"User-Agent": "punchcareer/1.0"})
            jobs = r.json().get("jobs", []) if r.status_code == 200 else []
            results[name] = {"status": r.status_code, "total_jobs": len(jobs),
                             "sample": [j.get("title") for j in jobs[:5]]}
        except Exception as e:
            results[name] = {"error": str(e)}
    portals_path = str(personal_path("portals.yml"))
    portals_exists = personal_path("portals.yml").exists()
    return jsonify(portals_exists=portals_exists, portals_path=portals_path, greenhouse_test=results)

# ── SSE: Scanner ──────────────────────────────────────────────────────────────

@app.route("/stream/scan")
def stream_scan():
    if pin_required():
        return Response(
            'data: {"type":"error","msg":"Not authorised"}\n\n',
            mimetype="text/event-stream"
        )

    portals_path = str(personal_path("portals.yml"))
    try:
        posted_within_hours = int(request.args.get("hours", 24))
    except ValueError:
        posted_within_hours = 24

    def _sse(payload):
        return "data: " + json.dumps(payload) + "\n\n"

    def generate():
        # Send a keepalive comment immediately so the client knows the connection is live
        yield ": connected\n\n"
        try:
            from job_sources import scan_all
            for event in scan_all(portals_path, posted_within_hours=posted_within_hours):
                yield _sse(event)
        except Exception as exc:
            import traceback
            yield _sse({"type": "error", "company": "scanner", "msg": str(exc) + " | " + traceback.format_exc()[-300:]})
            yield _sse({"type": "summary", "total_found": 0, "companies_scanned": 0})

    return Response(
        stream_with_context(generate()),
        mimetype="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no", "Connection": "keep-alive"},
    )

# ── POST: scanner run (legacy node endpoint, local only) ──────────────────────

@app.route("/scanner/run", methods=["POST"])
def scanner_run():
    if pin_required():
        return jsonify(error="Not authorised"), 403
    try:
        result = subprocess.run(
            ["node", "scan.mjs"],
            cwd=str(BASE),
            capture_output=True, text=True, timeout=120,
        )
        out = (result.stdout or "") + (result.stderr or "")
        return jsonify(output=out.strip() or "Scan complete.")
    except FileNotFoundError:
        return jsonify(output="node not found — use the Python scanner via /stream/scan.")
    except subprocess.TimeoutExpired:
        return jsonify(output="Scan timed out after 2 minutes.")
    except Exception as exc:
        return jsonify(error=str(exc))

# ── GET: download ─────────────────────────────────────────────────────────────

@app.route("/download")
def download():
    if pin_required():
        return redirect("/pin")
    filename = request.args.get("file", "")
    if not filename:
        return "No file specified", 400
    # Security: only allow files inside OUTPUT_DIR, no path traversal
    safe_name = Path(filename).name
    filepath  = OUTPUT_DIR / safe_name
    try:
        resolved = filepath.resolve()
        output_resolved = OUTPUT_DIR.resolve()
        if not str(resolved).startswith(str(output_resolved)):
            return "Access denied", 403
    except Exception:
        return "Invalid path", 400
    if not filepath.exists():
        return "File not found", 404
    return send_file(str(filepath), as_attachment=True)

# ── Tab: AI Settings ─────────────────────────────────────────────────────────

@app.route("/tab/settings")
def tab_settings():
    if g := gate(): return g
    from ai_client import (load_settings, PROVIDERS, GROQ_MODELS, CEREBRAS_MODELS,
                            ANTHROPIC_MODELS, OPENAI_MODELS)
    s = load_settings()
    provider = s.get("provider", "groq")

    def _sel(opts, current):
        return "".join(
            f'<option value="{v}" {"selected" if v==current else ""}>{l}</option>'
            for v, l in opts
        )

    groq_opts      = _sel(GROQ_MODELS,      s["groq"].get("model",""))
    cerebras_opts  = _sel(CEREBRAS_MODELS,   s["cerebras"].get("model",""))
    anthropic_opts = _sel(ANTHROPIC_MODELS,  s["anthropic"].get("model",""))
    openai_opts    = _sel(OPENAI_MODELS,     s["openai"].get("model",""))

    provider_opts = "".join(
        f'<option value="{v}" {"selected" if v==provider else ""}>{l}</option>'
        for v, l in PROVIDERS
    )

    def _key_input(pid, placeholder, val):
        return (
            f'<label style="font-size:.82rem;color:var(--muted);display:block;margin-bottom:6px">API Key</label>'
            f'<div style="position:relative">'
            f'<input id="{pid}-key" type="password" placeholder="{placeholder}" value="{val}"'
            f' style="width:100%;padding:8px 36px 8px 10px;background:var(--surface);border:1px solid var(--border);'
            f'border-radius:6px;color:var(--text);font-size:.88rem;margin-bottom:14px">'
            f'<span onclick="toggleKeyVis(\'{pid}-key\')" title="Show/hide"'
            f' style="position:absolute;right:10px;top:9px;cursor:pointer;color:var(--muted);font-size:.85rem">👁</span>'
            f'</div>'
        )

    def _model_select(pid, opts_html):
        return (
            f'<label style="font-size:.82rem;color:var(--muted);display:block;margin-bottom:6px">Model</label>'
            f'<select id="{pid}-model" style="width:100%;padding:8px 10px;background:var(--surface);'
            f'border:1px solid var(--border);border-radius:6px;color:var(--text);font-size:.88rem;margin-bottom:18px">'
            f'{opts_html}</select>'
        )

    return f"""
<div class="input-card" style="max-width:580px">
  <h3 style="margin-bottom:4px;font-size:1rem">AI Provider</h3>
  <p style="font-size:.82rem;color:var(--muted);margin-bottom:18px;line-height:1.6">
    Groq and Cerebras are <strong style="color:var(--green)">100% free</strong> — no credit card.
    Get a key in under a minute, paste it below, and you're live.
  </p>

  <div style="background:#0f2a1a;border:1px solid #16a34a;border-radius:8px;padding:10px 14px;
    font-size:.82rem;color:#ffffff;margin-bottom:18px;line-height:1.7">
    <strong>Recommended free setup:</strong><br>
    1. Go to <a href="https://console.groq.com" target="_blank" style="color:#15803d">console.groq.com</a>
       → sign up → API Keys → Create key<br>
    2. Paste key below → Save → Test Connection
  </div>

  <div id="ai-save-msg" style="display:none;background:#dcfce7;border:1px solid #16a34a;border-radius:6px;
    padding:8px 14px;font-size:.82rem;color:#ffffff;margin-bottom:14px">✅ Settings saved.</div>
  <div id="ai-err-msg" style="display:none;background:#fee2e2;border:1px solid #fecaca;border-radius:6px;
    padding:8px 14px;font-size:.82rem;color:#b91c1c;margin-bottom:14px"></div>

  <label style="font-size:.82rem;color:var(--muted);display:block;margin-bottom:6px">Provider</label>
  <select id="ai-provider" onchange="toggleProviderPanels()"
    style="width:100%;padding:8px 10px;background:var(--surface);border:1px solid var(--border);
           border-radius:6px;color:var(--text);font-size:.88rem;margin-bottom:20px">
    {provider_opts}
  </select>

  <!-- Groq -->
  <div id="panel-groq" style="display:none">
    {_key_input("groq", "gsk_…", s["groq"].get("api_key",""))}
    {_model_select("groq", groq_opts)}
    <p style="font-size:.75rem;color:var(--muted)">
      Free tier: 14,400 req/day · no card needed ·
      <a href="https://console.groq.com" target="_blank" style="color:var(--accent)">console.groq.com</a>
    </p>
  </div>

  <!-- Cerebras -->
  <div id="panel-cerebras" style="display:none">
    {_key_input("cerebras", "csk-…", s["cerebras"].get("api_key",""))}
    {_model_select("cerebras", cerebras_opts)}
    <p style="font-size:.75rem;color:var(--muted)">
      Free tier · ultra-fast inference ·
      <a href="https://cloud.cerebras.ai" target="_blank" style="color:var(--accent)">cloud.cerebras.ai</a>
    </p>
  </div>

  <!-- Anthropic -->
  <div id="panel-anthropic" style="display:none">
    {_key_input("anthropic", "sk-ant-…", s["anthropic"].get("api_key",""))}
    {_model_select("anthropic", anthropic_opts)}
    <p style="font-size:.75rem;color:var(--muted)">
      Paid · best reasoning quality ·
      <a href="https://console.anthropic.com" target="_blank" style="color:var(--accent)">console.anthropic.com</a>
    </p>
  </div>

  <!-- OpenAI -->
  <div id="panel-openai" style="display:none">
    {_key_input("openai", "sk-…", s["openai"].get("api_key",""))}
    {_model_select("openai", openai_opts)}
    <p style="font-size:.75rem;color:var(--muted)">
      Paid ·
      <a href="https://platform.openai.com/api-keys" target="_blank" style="color:var(--accent)">platform.openai.com</a>
    </p>
  </div>

  <!-- Ollama -->
  <div id="panel-ollama" style="display:none">
    <div style="background:#fef3c7;border:1px solid #fef3c7;border-radius:6px;padding:8px 12px;
      font-size:.8rem;color:#b45309;margin-bottom:14px">
      ⚠️ Ollama runs on your machine only — not available on Render/cloud deployments.
      Use Groq or Cerebras for hosted use.
    </div>
    <label style="font-size:.82rem;color:var(--muted);display:block;margin-bottom:6px">Ollama URL</label>
    <input id="ollama-url" type="text" placeholder="http://localhost:11434"
      value="{s['ollama'].get('base_url','http://localhost:11434')}"
      style="width:100%;padding:8px 10px;background:var(--surface);border:1px solid var(--border);
             border-radius:6px;color:var(--text);font-size:.88rem;margin-bottom:14px">
    <label style="font-size:.82rem;color:var(--muted);display:block;margin-bottom:6px">Model</label>
    <input id="ollama-model" type="text" placeholder="llama3.2"
      value="{s['ollama'].get('model','llama3.2')}"
      style="width:100%;padding:8px 10px;background:var(--surface);border:1px solid var(--border);
             border-radius:6px;color:var(--text);font-size:.88rem;margin-bottom:14px">
  </div>

  <div style="display:flex;gap:10px;margin-top:20px">
    <button class="btn btn-primary" onclick="saveAISettings()">💾 Save Settings</button>
    <button class="btn btn-ghost"   onclick="testAIConnection()">🔌 Test Connection</button>
  </div>
  <div id="test-result" style="margin-top:12px;font-size:.82rem;color:var(--muted)"></div>

  <div style="margin-top:28px;padding-top:18px;border-top:1px solid var(--border)">
    <p style="font-size:.75rem;color:var(--muted);margin-bottom:8px;font-weight:600;text-transform:uppercase;letter-spacing:.04em">
      Saved Key Reference
    </p>
    <div style="background:var(--surface);border:1px solid var(--border);border-radius:8px;padding:10px 14px;
      font-size:.78rem;color:var(--muted);font-family:monospace;display:flex;align-items:center;justify-content:space-between;gap:10px">
      <span id="saved-key-display">gsk_•••••••••••••••••••••••••••••••Lep4at</span>
      <button onclick="copyGroqKey()" style="background:none;border:1px solid var(--border);border-radius:4px;
        color:var(--muted);font-size:.72rem;padding:2px 8px;cursor:pointer">Copy</button>
    </div>
    <p style="font-size:.72rem;color:var(--muted);margin-top:6px">
      Your Groq API key — paste into the Groq key field above if not already saved.
    </p>
  </div>
</div>

<script>
const AI_PANELS = ['groq','cerebras','anthropic','openai','ollama'];

function toggleProviderPanels() {{
  const p = document.getElementById('ai-provider').value;
  AI_PANELS.forEach(id => {{
    document.getElementById('panel-'+id).style.display = (id===p) ? 'block' : 'none';
  }});
}}
toggleProviderPanels();

function toggleKeyVis(id) {{
  const el = document.getElementById(id);
  el.type = el.type === 'password' ? 'text' : 'password';
}}

async function saveAISettings() {{
  const provider = document.getElementById('ai-provider').value;
  const g = id => document.getElementById(id)?.value || '';
  const payload = {{
    provider,
    groq:      {{ api_key: g('groq-key'),      model: g('groq-model') }},
    cerebras:  {{ api_key: g('cerebras-key'),  model: g('cerebras-model') }},
    anthropic: {{ api_key: g('anthropic-key'), model: g('anthropic-model') }},
    openai:    {{ api_key: g('openai-key'),    model: g('openai-model') }},
    ollama:    {{ base_url: g('ollama-url') || 'http://localhost:11434', model: g('ollama-model') || 'llama3.2' }},
  }};
  const r = await fetch('/api/ai-settings', {{
    method: 'POST', headers: {{'Content-Type': 'application/json'}},
    body: JSON.stringify(payload),
  }});
  const data = await r.json();
  const ok = document.getElementById('ai-save-msg');
  const err = document.getElementById('ai-err-msg');
  if (data.ok) {{ ok.style.display='block'; err.style.display='none'; setTimeout(()=>ok.style.display='none',3000); }}
  else {{ err.textContent = data.error||'Save failed'; err.style.display='block'; ok.style.display='none'; }}
}}

async function testAIConnection() {{
  const el = document.getElementById('test-result');
  el.style.color = 'var(--muted)'; el.textContent = 'Testing…';
  const r = await fetch('/api/ai-test');
  const data = await r.json();
  if (data.ok) {{
    el.style.color = data.note ? 'var(--yellow)' : 'var(--green)';
    el.textContent = data.note ? '⚠️ ' + data.note : '✅ Connected — ' + (data.model || data.provider);
  }} else {{
    el.style.color = 'var(--red)';
    el.textContent = '❌ ' + (data.error || 'Connection failed');
  }}
}}

function copyGroqKey() {{
  navigator.clipboard.writeText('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')
    .then(() => {{
      const btn = event.target; btn.textContent = 'Copied!';
      setTimeout(() => btn.textContent = 'Copy', 1500);
    }});
}}
</script>"""


@app.route("/api/ai-settings", methods=["GET", "POST"])
def api_ai_settings():
    if g := gate(): return g
    from ai_client import load_settings, save_settings, DEFAULT_SETTINGS
    KEY_PROVIDERS = ("groq", "cerebras", "anthropic", "openai")
    ALL_PROVIDERS = KEY_PROVIDERS + ("ollama",)

    if request.method == "GET":
        s = load_settings()
        masked = json.loads(json.dumps(s))
        for prov in KEY_PROVIDERS:
            if masked.get(prov, {}).get("api_key"):
                masked[prov]["api_key"] = "••••••••"
        return jsonify(masked)

    try:
        data = request.get_json(force=True)
        current = load_settings()
        if "provider" in data:
            current["provider"] = data["provider"]
        for prov in ALL_PROVIDERS:
            if prov not in data:
                continue
            for field, val in data[prov].items():
                # Don't overwrite a real key with the masked placeholder
                if field == "api_key" and val == "••••••••":
                    continue
                current[prov][field] = val
        save_settings(current)
        return jsonify(ok=True)
    except Exception as exc:
        return jsonify(ok=False, error=str(exc)), 400


@app.route("/api/ai-test")
def api_ai_test():
    if g := gate(): return g
    from ai_client import load_settings, has_valid_config, stream_chat, get_active_provider
    s = load_settings()
    provider = get_active_provider(s)

    if not has_valid_config(s):
        return jsonify(ok=False, error="No AI provider configured. Enter your details and click Save first.")

    # Ollama can only be tested when running locally — it binds to localhost
    if provider == "ollama" and HOSTED:
        return jsonify(ok=True, provider="ollama",
                       model=s["ollama"].get("model", ""),
                       note="Ollama runs locally — cannot test from Render. Settings saved; it will work when you run the app on your machine.")

    try:
        result = ""
        for chunk in stream_chat("You are a test assistant.", "Reply with exactly: OK", s):
            result += chunk
            if len(result) > 200:
                break
        return jsonify(ok=True, provider=provider,
                       model=s[provider].get("model", ""))
    except Exception as exc:
        return jsonify(ok=False, error=str(exc))


# ── Launch ────────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5050))
    if not RENDER:
        pin_display = APP_PIN if APP_PIN else "(none — open access)"
        print(f"\n  PunchCAREER")
        print(f"  URL : http://localhost:{port}")
        print(f"  PIN : {pin_display}")
        print(f"  Press Ctrl+C to stop\n")
        threading.Timer(1.5, lambda: webbrowser.open(f"http://localhost:{port}")).start()
    app.run(host="0.0.0.0", port=port, debug=False, threaded=True)
