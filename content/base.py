"""
content/base.py
===============
Punch Kokkalemada's full bullet pool and static profile data.

resume_builder.py reads from here via a tailored content dict.
tailor.py selects/rewrites bullets from here based on a JD.

NEVER edit bullets here to match a specific JD — that's tailor.py's job.
This file is the single source of truth for all factual claims and metrics.
"""

from personal import load_personal
_PERSONAL = load_personal()   # config/personal.yml (gitignored): contact line, work authorization

# ── PROFILE (static) ─────────────────────────────────────────────────────────

NAME        = "Prapanch (Punch) Kokkalemada"
CONTACT     = _PERSONAL["contact"]

EDUCATION = [
    {
        "institution": "Michigan State University, Broad College of Business, MI, USA",
        "degree":      "Master of Business Administration (STEM Full-Time MBA) — Supply Chain & Marketing",
        "date":        "05/2026",
    },
    {
        "institution": "National Institute of Engineering, College of Civil Engineering, Mysuru, India",
        "degree":      "Bachelor of Engineering (B.Eng.), Construction Management",
        "date":        "06/2020",
    },
]

ADDITIONAL = [
    "President, Graduate Supply Chain Management Association (GSCMA); MBA Association Rep; "
    "Broad Consulting Club; Global Student Ambassador.",
    "President of Community Engagement, National Institute of Engineering; Captain, Varsity Soccer Team.",
    *([_PERSONAL["work_authorization"]] if _PERSONAL["work_authorization"] else []),
]

# ── SKILL POOL ────────────────────────────────────────────────────────────────
# Tags map each skill to JD archetypes for keyword-match tailoring fallback.

SKILL_POOL = [
    # id, text, tags
    ("prog_mgmt",       "Program & Project Management (Agile, Waterfall)",      ["program","ops","consulting","strategy"]),
    ("process_design",  "Operational Process Design & Efficiency",               ["ops","consulting","strategy","supply_chain"]),
    ("data_synthesis",  "Data Synthesis: Qualitative & Quantitative",            ["analytics","consulting","program","strategy"]),
    ("dashboard",       "Executive Dashboard Development & KPIs",                ["analytics","ops","consulting","program"]),
    ("stakeholder",     "Cross-functional Stakeholder Management",               ["consulting","program","ops","strategy"]),
    ("comms",           "Communication Strategy & Storytelling",                 ["program","consulting","marketing","strategy"]),
    ("data_viz",        "Data Analysis & Visualization: Excel, Power BI",        ["analytics","ops","supply_chain","consulting"]),
    ("people_dev",      "People Development & Training Programs",                ["program","hr","talent"]),
    ("sop",             "S&OP & Integrated Business Planning (IBP)",             ["supply_chain","ops","consulting"]),
    ("sourcing",        "Vendor Development & Strategic Sourcing",               ["supply_chain","ops","procurement"]),
    ("forecasting",     "Demand Forecasting & Inventory Optimization",           ["supply_chain","ops"]),
    ("fin_model",       "Financial Modeling & Simulation",                       ["finance","consulting","strategy"]),
    ("crm",             "Customer Relationship Management (CRM)",                ["sales","bizdev","marketing"]),
    ("risk",            "Risk Assessment & Remediation Strategy",                ["consulting","compliance","ops"]),
    ("biz_dev",         "Business Development & GTM Strategy",                   ["bizdev","sales","strategy"]),
]


# ── BULLET POOL ───────────────────────────────────────────────────────────────
# Each bullet has:  id, role_key, text, tags, metrics (for integrity checks)

