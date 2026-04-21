"""
pipeline.py
===========
Orchestrator: reads the Excel tracker, auto-fills JD details, finds MSU Broad
alumni, builds tailored PDFs, and writes everything back to the tracker.

TRACKER COLUMNS (auto-created):
  -- ROLE INFO --
  A: #            B: Date Added   C: Company      D: Role/Title   E: Job ID
  F: Department   G: Team

  -- LOCATION & WORK --
  H: Location(s)  I: Type         J: Remote Policy

  -- COMPENSATION --
  K: Pay Range    L: Benefits

  -- VISA / COMPLIANCE --
  M: Visa Noted   N: Visa Details

  -- PIPELINE --
  O: JD URL       P: Fit Score    Q: Status       R: PDF Path     S: Generated

  -- NETWORKING (MSU Broad) --
  T: Alumni @ Co  U: LinkedIn URL V: Google URL   W: Top Contact  X: Contact Status

  -- NOTES --
  Y: Notes        Z: Red Flags

USAGE:
  # Add a JD → auto-scrape + extract + alumni search + build PDF + update tracker
  python pipeline.py add "https://..." "Nike" "Senior Specialist"

  # Process all Pending rows (e.g. URLs added manually in Excel)
  python pipeline.py run

  # Process one specific row
  python pipeline.py run --row 3

  # One-off: build PDF from URL without touching the tracker
  python pipeline.py url "https://..."
"""

import os
import re
import sys
import argparse
from datetime import date
from pathlib import Path

import openpyxl
from openpyxl.styles import (
    Font, PatternFill, Alignment, Border, Side, GradientFill
)
from openpyxl.utils import get_column_letter
from openpyxl.styles.numbers import FORMAT_TEXT

from tailor import tailor_for_jd, scrape_jd, extract_jd_details, find_msu_alumni
from resume_builder import build_resume

# ── config ────────────────────────────────────────────────────────────────────

BASE_DIR     = Path(__file__).parent
TRACKER_PATH = BASE_DIR / "tracker" / "job_tracker.xlsx"
OUTPUT_DIR   = BASE_DIR / "output"
SHEET_NAME   = "Applications"

# Column index map (1-based)
COL = {
    # ROLE INFO
    "num":            1,   # A
    "date_added":     2,   # B
    "company":        3,   # C
    "role":           4,   # D
    "job_id":         5,   # E
    "department":     6,   # F
    "team":           7,   # G
    # LOCATION & WORK
    "locations":      8,   # H
    "emp_type":       9,   # I
    "remote_policy":  10,  # J
    # COMPENSATION
    "pay_range":      11,  # K
    "benefits":       12,  # L
    # VISA
    "visa_mentioned": 13,  # M
    "visa_details":   14,  # N
    # PIPELINE
    "jd_url":         15,  # O
    "fit_score":      16,  # P
    "status":         17,  # Q
    "pdf_path":       18,  # R
    "generated":      19,  # S
    # NETWORKING
    "alumni_names":   20,  # T
    "li_search":      21,  # U
    "google_search":  22,  # V
    "top_contact":    23,  # W
    "contact_status": 24,  # X
    # NOTES
    "notes":          25,  # Y
    "red_flags":      26,  # Z
}

TOTAL_COLS = 26

SKIP_STATUSES = {
    "Generated", "Applied", "Interview", "Offer",
    "Rejected", "Discarded", "Skip", "SKIP", "Error",
}

# ── colour palette ────────────────────────────────────────────────────────────

def _fill(hex_color: str) -> PatternFill:
    return PatternFill("solid", fgColor=hex_color)

def _font(bold=False, color="000000", size=9, italic=False) -> Font:
    return Font(name="Calibri", bold=bold, color=color, size=size, italic=italic)

def _border_thin() -> Border:
    s = Side(style="thin", color="D0D0D0")
    return Border(left=s, right=s, top=s, bottom=s)

def _center() -> Alignment:
    return Alignment(horizontal="center", vertical="center", wrap_text=True)

def _left() -> Alignment:
    return Alignment(horizontal="left", vertical="center", wrap_text=True)

