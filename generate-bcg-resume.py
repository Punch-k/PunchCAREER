"""
Generate BCG-tailored resume PDF for Prapanch (Punch) Kokkalemada
"""
import sys
sys.path.insert(0, '.')

from resume_builder import build_resume
from content.base import EDUCATION, ADDITIONAL

# BCG-tailored content
content = {
    "name": "Prapanch (Punch) Kokkalemada",
    "contact": "East Lansing, MI  •  517-893-2109  •  kokkalem@msu.edu  •  linkedin.com/in/prapanchkokkalemada  •  punch-k.github.io/Portfolio/",

    # Tailored for BCG Associate - emphasizes strategic thinking, analytical rigor, and execution
    "summary": (
        "STEM MBA candidate (MSU Broad, May 2026) and engineering graduate with 5+ years of experience "
        "in supply chain operations, S&OP planning, and integrated business planning across multi-location "
        "distribution environments. Proven ability to diagnose operating margin inefficiencies, redesign "
        "inventory and fulfillment processes, and deliver measurable business value through cross-functional "
        "collaboration. Combines entrepreneurial energy with a practical, data-driven approach to transform "
        "supply chain models and client experiences."
    ),

    # 8 skills tailored to BCG's Associate role - strategy, ops, analytics focus
    "skills": [
        "S&OP & Integrated Business Planning (IBP)",
        "Supply Chain Process & Operating Model Design",
        "Cross-functional Stakeholder Management",
        "Data Analysis & Visualization: Excel, Power BI",
        "Financial Modeling & Simulation",
        "Demand Forecasting & Inventory Optimization",
        "Vendor Development & Strategic Sourcing",
        "KPI Modeling & Bottom-Up Budget Planning",
    ],

    # Experience tailored for BCG - emphasize problem-solving, analytics, impact
    "experience": [
        {
            "company": "Six Flags Entertainment Corporation",
            "location": "Sandusky, OH",
            "title": "MBA Intern – Enterprise Risk & Compliance",
            "dates": "05/2025–11/2025",
            "bullets": [
                "Designed real-time performance dashboard reducing reporting time by 60% through "
                "automated data workflows, enabling faster operational decision-making across 42 business units.",
                "Coordinated end-to-end project lifecycle reviews with 3+ cross-functional teams to identify "
                "workflow gaps, validate sign-off controls, and optimize process performance under compliance constraints.",
                "Translated complex operational data into executive-ready insights, improving visibility into "
                "risk exposure and driving targeted process interventions across business units.",
            ],
        },
        {
            "company": "Ward Tires",
            "location": "Calgary, AB",
            "title": "Business Account Manager",
            "dates": "07/2021–08/2024",
            "bullets": [
                "Led IBP across Calgary distribution network — synchronizing demand forecasts, inventory positions, "
                "and inbound supply schedules to reduce inter-location stock transfers by 15% and cut logistics costs 10–15%.",
                "Designed S&OP process improvements across 200+ SKUs, aligning sales, procurement, and warehouse "
                "operations to eliminate planning gaps and generate a 20% increase in gross revenue.",
                "Built vendor development strategy introducing a just-in-time replenishment model, streamlining "
                "goods movement between supplier and distribution locations and reducing carrying costs.",
                "Managed used/recycled tire resale program achieving 15–80% margins through strategic sourcing, "
                "pricing, and inventory turnover optimization.",
            ],
        },
        {
            "company": "Michigan State University — Burgess Institute for Entrepreneurship",
            "location": "East Lansing, MI",
            "title": "Graduate Assistant",
            "dates": "08/2024–Present",
            "bullets": [
                "Conduct competitive benchmarking and market diligence for early-stage ventures; synthesize "
                "findings into structured recommendations for faculty and program leadership.",
                "Support program operations and stakeholder communications, connecting students with "
                "practitioners and facilitating industry-facing development events.",
            ],
        },
        {
            "company": "Fiverr",
            "location": "Toronto, ON",
            "title": "Marketing Consultant",
            "dates": "08/2020–06/2021",
            "bullets": [
                "Mapped end-to-end customer lifecycle journeys for SaaS clients, identifying 4 critical drop-off "
                "points and implementing workflow improvements that reduced churn by 18% within six months.",
                "Led targeted email automation campaign improving subscription conversion rate by 20%; managed "
                "SEO & SEM increasing media engagement by 25–30% using Google Analytics, Ahrefs, and SEMRush.",
            ],
        },
    ],

    "education": EDUCATION,

    "additional": [
        "President, Graduate Supply Chain Management Association (GSCMA); MBA Association (MBAA); "
        "Global Student Ambassador; Broad Consulting Club, Multicultural Club, Spartan Pride.",
        "Work Authorization: TN Visa, 3-year work permit — No sponsorship required.",
    ],
}

# Build the resume
pdf_path = build_resume(
    content,
    docx_path="output/bcg-associate-resume.docx",
    pdf=True
)

print(f"\n✅ BCG resume generated: {pdf_path}")
