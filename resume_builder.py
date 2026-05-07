"""
resume_builder.py
=================
Pure layout engine — zero job-specific content lives here.

Usage:
    from resume_builder import build_resume

    content = {
        "summary":    "...",
        "skills":     ["skill1", ..., "skill8"],
        "experience": [
            {
                "company":  "...",
                "location": "...",
                "title":    "...",
                "dates":    "MM/YYYY–MM/YYYY",
                "bullets":  ["...", "..."],
            },
            ...
        ],
        # optional overrides — defaults pulled from content.base
        "education":  [...],
        "additional": [...],
        "name":       "Prapanch (Punch) Kokkalemada",
        "contact":    "...",
    }

    build_resume(content, docx_path="output/resume.docx", pdf=True)
"""

import os
from docx import Document
from docx.shared import Pt, Inches, RGBColor
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml.ns import qn
from docx.oxml import OxmlElement

from content.base import NAME, CONTACT, EDUCATION, ADDITIONAL

# ── helpers ───────────────────────────────────────────────────────────────────

def _set_margins(doc, top=0.35, bottom=0.35, left=0.5, right=0.625):
    for section in doc.sections:
        section.top_margin    = Inches(top)
        section.bottom_margin = Inches(bottom)
        section.left_margin   = Inches(left)
        section.right_margin  = Inches(right)


def _set_spacing(para, before=0, after=0):
    pf = para.paragraph_format
    pf.space_before = Pt(before)
    pf.space_after  = Pt(after)


def _run(para, text, bold=False, italic=False, size=9):
    run = para.add_run(text)
    run.bold       = bold
    run.italic     = italic
    run.font.size  = Pt(size)
    run.font.name  = "Calibri"
    return run


def _right_tab(para):
    """Set a right-flush tab stop at the printable right edge (8.5" - 2×0.35" = 7.8")."""
    pPr = para._p.get_or_add_pPr()
    tabs = OxmlElement('w:tabs')
    tab  = OxmlElement('w:tab')
    tab.set(qn('w:val'), 'right')
    tab.set(qn('w:pos'), '10620')   # 7.375" in twentieths of a point (8.5" - 0.5" left - 0.625" right)
    tabs.append(tab)
    pPr.append(tabs)


def _bottom_border(para):
    pPr  = para._p.get_or_add_pPr()
    pBdr = OxmlElement('w:pBdr')
    bot  = OxmlElement('w:bottom')
    bot.set(qn('w:val'),   'single')
    bot.set(qn('w:sz'),    '6')
    bot.set(qn('w:space'), '1')
    bot.set(qn('w:color'), '000000')
    pBdr.append(bot)
    pPr.append(pBdr)


def _remove_table_borders(tbl):
    tbl_el  = tbl._tbl
    tblPr   = tbl_el.find(qn('w:tblPr'))
    if tblPr is None:
        tblPr = OxmlElement('w:tblPr')
        tbl_el.insert(0, tblPr)
    tblBorders = OxmlElement('w:tblBorders')
    for name in ('top', 'left', 'bottom', 'right', 'insideH', 'insideV'):
        b = OxmlElement(f'w:{name}')
        b.set(qn('w:val'), 'none')
        tblBorders.append(b)
    tblPr.append(tblBorders)


# ── section blocks ────────────────────────────────────────────────────────────

def _section_header(doc, text, before=3, after=0):
    p = doc.add_paragraph()
    _set_spacing(p, before=before, after=after)
    _bottom_border(p)
    run = _run(p, text, bold=True, size=9)
    run.font.all_caps = True
    return p


def _body_para(doc, text, before=1, after=0):
    p = doc.add_paragraph()
    _set_spacing(p, before=before, after=after)
    _run(p, text, size=9)
    return p


def _bullet(doc, text, before=0, after=0):
    p = doc.add_paragraph()
    _set_spacing(p, before=before, after=after)
    # Manual bullet so character is always • regardless of Word's List Bullet style
    pPr = p._p.get_or_add_pPr()
    ind = OxmlElement('w:ind')
    ind.set(qn('w:left'), '216')    # 0.15" indent in twips (1440 twips/inch)
    ind.set(qn('w:hanging'), '216')
    pPr.append(ind)
    _run(p, "\u2022  ", size=9)
    _run(p, text, size=9)
    return p


def _company_line(doc, company, location):
    p = doc.add_paragraph()
    _set_spacing(p, before=2, after=0)
    _run(p, f"{company}, {location}", bold=True, size=9)
    return p


def _title_date_line(doc, title, dates):
    p = doc.add_paragraph()
    _set_spacing(p, before=0, after=1)
    _run(p, title, italic=True, size=9)
    p.add_run("\t").font.size = Pt(9)
    _run(p, dates, bold=True, size=9)
    _right_tab(p)
    return p


def _edu_line(doc, institution, date, before=1):
    p = doc.add_paragraph()
    _set_spacing(p, before=before, after=0)
    _run(p, institution, bold=True, size=9)
    p.add_run("\t").font.size = Pt(9)
    _run(p, date, bold=True, size=9)
    _right_tab(p)
    return p


def _spacer(doc, pts=4):
    """Thin blank paragraph between sections — uses space_after to stay under Word's min line height."""
    p = doc.add_paragraph()
    _set_spacing(p, before=0, after=pts)
    # Force line height to 1pt via XML so the paragraph itself is invisible
    pPr = p._p.get_or_add_pPr()
    rPr = OxmlElement('w:rPr')
    sz = OxmlElement('w:sz')
    sz.set(qn('w:val'), '2')   # 1pt = 2 half-points
    rPr.append(sz)
    pPr.append(rPr)
    r = p.add_run(' ')
    r.font.size = Pt(1)
    return p


