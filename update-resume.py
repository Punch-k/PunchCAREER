"""
Career-Ops: Generalized resume updater — preserves bold/italic/underline formatting.
Usage: py -3 update-resume.py <job-slug>
Reads content from a job-specific config dict at the bottom, applies it to
resume-template.docx, and saves to output/<job-slug>.docx.

IMPORTANT: Never use paragraph.text = "..." — it wipes all run formatting.
Use set_para() below which clears runs but restores the first run's format flags.
"""

import sys
import copy
from docx import Document
from docx.oxml.ns import qn
from docx.oxml import OxmlElement


def blank_para(para, doc):
    """
    Fully silence a placeholder paragraph: strip list bullet, change to Normal style,
    collapse spacing to near-zero so it takes up no visual space.
    """
    from docx.shared import Pt
    _clear_para_content(para, remove_list=True)
    para.style = doc.styles['Normal']
    para.paragraph_format.space_before = Pt(0)
    para.paragraph_format.space_after = Pt(0)
    para.paragraph_format.line_spacing = Pt(1)


def _clear_para_content(para, remove_list=False):
    """
    Remove ALL content children from a paragraph XML element while keeping
    paragraph properties (<w:pPr>). This handles runs, hyperlinks, bookmarks,
    and any other inline content that para.runs misses.
    If remove_list=True, also strips <w:numPr> from pPr to eliminate bullet rendering.
    Returns (bold, italic, underline, font_name, font_size) from the first run found.
    """
    from docx.oxml.ns import qn
    bold, italic, underline, font_name, font_size = None, None, None, None, None
    if para.runs:
        r0 = para.runs[0]
        bold, italic, underline = r0.bold, r0.italic, r0.underline
        font_name, font_size = r0.font.name, r0.font.size
    pPr = para._element.find(qn('w:pPr'))
    para._element.clear()
    if pPr is not None:
        if remove_list:
            numPr = pPr.find(qn('w:numPr'))
            if numPr is not None:
                pPr.remove(numPr)
        para._element.append(pPr)
    return bold, italic, underline, font_name, font_size


def set_para(para, text, bold=None, italic=None, underline=None):
    """
    Set paragraph to a single run of text. Preserves first-run formatting
    unless overrides are passed. Safely clears hyperlinks and all inline content.
    """
    orig_bold, orig_italic, orig_underline, font_name, font_size = _clear_para_content(para)
    run = para.add_run(text)
    run.bold = bold if bold is not None else orig_bold
    run.italic = italic if italic is not None else orig_italic
    run.underline = underline if underline is not None else orig_underline
    if font_name:
        run.font.name = font_name
    if font_size:
        run.font.size = font_size


def set_para_runs(para, runs_spec):
    """
    Set paragraph with multiple runs of different formats.
    runs_spec: list of (text, bold, italic, underline) tuples.
    Example: [("Ward Tires,", True, None, None), (" Calgary, AB", None, None, None)]
    """
    _clear_para_content(para)
    for text, bold, italic, underline in runs_spec:
        run = para.add_run(text)
        run.bold = bold
        run.italic = italic
        run.underline = underline


def tighten_for_one_page(doc):
    """
    Reduce paragraph spacing on known overflow offenders so resume stays one page.
    Only touches space_before — does not change font size or margins.
    """
    from docx.shared import Pt
    p = doc.paragraphs
    # ADDITIONAL section header has 7.8pt before — bring to 3pt
    if len(p) > 44:
        p[44].paragraph_format.space_before = Pt(3)
    # Skill bullets: 2.1pt each × 8 = significant. Bring to 1pt.
    for i in range(10, 18):
        if len(p) > i:
            p[i].paragraph_format.space_before = Pt(1)
    # Six Flags & Fiverr bullets: 2.4pt — bring to 1pt
    for i in [22, 23, 34, 35]:
        if len(p) > i:
            p[i].paragraph_format.space_before = Pt(1)
    # Ward Tires bullet 3 anomaly: 1.2pt — normalize to 0.05pt
    if len(p) > 29:
        p[29].paragraph_format.space_before = Pt(0.05)
    # Additional bullets
    for i in [45, 46, 47]:
        if len(p) > i:
            p[i].paragraph_format.space_before = Pt(1)