# Group header fills
GRP = {
    "role":       "1F3864",  # dark navy
    "location":   "4B2E83",  # purple
    "comp":       "155724",  # dark green
    "visa":       "7B3F00",  # brown/orange
    "pipeline":   "856404",  # dark yellow
    "network":    "6D0A3E",  # dark pink/maroon
    "notes":      "333333",  # dark grey
}
# Row fills
ROW_FILLS = {
    "Generated": _fill("E2EFDA"),   # light green
    "Applied":   _fill("D1ECF1"),   # light blue
    "Interview": _fill("CCE5FF"),   # blue
    "Offer":     _fill("FFF3CD"),   # gold
    "Pending":   _fill("FFF9C4"),   # light yellow
    "Error":     _fill("F8D7DA"),   # light red
    "Skip":      _fill("F5F5F5"),   # grey
}

HEADERS_DEF = [
    # (col_key, display_label, width, group_key)
    ("num",            "#",               5,  "role"),
    ("date_added",     "Date Added",      12, "role"),
    ("company",        "Company",         22, "role"),
    ("role",           "Role / Title",    30, "role"),
    ("job_id",         "Job ID",          12, "role"),
    ("department",     "Department",      22, "role"),
    ("team",           "Team",            22, "role"),
    ("locations",      "Location(s)",     25, "location"),
    ("emp_type",       "Type",            12, "location"),
    ("remote_policy",  "Remote Policy",   14, "location"),
    ("pay_range",      "Pay Range",       18, "comp"),
    ("benefits",       "Benefits",        35, "comp"),
    ("visa_mentioned", "Visa Noted",      12, "visa"),
    ("visa_details",   "Visa Details",    40, "visa"),
    ("jd_url",         "JD URL",          50, "pipeline"),
    ("fit_score",      "Fit Score",       10, "pipeline"),
    ("status",         "Status",          14, "pipeline"),
    ("pdf_path",       "PDF Path",        50, "pipeline"),
    ("generated",      "Generated",       13, "pipeline"),
    ("alumni_names",   "MSU Alumni @ Co", 35, "network"),
    ("li_search",      "LinkedIn Search", 50, "network"),
    ("google_search",  "Google Search",   50, "network"),
    ("top_contact",    "Top Contact",     25, "network"),
    ("contact_status", "Contact Status",  16, "network"),
    ("notes",          "Notes",           35, "notes"),
    ("red_flags",      "Red Flags",       35, "notes"),
]


# ── tracker helpers ───────────────────────────────────────────────────────────

def _ensure_tracker() -> openpyxl.Workbook:
    TRACKER_PATH.parent.mkdir(parents=True, exist_ok=True)
    if TRACKER_PATH.exists():
        return openpyxl.load_workbook(TRACKER_PATH)

    print(f"[pipeline] creating tracker: {TRACKER_PATH}")
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = SHEET_NAME
    ws.row_dimensions[1].height = 28

    for col_key, label, width, grp in HEADERS_DEF:
        col_idx = COL[col_key]
        cell = ws.cell(row=1, column=col_idx, value=label)
        cell.font      = Font(name="Calibri", bold=True, color="FFFFFF", size=9)
        cell.fill      = _fill(GRP[grp])
        cell.alignment = _center()
        cell.border    = _border_thin()
        ws.column_dimensions[get_column_letter(col_idx)].width = width

    ws.freeze_panes = "A2"
    wb.save(TRACKER_PATH)
    return wb


def _ws(wb: openpyxl.Workbook):
    return wb[SHEET_NAME] if SHEET_NAME in wb.sheetnames else wb.active


def _cell(ws, row: int, col_key: str):
    return ws.cell(row=row, column=COL[col_key])


def _slug(company: str, role: str) -> str:
    raw = f"{company}-{role}".lower()
    return re.sub(r"[^a-z0-9]+", "-", raw).strip("-")[:55]


def _colour_row(ws, row: int, status: str):
    fill = ROW_FILLS.get(status, ROW_FILLS["Pending"])
    for col_idx in range(1, TOTAL_COLS + 1):
        c = ws.cell(row=row, column=col_idx)
        c.fill      = fill
        c.border    = _border_thin()
        c.alignment = _left()
        c.font      = _font(size=9)


def _set(ws, row: int, col_key: str, value):
    c = _cell(ws, row, col_key)
    c.value     = str(value) if value is not None else ""
    c.alignment = _left()
    c.font      = _font(size=9)