BULLETS = {

    # ── SIX FLAGS ─────────────────────────────────────────────────────────────
    "sf_dashboard": {
        "role":    "six_flags",
        "text":    "Designed real-time performance dashboard reducing reporting time by 60% through "
                   "automated data workflows, enabling faster operational decision-making across 42 business units.",
        "tags":    ["analytics","ops","program","consulting"],
        "metrics": ["60%", "42"],
    },
    "sf_program_exec": {
        "role":    "six_flags",
        "text":    "Operationalized compliance work streams across 42 business units; executed program milestones "
                   "with 3+ cross-functional teams (HR, Legal, Operations), synthesizing qualitative and quantitative "
                   "data into executive presentations improving risk visibility.",
        "tags":    ["program","ops","consulting","compliance"],
        "metrics": ["42", "3+"],
    },
    "sf_narrative": {
        "role":    "six_flags",
        "text":    "Translated complex operational insights into clear leadership narratives, enabling targeted "
                   "process interventions and driving adoption of new reporting routines across business units.",
        "tags":    ["consulting","program","comms","strategy"],
        "metrics": [],
    },
    "sf_cross_func": {
        "role":    "six_flags",
        "text":    "Coordinated end-to-end project lifecycle reviews with 3+ cross-functional teams to identify "
                   "workflow gaps, validate sign-off controls, and optimize process performance under compliance constraints.",
        "tags":    ["ops","consulting","program","compliance"],
        "metrics": ["3+"],
    },

    # ── WARD TIRES ────────────────────────────────────────────────────────────
    "wt_sop": {
        "role":    "ward_tires",
        "text":    "Designed S&OP process improvements across 200+ SKUs; aligned sales, procurement, and warehouse "
                   "operations generating a 20% increase in gross revenue.",
        "tags":    ["supply_chain","ops","consulting","strategy"],
        "metrics": ["200+", "20%"],
    },
    "wt_ibp": {
        "role":    "ward_tires",
        "text":    "Led IBP across Calgary distribution network; synchronized demand forecasts, inventory positions, "
                   "and supply schedules to reduce inter-location transfers by 15% and cut logistics costs 10–15%.",
        "tags":    ["supply_chain","ops","consulting"],
        "metrics": ["15%", "10–15%"],
    },
    "wt_labor": {
        "role":    "ward_tires",
        "text":    "Implemented dynamic labor strategy and warehouse layout optimization to reduce manpower costs "
                   "and maximize technician throughput.",
        "tags":    ["ops","supply_chain","process_design"],
        "metrics": [],
    },
    "wt_jit": {
        "role":    "ward_tires",
        "text":    "Built JIT vendor replenishment model; streamlined goods movement between supplier and distribution "
                   "locations, reducing carrying costs through tighter demand-supply synchronization.",
        "tags":    ["supply_chain","ops","procurement"],
        "metrics": [],
    },
    "wt_resale": {
        "role":    "ward_tires",
        "text":    "Managed used/recycled tire resale program achieving 15–80% margins; built operational playbooks "
                   "and pricing systems adopted across multiple locations.",
        "tags":    ["ops","strategy","bizdev"],
        "metrics": ["15–80%"],
    },
    "wt_seasonal": {
        "role":    "ward_tires",
        "text":    "Developed seasonal product mix planning with supplier R&D, translating demand signals into "
                   "procurement and fulfillment adjustments that improved net margin by 3%.",
        "tags":    ["supply_chain","ops","strategy"],
        "metrics": ["3%"],
    },
    "wt_vendor": {
        "role":    "ward_tires",
        "text":    "Built vendor development strategy introducing a JIT replenishment model, streamlining goods "
                   "movement between supplier and distribution locations and reducing carrying costs.",
        "tags":    ["supply_chain","procurement","ops"],
        "metrics": [],
    },

    # ── MSU BURGESS INSTITUTE ─────────────────────────────────────────────────
    "msu_benchmarking": {
        "role":    "msu_ga",
        "text":    "Conduct competitive benchmarking and market diligence for early-stage ventures; synthesize "
                   "findings into structured recommendations for faculty and program leadership.",
        "tags":    ["consulting","strategy","program","analytics"],
        "metrics": [],
    },
    "msu_program_ops": {
        "role":    "msu_ga",
        "text":    "Support program operations and stakeholder communications for the Burgess Institute, connecting "
                   "students with practitioners and facilitating industry-facing development events.",
        "tags":    ["program","ops","comms","hr"],
        "metrics": [],
    },

    # ── FIVERR ────────────────────────────────────────────────────────────────
    "fv_lifecycle": {
        "role":    "fiverr",
        "text":    "Mapped end-to-end customer lifecycle journeys for SaaS clients; identified 4 critical drop-off "
                   "points and implemented workflow improvements reducing churn by 18% within six months.",
        "tags":    ["analytics","consulting","strategy","marketing"],
        "metrics": ["4", "18%"],
    },
    "fv_email": {
        "role":    "fiverr",
        "text":    "Led targeted email automation campaign improving subscription conversion 20%; managed SEO & SEM "
                   "increasing media engagement 25–30%.",
        "tags":    ["marketing","analytics","bizdev"],
        "metrics": ["20%", "25–30%"],
    },
    "fv_churn": {
        "role":    "fiverr",
        "text":    "Diagnosed customer churn drivers through qualitative interviews and quantitative funnel analysis; "
                   "implemented 4 targeted workflow fixes reducing churn 18% within 6 months.",
        "tags":    ["analytics","consulting","strategy"],
        "metrics": ["4", "18%"],
    },
}

# ── ROLE METADATA (for builder) ───────────────────────────────────────────────

ROLES = {
    "six_flags": {
        "company":  "Six Flags Entertainment Corporation",
        "location": "Sandusky, OH",
        "title":    "MBA Intern \u2013 Enterprise Risk & Compliance",
        "dates":    "05/2025\u201311/2025",
    },
    "ward_tires": {
        "company":  "Ward Tires",
        "location": "Calgary, AB",
        "title":    "Business Account Manager",
        "dates":    "07/2021\u201308/2024",
    },
    "msu_ga": {
        "company":  "Michigan State University \u2014 Burgess Institute for Entrepreneurship",
        "location": "East Lansing, MI",
        "title":    "Graduate Assistant",
        "dates":    "08/2024\u2013Present",
    },
    "fiverr": {
        "company":  "Fiverr",
        "location": "Toronto, ON",
        "title":    "Marketing Consultant",
        "dates":    "08/2020\u201306/2021",
    },
}