def build_resume(job_slug, content):
    doc = Document('resume-template.docx')
    p = doc.paragraphs

    # Contact line (para 1) — single line, plain format
    set_para(p[1], content['contact'])

    # Executive Summary text (para 6)
    set_para(p[6], content['summary'])

    # Skills (paras 10-17) — 8 items required
    skills = content['skills'][:8]
    for i, skill in enumerate(skills):
        set_para(p[10 + i], skill)

    # Experience: Six Flags (para 20 = company, 21 = title+date, 22-23 = bullets)
    sf = content['six_flags']
    set_para_runs(p[20], [
        (sf['company_bold'], True, None, None),
        (sf['company_plain'], None, None, None),
    ])
    set_para_runs(p[21], [
        (sf['title'], None, True, None),
        ('\t', None, True, None),
        (sf['dates'], True, None, None),
    ])
    for i, bullet in enumerate(sf['bullets'][:2]):
        set_para(p[22 + i], bullet)

    # Experience: Ward Tires (para 25 = company, 26 = title+date, 27-30 = bullets)
    wt = content['ward_tires']
    set_para_runs(p[25], [
        (wt['company_bold'], True, None, None),
        (wt['company_plain'], None, None, None),
    ])
    set_para_runs(p[26], [
        (wt['title'], None, True, None),
        ('\t', None, True, None),
        (wt['dates'], True, None, None),
    ])
    for i, bullet in enumerate(wt['bullets'][:4]):
        set_para(p[27 + i], bullet)

    # Experience: Fiverr (para 32 = company, 33 = title+date, 34-36 = bullets)
    fv = content['fiverr']
    set_para_runs(p[32], [
        (fv['company_bold'], True, None, None),
        (fv['company_plain'], None, None, None),
    ])
    set_para_runs(p[33], [
        (fv['title'], None, True, None),
        ('\t', None, True, None),
        (fv['dates'], True, None, None),
    ])
    for i, bullet in enumerate(fv['bullets'][:3]):
        set_para(p[34 + i], bullet)
    if len(fv['bullets']) < 3:
        blank_para(p[36], doc)

    # Education (para 39 = MSU, 40 = degree, 42 = NIE, 43 = NIE degree)
    set_para_runs(p[39], [
        ('Michigan State University', True, None, None),
        (', Broad College of Business, MI, USA', None, None, False),  # no underline
        ('     ' + ' ' * 20, None, None, None),
        (content['msu_grad_date'], True, None, None),
    ])
    set_para(p[40], content['msu_degree'], italic=True)
    if len(p) > 42:
        set_para_runs(p[42], [
            ('National Institute of Engineering', True, None, None),
            (', College of Civil Engineering, Mysuru, India', None, None, False),  # no underline
            ('\t\t\t', None, None, None),
            (content.get('nie_grad_date', '06/2020'), True, None, None),
        ])
    if len(p) > 43:
        set_para(p[43], content.get('nie_degree', 'Bachelor of Engineering (B.Eng.), Construction Management'), italic=True)

    # Additional (para 45 = activities, 46 = extra, 47 = work auth)
    set_para(p[45], content['activities'])
    extra = content.get('extra_activity', '')
    if not extra and len(p) > 46:
        blank_para(p[46], doc)
    else:
        set_para(p[46], extra)
    set_para(p[47], content['work_auth'])

    tighten_for_one_page(doc)

    out_path = f'output/{job_slug}.docx'
    doc.save(out_path)
    print(f'Saved: {out_path}')
    return out_path