def _hyperlink(ws, row: int, col_key: str, url: str, label: str = None):
    c        = _cell(ws, row, col_key)
    c.value  = label or url
    if url:
        c.hyperlink    = url
        c.font         = Font(name="Calibri", size=9,
                               color="0563C1", underline="single")
    c.alignment = _left()


# ── core pipeline steps ───────────────────────────────────────────────────────

def _process_row(ws, row: int, jd_url: str, company: str, role: str) -> str:
    """
    Full pipeline for one tracker row:
      scrape → extract details → find alumni → tailor → build PDF → update row
    Returns the PDF path.
    """
    api_key = os.environ.get("ANTHROPIC_API_KEY", "")
    today   = date.today().strftime("%Y-%m-%d")
    OUTPUT_DIR.mkdir(exist_ok=True)

    # 1. Scrape JD
    print(f"  [1/4] scraping JD...")
    jd_text = scrape_jd(jd_url)

    # 2. Extract structured details
    print(f"  [2/4] extracting JD details...")
    details = extract_jd_details(jd_text, jd_url, api_key)

    # Fill detail columns
    _set(ws, row, "job_id",         details.get("job_id", ""))
    _set(ws, row, "department",     details.get("department", ""))
    _set(ws, row, "team",           details.get("team", ""))
    _set(ws, row, "locations",      details.get("locations", ""))
    _set(ws, row, "emp_type",       details.get("employment_type", ""))
    _set(ws, row, "remote_policy",  details.get("remote_policy", ""))
    _set(ws, row, "pay_range",      details.get("pay_range", "Not listed"))
    _set(ws, row, "benefits",       details.get("benefits", ""))
    _set(ws, row, "visa_mentioned", details.get("visa_mentioned", ""))
    _set(ws, row, "visa_details",   details.get("visa_details", ""))

    # Visa alert in red flags if sponsorship not available
    vd = details.get("visa_details", "").lower()
    if "no sponsorship" in vd or "citizen" in vd or "clearance" in vd:
        _set(ws, row, "red_flags",
             "⚠️ Visa/sponsorship language — verify TN eligibility")

    # 3. MSU alumni search
    print(f"  [3/4] searching MSU Broad alumni...")
    alumni = find_msu_alumni(company)
    _set(ws, row, "alumni_names",   alumni.get("alumni_summary", ""))
    _hyperlink(ws, row, "li_search",  alumni["linkedin_search_url"], "LinkedIn Search")
    _hyperlink(ws, row, "google_search", alumni["google_search_url"], "Google Search")

    # 4. Tailor + build PDF
    print(f"  [4/4] tailoring resume and building PDF...")
    slug     = _slug(company, role)
    docx_out = str(OUTPUT_DIR / f"resume-{slug}-{today}.docx")
    content  = tailor_for_jd(jd_url, jd_text=jd_text)
    pdf_path = build_resume(content, docx_path=docx_out, pdf=True)

    # Update pipeline columns
    score = content.get("fit_score")
    _set(ws, row, "fit_score", f"{score}/100" if score else "—")
    _set(ws, row, "status",    "Generated")
    _set(ws, row, "generated", today)
    _hyperlink(ws, row, "pdf_path", f"file:///{pdf_path.replace(chr(92), '/')}", "Open PDF")

    _colour_row(ws, row, "Generated")
    return pdf_path


# ── public commands ───────────────────────────────────────────────────────────

def add_and_process(jd_url: str, company: str = "", role: str = ""):
    """
    Add a new row to the tracker, immediately scrape, extract details,
    find alumni, build PDF, and mark Generated — all in one shot.
    """
    wb  = _ensure_tracker()
    ws  = _ws(wb)
    today = date.today().strftime("%Y-%m-%d")

    next_num = ws.max_row   # row 1 = header, so this gives the right sequence number
    ws.append([""] * TOTAL_COLS)
    row = ws.max_row

    _set(ws, row, "num",       next_num)
    _set(ws, row, "date_added", today)
    _set(ws, row, "company",    company)
    _set(ws, row, "role",       role)
    _hyperlink(ws, row, "jd_url", jd_url, jd_url[:60])
    _set(ws, row, "status",     "Pending")
    _colour_row(ws, row, "Pending")
    wb.save(TRACKER_PATH)
    print(f"\n[pipeline] row {row} added: {company} — {role}")

    print(f"[pipeline] auto-processing row {row}...")
    try:
        pdf = _process_row(ws, row, jd_url, company, role)
        wb.save(TRACKER_PATH)
        print(f"\n[pipeline] done — PDF: {pdf}")
        if ws.cell(row=row, column=COL["fit_score"]).value not in ("—", "", None):
            print(f"[pipeline] fit score: {ws.cell(row=row, column=COL['fit_score']).value}")
    except Exception as e:
        _set(ws, row, "status", "Error")
        _set(ws, row, "notes",  f"ERROR: {e}")
        _colour_row(ws, row, "Error")
        wb.save(TRACKER_PATH)
        print(f"[pipeline] ERROR: {e}")
        raise