def _skills_table(doc, skills):
    """Render skills as a 4×2 borderless table (exactly 8 cells, padded as needed)."""
    padded = list(skills[:8]) + [""] * max(0, 8 - len(skills))
    col1, col2 = padded[:4], padded[4:8]
    table = doc.add_table(rows=4, cols=2)
    table.style = 'Table Grid'
    _remove_table_borders(table)
    for i, (s1, s2) in enumerate(zip(col1, col2)):
        row = table.rows[i]
        for cell, skill in zip(row.cells, [s1, s2]):
            cell.paragraphs[0].paragraph_format.space_before = Pt(0)
            cell.paragraphs[0].paragraph_format.space_after  = Pt(0)
            text = f"\u2022 {skill}" if skill else ""
            r = cell.paragraphs[0].add_run(text)
            r.font.name = "Calibri"
            r.font.size = Pt(9)


# ── main entry point ──────────────────────────────────────────────────────────

def build_resume(content: dict, docx_path: str, pdf: bool = True) -> str:
    """
    Build a one-page resume from a content dict.

    Required keys: summary, skills (list[str] ×8), experience (list[dict])
    Optional keys: name, contact, education, additional

    Returns the path to the generated PDF (or docx if pdf=False).
    """
    os.makedirs(os.path.dirname(docx_path) or ".", exist_ok=True)

    doc = Document()
    _set_margins(doc)

    # Default Normal style
    style = doc.styles['Normal']
    style.font.name = "Calibri"
    style.font.size = Pt(9)
    style.paragraph_format.space_before = Pt(0)
    style.paragraph_format.space_after  = Pt(0)

    # ── HEADER
    name_p = doc.add_paragraph()
    _set_spacing(name_p, before=0, after=0)
    _run(name_p, content.get("name", NAME), bold=True, size=14)

    contact_p = doc.add_paragraph()
    _set_spacing(contact_p, before=0, after=5)
    _run(contact_p, content.get("contact", CONTACT), size=9)

    # ── EXECUTIVE SUMMARY
    _section_header(doc, "EXECUTIVE SUMMARY", before=2, after=0)
    _body_para(doc, content.get("summary") or "", before=1, after=2)
    _spacer(doc)

    # ── SKILLS
    _section_header(doc, "SKILLS AND CERTIFICATIONS", before=0, after=0)
    _skills_table(doc, content["skills"])
    _spacer(doc)

    # ── EXPERIENCE
    _section_header(doc, "EXPERIENCE", before=0, after=0)
    for role in content["experience"]:
        _company_line(doc, role["company"], role["location"])
        _title_date_line(doc, role["title"], role["dates"])
        for b in role["bullets"]:
            _bullet(doc, b)
    _spacer(doc)

    # ── EDUCATION
    edu_list = content.get("education", EDUCATION)
    _section_header(doc, "EDUCATION", before=0, after=0)
    for i, e in enumerate(edu_list):
        _edu_line(doc, e["institution"], e["date"], before=(1 if i == 0 else 1))
        deg_p = doc.add_paragraph()
        _set_spacing(deg_p, before=0, after=0)
        _run(deg_p, e["degree"], italic=True, size=9)
    _spacer(doc)

    # ── ADDITIONAL
    _section_header(doc, "ADDITIONAL", before=0, after=0)
    for item in content.get("additional", ADDITIONAL):
        _bullet(doc, item)
    coverage_pct = content.get("coverage_pct")
    if coverage_pct is not None:
        missing = content.get("missing_keywords", [])
        gaps_str = ", ".join(missing[:3]) if missing else "—"
        _bullet(doc, f"ATS Keyword Match: {coverage_pct}% · Gaps: {gaps_str}")

    doc.save(docx_path)
    print(f"[builder] docx saved: {docx_path}")

    if pdf:
        pdf_path = docx_path.replace(".docx", ".pdf")
        _to_pdf(docx_path, pdf_path)
        return pdf_path

    return docx_path


def _to_pdf(docx_path: str, pdf_path: str):
    """Convert .docx → .pdf.
    Windows: Word COM automation (best fidelity).
    Linux/Mac: LibreOffice headless fallback.
    """
    import platform
    if platform.system() == "Windows":
        try:
            import comtypes.client
            word = comtypes.client.CreateObject('Word.Application')
            word.Visible = False
            try:
                doc = word.Documents.Open(os.path.abspath(docx_path))
                doc.SaveAs(os.path.abspath(pdf_path), FileFormat=17)
                doc.Close()
                print(f"[builder] pdf  saved: {pdf_path} (Word COM)")
                return
            finally:
                word.Quit()
        except Exception as e:
            print(f"[builder] Word COM failed ({e}), trying LibreOffice")

    # LibreOffice fallback (Linux / Mac / Windows without Word)
    import subprocess
    out_dir = os.path.dirname(os.path.abspath(pdf_path))
    result = subprocess.run(
        ["libreoffice", "--headless", "--convert-to", "pdf",
         "--outdir", out_dir, os.path.abspath(docx_path)],
        capture_output=True, text=True
    )
    if result.returncode != 0:
        raise RuntimeError(f"LibreOffice conversion failed: {result.stderr}")
    # LibreOffice names the file after the docx — rename if needed
    lo_pdf = os.path.join(out_dir, os.path.splitext(os.path.basename(docx_path))[0] + ".pdf")
    if lo_pdf != os.path.abspath(pdf_path):
        os.replace(lo_pdf, pdf_path)
    print(f"[builder] pdf  saved: {pdf_path} (LibreOffice)")
