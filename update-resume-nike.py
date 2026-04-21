from docx import Document

# Load the template
doc = Document('resume-template.docx')

# Update contact line (paragraph 1) - single line
doc.paragraphs[1].text = 'East Lansing, MI • 517-893-2109 • kokkalem@msu.edu • linkedin.com/in/prapanchkokkalemada • punch-k.github.io/Portfolio/'

# Update Executive Summary (paragraph 5-6) - tighter version
doc.paragraphs[5].text = 'EXECUTIVE SUMMARY'
doc.paragraphs[6].text = 'STEM MBA candidate (MSU Broad, May 2026) with 5+ years designing development programs, cross-functional initiatives, and data-driven processes. Proven ability to synthesize insights into executive dashboards and sustainable systems. Passionate about people development through collaborative program management.'

# Update Skills (paragraphs 10-17) - 8 items
skills = [
    'Program & Project Management (Agile, Waterfall)',
    'Operational Process Design & Efficiency',
    'Data Synthesis: Qualitative & Quantitative',
    'Executive Dashboard Development & KPIs',
    'Cross-functional Stakeholder Management',
    'Communication Strategy & Storytelling',
    'Database Platforms (Excel, Power BI)',
    'People Development & Training Programs'
]
for i, skill in enumerate(skills):
    doc.paragraphs[10 + i].text = skill

# Six Flags - 2 bullets (compact)
doc.paragraphs[22].text = 'Operationalized compliance work streams across 42 units; designed dashboard reducing reporting time by 60% through automated workflows.'
doc.paragraphs[23].text = 'Executed program milestones with 3+ cross-functional teams; synthesized data into executive presentations for risk visibility.'

# Ward Tires - 3 bullets (compact)
doc.paragraphs[27].text = 'Led IBP across distribution network; synchronized demand, inventory, and supply to reduce transfers by 15%.'
doc.paragraphs[28].text = 'Designed S&OP improvements across 200+ SKUs; aligned sales, procurement, warehouse ops for 20% revenue increase.'
doc.paragraphs[29].text = 'Implemented labor strategy and warehouse optimization to reduce costs and maximize technician throughput.'
# Remove 4th Ward Tires bullet (para 30) - make it empty or merge
doc.paragraphs[30].text = 'Built JIT vendor replenishment model, streamlining goods movement and reducing carrying costs.'

# Fiverr - 2 bullets (compact)
doc.paragraphs[34].text = 'Mapped customer lifecycle journeys; identified 4 drop-off points and reduced churn by 18% in six months.'
doc.paragraphs[35].text = 'Designed email automation strategy improving conversion by 20%; SEO/SEM increased engagement 25-30%.'
# Remove 3rd Fiverr bullet
doc.paragraphs[36].text = ''

# Education - keep compact
doc.paragraphs[39].text = 'Michigan State University, Broad College of Business, MI, USA'
doc.paragraphs[40].text = 'Master of Business Administration (STEM Full-Time MBA) — Supply Chain & Marketing'

# Additional - include work auth
doc.paragraphs[45].text = 'President, Graduate Supply Chain Management Association (GSCMA); MBA Association Rep; Broad Consulting Club'
doc.paragraphs[46].text = 'Work Authorization: TN Visa, 3-year permit — No sponsorship required'
doc.paragraphs[47].text = ''  # Empty at end

# Save
doc.save('output/resume-nike-senior-specialist.docx')
print('Word doc saved: output/resume-nike-senior-specialist.docx')