def process_all(target_row: int = None):
    """Process all Pending rows in the tracker (or a specific row number)."""
    wb  = _ensure_tracker()
    ws  = _ws(wb)
    done = 0

    for row_idx in range(2, ws.max_row + 1):
        if target_row and row_idx != target_row:
            continue

        jd_url  = (_cell(ws, row_idx, "jd_url").value  or "").strip()
        status  = (_cell(ws, row_idx, "status").value   or "").strip()
        company = (_cell(ws, row_idx, "company").value  or "company").strip()
        role    = (_cell(ws, row_idx, "role").value     or "role").strip()

        if not jd_url:
            continue
        if status in SKIP_STATUSES:
            print(f"[pipeline] row {row_idx} — skipping ({status})")
            continue

        print(f"\n[pipeline] row {row_idx}: {company} — {role}")
        try:
            _process_row(ws, row_idx, jd_url, company, role)
            done += 1
        except Exception as e:
            print(f"[pipeline] ERROR row {row_idx}: {e}")
            _set(ws, row_idx, "status", "Error")
            _set(ws, row_idx, "notes",  str(e))
            _colour_row(ws, row_idx, "Error")

    wb.save(TRACKER_PATH)
    print(f"\n[pipeline] done — {done} resume(s) generated. Tracker: {TRACKER_PATH}")


def process_url_only(jd_url: str):
    """One-off: tailor + PDF without touching the tracker."""
    OUTPUT_DIR.mkdir(exist_ok=True)
    today    = date.today().strftime("%Y-%m-%d")
    docx_out = str(OUTPUT_DIR / f"resume-oneoff-{today}.docx")
    content  = tailor_for_jd(jd_url)
    pdf_path = build_resume(content, docx_path=docx_out, pdf=True)
    print(f"\n[pipeline] one-off complete: {pdf_path}")
    if content.get("fit_score"):
        print(f"[pipeline] fit score: {content['fit_score']}/100")


# ── CLI ───────────────────────────────────────────────────────────────────────

def _cli():
    parser = argparse.ArgumentParser(
        description=(
            "Resume pipeline — paste a JD URL to auto-scrape, extract details, "
            "find MSU alumni, tailor resume, build PDF, and log everything to Excel."
        )
    )
    sub = parser.add_subparsers(dest="cmd")

    p_add = sub.add_parser("add",
        help="Add JD URL → auto-fill all details + generate PDF (default command)")
    p_add.add_argument("url",               help="JD posting URL")
    p_add.add_argument("company", nargs="?", default="", help="Company name")
    p_add.add_argument("role",    nargs="?", default="", help="Role title")

    p_run = sub.add_parser("run", help="Process all Pending rows in the tracker")
    p_run.add_argument("--row", type=int, help="Process only this row number")

    p_url = sub.add_parser("url", help="One-off PDF from URL (no tracker update)")
    p_url.add_argument("url", help="JD posting URL")

    args = parser.parse_args()

    if args.cmd == "run":
        process_all(target_row=getattr(args, "row", None))
    elif args.cmd == "url":
        process_url_only(args.url)
    else:
        # default is "add" — works even if cmd is None (bare args)
        url     = getattr(args, "url",     None) or (sys.argv[1] if len(sys.argv) > 1 else None)
        company = getattr(args, "company", "") or (sys.argv[2] if len(sys.argv) > 2 else "")
        role    = getattr(args, "role",    "") or (sys.argv[3] if len(sys.argv) > 3 else "")
        if not url:
            parser.print_help()
            sys.exit(1)
        add_and_process(url, company, role)


if __name__ == "__main__":
    _cli()