# ─── Job-specific content configs ────────────────────────────────────────────
# Add a new dict per role. The key is the job-slug passed on the CLI.

JOBS = {
    'resume-nike-senior-specialist': {
        'contact': 'East Lansing, MI \u2022 517-893-2109 \u2022 kokkalem@msu.edu \u2022 linkedin.com/in/prapanchkokkalemada \u2022 punch\u2011k.github.io',
        'summary': (
            'STEM MBA candidate (MSU Broad, May 2026) with 5+ years designing development programs, '
            'cross-functional initiatives, and data-driven processes. Proven ability to synthesize '
            'insights into executive dashboards and sustainable systems. Track record of building '
            'collaborative program management frameworks that drive measurable outcomes.'
        ),
        'skills': [
            'Program & Project Management (Agile, Waterfall)',
            'Operational Process Design & Efficiency',
            'Data Synthesis: Qualitative & Quantitative',
            'Executive Dashboard Development & KPIs',
            'Cross-functional Stakeholder Management',
            'Communication Strategy & Storytelling',
            'Data Analysis & Visualization: Excel, Power BI',
            'People Development & Training Programs',
        ],
        'six_flags': {
            'company_bold': 'Six Flags Entertainment Corporation,',
            'company_plain': ' Sandusky, OH',
            'title': 'MBA Intern \u2013 Enterprise Risk & Compliance',
            'dates': '05/2025\u201311/2025',
            'bullets': [
                'Operationalized compliance work streams across 42 business units; designed real-time dashboard reducing reporting time by 60% through automated data workflows.',
                'Executed program milestones with 3+ cross-functional teams; synthesized operational data into executive presentations improving risk visibility.',
            ],
        },
        'ward_tires': {
            'company_bold': 'Ward Tires,',
            'company_plain': ' Calgary, AB',
            'title': 'Business Account Manager',
            'dates': '07/2021\u201308/2024',
            'bullets': [
                'Led IBP across Calgary distribution network; synchronized demand, inventory, and supply schedules to reduce inter-location transfers by 15% and cut logistics costs 10\u201315%.',
                'Designed S&OP process improvements across 200+ SKUs; aligned sales, procurement, and warehouse operations generating a 20% increase in gross revenue.',
                'Implemented dynamic labor strategy and warehouse layout optimization to reduce manpower costs and maximize technician throughput.',
                'Built JIT vendor replenishment model; streamlined goods movement between supplier and distribution locations, reducing carrying costs through tighter demand-supply sync.',
            ],
        },
        'fiverr': {
            'company_bold': 'Fiverr,',
            'company_plain': ' Toronto, ON',
            'title': 'Marketing Consultant',
            'dates': '08/2020\u201306/2021',
            'bullets': [
                'Mapped customer lifecycle journeys for SaaS clients; identified 4 critical drop-off points and implemented workflow improvements reducing churn by 18% within six months.',
                'Led email automation campaign improving subscription conversion 20%; managed SEO & SEM increasing media engagement 25\u201330%.',
            ],
        },
        'msu_grad_date': '05/2026',
        'msu_degree': 'Master of Business Administration (STEM Full-Time MBA) \u2014 Supply Chain & Marketing',
        'activities': 'President, Graduate Supply Chain Management Association (GSCMA); MBA Association Rep; Broad Consulting Club; Global Student Ambassador',
        'extra_activity': '',
        'work_auth': 'Work Authorization: TN Visa, 3-year work permit \u2014 No sponsorship required',
    },
}

# ─── Entry point ─────────────────────────────────────────────────────────────

if __name__ == '__main__':
    slug = sys.argv[1] if len(sys.argv) > 1 else 'resume-nike-senior-specialist'
    if slug not in JOBS:
        print(f'Unknown job slug: {slug}')
        print(f'Available: {list(JOBS.keys())}')
        sys.exit(1)
    build_resume(slug, JOBS[slug])
