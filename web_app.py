"""
web_app.py — Full Career-Ops Web Interface
==========================================
Tabs: Dashboard · Evaluate · Tracker · Reports · Pipeline · Scanner
"""

import os, re, json, subprocess, threading, webbrowser
from datetime import datetime
from pathlib import Path
from flask import Flask, request, jsonify, send_file, render_template_string, session, redirect, Response, stream_with_context

from tailor import scrape_jd, tailor_for_jd
from resume_builder import build_resume

# ── Config ────────────────────────────────────────────────────────────────────
app        = Flask(__name__)
app.secret_key = os.environ.get("SECRET_KEY", "punch-career-ops-2026")
APP_PIN    = os.environ.get("APP_PIN", "")
BASE       = Path(__file__).parent
OUTPUT_DIR = BASE / "output"
OUTPUT_DIR.mkdir(exist_ok=True)

# ── Auth ──────────────────────────────────────────────────────────────────────
def pin_required():
    return APP_PIN and session.get("authed") != APP_PIN

def gate():
    if pin_required():
        return redirect("/pin")

# ── Data helpers ──────────────────────────────────────────────────────────────
def read_file(rel):
    p = BASE / rel
    return p.read_text(encoding="utf-8") if p.exists() else ""

def parse_tracker():
    rows = []
    for line in read_file("data/applications.md").splitlines():
        if not line.startswith("|") or line.startswith("| #") or line.startswith("|---"):
            continue
        cols = [c.strip() for c in line.strip("|").split("|")]
        if len(cols) >= 8:
            rows.append({
                "num": cols[0], "date": cols[1], "company": cols[2],
                "role": cols[3], "score": cols[4], "status": cols[5],
                "pdf": cols[6], "report": cols[7],
                "notes": cols[8] if len(cols) > 8 else ""
            })
    return rows

def parse_pipeline():
    urls = []
    for line in read_file("data/pipeline.md").splitlines():
        line = line.strip()
        if line.startswith("- [ ]"):
            parts = line[5:].strip().split("|")
            urls.append({
                "url": parts[0].strip(),
                "company": parts[1].strip() if len(parts) > 1 else "",
                "title": parts[2].strip() if len(parts) > 2 else ""
            })
    return urls

def list_reports():
    reports = []
    d = BASE / "reports"
    if d.exists():
        for f in sorted(d.glob("*.md"), reverse=True)[:50]:
            reports.append({"file": f.name, "name": f.stem})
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
    avg = round(sum(scores)/len(scores), 1) if scores else 0
    return {"total": total, "statuses": statuses, "avg_score": avg, "recent": rows[:5]}

# ── PIN gate ──────────────────────────────────────────────────────────────────
PIN_HTML = """<!DOCTYPE html><html><head><meta charset="UTF-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Career-Ops · Login</title>
<style>
*{box-sizing:border-box;margin:0;padding:0}
body{font-family:system-ui,sans-serif;background:#0f172a;display:flex;align-items:center;justify-content:center;min-height:100vh}
.box{background:#1e293b;border-radius:16px;padding:48px 44px;text-align:center;max-width:360px;width:90%;border:1px solid #334155}
h1{color:#f1f5f9;font-size:1.6rem;margin-bottom:8px}p{color:#94a3b8;margin-bottom:28px}
input{width:100%;padding:14px;font-size:1.4rem;text-align:center;letter-spacing:8px;background:#0f172a;border:1px solid #475569;border-radius:8px;color:#f1f5f9;outline:none;font-family:monospace}
input:focus{border-color:#6366f1}
button{margin-top:16px;width:100%;padding:14px;font-size:1rem;font-weight:600;background:#6366f1;color:white;border:none;border-radius:8px;cursor:pointer}
button:hover{background:#4f46e5}.err{color:#f87171;margin-top:12px;font-size:.9rem}
</style></head><body><div class="box">
<h1>🚀 Career-Ops</h1><p>Enter your access PIN</p>
<form method="post">
  <input type="password" name="pin" maxlength="8" autofocus placeholder="••••">
  <button>Unlock</button>
  {% if error %}<p class="err">Wrong PIN — try again</p>{% endif %}
</form></div></body></html>"""

@app.route("/pin", methods=["GET","POST"])
def pin():
    error = False
    if request.method == "POST":
        if request.form.get("pin") == APP_PIN:
            session["authed"] = APP_PIN
            return redirect("/")
        error = True
    return render_template_string(PIN_HTML, error=error)

# ── Main shell ────────────────────────────────────────────────────────────────
SHELL = """<!DOCTYPE html><html lang="en"><head>
<meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Career-Ops · Punch Kokkalemada</title>
<style>
*{box-sizing:border-box;margin:0;padding:0}
:root{--bg:#0f172a;--surface:#1e293b;--border:#334155;--text:#f1f5f9;--muted:#94a3b8;--accent:#6366f1;--green:#22c55e;--red:#ef4444;--yellow:#eab308}
body{font-family:system-ui,sans-serif;background:var(--bg);color:var(--text);display:flex;height:100vh;overflow:hidden}

/* Sidebar */
.sidebar{width:220px;background:var(--surface);border-right:1px solid var(--border);display:flex;flex-direction:column;flex-shrink:0}
.logo{padding:20px 16px;font-weight:700;font-size:1rem;color:var(--text);border-bottom:1px solid var(--border);display:flex;align-items:center;gap:8px}
.logo span{color:var(--accent)}
nav{flex:1;padding:12px 8px}
.nav-btn{display:flex;align-items:center;gap:10px;width:100%;padding:10px 12px;border:none;background:none;color:var(--muted);font-size:.9rem;border-radius:8px;cursor:pointer;text-align:left;transition:all .15s}
.nav-btn:hover{background:#ffffff10;color:var(--text)}
.nav-btn.active{background:var(--accent);color:white}
.nav-btn .icon{font-size:1.1rem;width:20px}

/* Main area */
.main{flex:1;display:flex;flex-direction:column;overflow:hidden}
.topbar{padding:16px 24px;border-bottom:1px solid var(--border);display:flex;align-items:center;justify-content:space-between;background:var(--surface)}
.topbar h2{font-size:1.1rem;font-weight:600}
.badge{padding:4px 10px;border-radius:20px;font-size:.75rem;font-weight:600}
.badge-green{background:#14532d;color:var(--green)}
.content{flex:1;overflow-y:auto;padding:24px}

/* Cards */
.cards{display:grid;grid-template-columns:repeat(auto-fill,minmax(180px,1fr));gap:16px;margin-bottom:24px}
.card{background:var(--surface);border:1px solid var(--border);border-radius:12px;padding:20px}
.card .num{font-size:2rem;font-weight:700;color:var(--accent)}
.card .label{font-size:.8rem;color:var(--muted);margin-top:4px}

/* Table */
.tbl-wrap{overflow-x:auto}
table{width:100%;border-collapse:collapse;font-size:.85rem}
th{text-align:left;padding:10px 12px;color:var(--muted);border-bottom:1px solid var(--border);font-weight:500;white-space:nowrap}
td{padding:10px 12px;border-bottom:1px solid var(--border)20;vertical-align:top}
tr:hover td{background:#ffffff05}
.pill{display:inline-block;padding:2px 8px;border-radius:20px;font-size:.75rem;font-weight:600}
.pill-eval{background:#1e3a5f;color:#60a5fa}
.pill-applied{background:#14532d;color:#4ade80}
.pill-skip{background:#3f1212;color:#f87171}
.pill-default{background:#1e293b;color:var(--muted)}

/* Input areas */
.input-card{background:var(--surface);border:1px solid var(--border);border-radius:12px;padding:24px;margin-bottom:16px}
.input-card label{display:block;font-size:.85rem;color:var(--muted);margin-bottom:8px;font-weight:500}
input[type=text],input[type=url],textarea,select{width:100%;padding:12px 14px;background:#0f172a;border:1px solid var(--border);border-radius:8px;color:var(--text);font-size:.9rem;font-family:inherit;outline:none;transition:border-color .2s;resize:vertical}
input:focus,textarea:focus{border-color:var(--accent)}

/* Buttons */
.btn{padding:10px 20px;border:none;border-radius:8px;font-size:.9rem;font-weight:600;cursor:pointer;transition:all .15s;font-family:inherit}
.btn-primary{background:var(--accent);color:white}
.btn-primary:hover{background:#4f46e5}
.btn-primary:disabled{background:#334155;color:var(--muted);cursor:not-allowed}
.btn-sm{padding:6px 12px;font-size:.8rem}
.btn-red{background:#7f1d1d;color:#fca5a5}
.btn-green{background:#14532d;color:#86efac}

/* Output stream */
.stream-box{background:#020817;border:1px solid var(--border);border-radius:8px;padding:16px;font-family:monospace;font-size:.8rem;white-space:pre-wrap;max-height:480px;overflow-y:auto;color:#e2e8f0;line-height:1.6}

/* Tabs within page */
.tabs{display:flex;gap:8px;margin-bottom:20px}
.tab{padding:8px 16px;border:1px solid var(--border);border-radius:8px;background:none;color:var(--muted);cursor:pointer;font-size:.85rem;font-family:inherit}
.tab.active{background:var(--accent);color:white;border-color:var(--accent)}

/* Status dots */
.dot{width:8px;height:8px;border-radius:50%;display:inline-block;margin-right:6px}
.dot-green{background:var(--green)}.dot-red{background:var(--red)}.dot-yellow{background:var(--yellow)}

/* Report view */
.report-body{background:#020817;border:1px solid var(--border);border-radius:8px;padding:24px;font-size:.85rem;line-height:1.8;max-height:600px;overflow-y:auto}
.report-body h1,.report-body h2,.report-body h3{color:#a5b4fc;margin:16px 0 8px}
.report-body table{margin:12px 0}
.report-body td,.report-body th{border:1px solid var(--border);padding:6px 10px}

/* Downloads */
.dl-row{display:flex;gap:12px;margin-top:16px;flex-wrap:wrap}
.dl-btn{padding:12px 20px;border-radius:8px;font-weight:700;font-size:.9rem;text-decoration:none;display:inline-block;cursor:pointer;border:none;font-family:inherit}
.dl-pdf{background:var(--red);color:white}
.dl-docx{background:#1d4ed8;color:white}

/* Progress steps */
.steps{list-style:none;margin-top:12px}
.steps li{padding:3px 0;font-size:.85rem;color:var(--muted)}
.steps li.done{color:var(--green)}
.steps li.active{color:var(--accent)}

/* Spinner */
@keyframes spin{to{transform:rotate(360deg)}}
.spin{display:inline-block;width:14px;height:14px;border:2px solid var(--border);border-top-color:var(--accent);border-radius:50%;animation:spin .7s linear infinite;vertical-align:middle;margin-right:6px}

/* Scrollbar */
::-webkit-scrollbar{width:6px;height:6px}
::-webkit-scrollbar-track{background:transparent}
::-webkit-scrollbar-thumb{background:var(--border);border-radius:3px}

@media(max-width:640px){
  .sidebar{width:52px}.sidebar .nav-btn span{display:none}.logo span:last-child{display:none}
  .content{padding:12px}
}
</style>
</head>
<body>

<!-- Sidebar -->
<aside class="sidebar">
  <div class="logo">🚀 <span>Career-Ops</span></div>
  <nav>
    <button class="nav-btn" id="nav-dashboard" onclick="showTab('dashboard')">
      <span class="icon">🏠</span><span>Dashboard</span>
    </button>
    <button class="nav-btn" id="nav-evaluate" onclick="showTab('evaluate')">
      <span class="icon">⚡</span><span>Evaluate JD</span>
    </button>
    <button class="nav-btn" id="nav-resume" onclick="showTab('resume')">
      <span class="icon">📄</span><span>Resume Builder</span>
    </button>
    <button class="nav-btn" id="nav-tracker" onclick="showTab('tracker')">
      <span class="icon">📊</span><span>Tracker</span>
    </button>
    <button class="nav-btn" id="nav-reports" onclick="showTab('reports')">
      <span class="icon">📁</span><span>Reports</span>
    </button>
    <button class="nav-btn" id="nav-pipeline" onclick="showTab('pipeline')">
      <span class="icon">📥</span><span>Pipeline</span>
    </button>
    <button class="nav-btn" id="nav-scanner" onclick="showTab('scanner')">
      <span class="icon">🔍</span><span>Scanner</span>
    </button>
  </nav>
</aside>

<!-- Main -->
<div class="main">
  <div class="topbar">
    <h2 id="page-title">Dashboard</h2>
    <span class="badge badge-green">● Live</span>
  </div>
  <div class="content" id="content">Loading…</div>
</div>

<script>
const TABS = ['dashboard','evaluate','resume','tracker','reports','pipeline','scanner'];
let activeTab = '';

function showTab(tab) {
  activeTab = tab;
  TABS.forEach(t => document.getElementById('nav-'+t).classList.toggle('active', t===tab));
  document.getElementById('page-title').textContent = {
    dashboard:'Dashboard', evaluate:'Evaluate Job Description',
    resume:'Resume Builder', tracker:'Application Tracker',
    reports:'Evaluation Reports', pipeline:'Pipeline Inbox', scanner:'Portal Scanner'
  }[tab];
  loadTab(tab);
}

async function loadTab(tab) {
  document.getElementById('content').innerHTML = '<div style="color:var(--muted);padding:40px;text-align:center"><span class="spin"></span> Loading…</div>';
  try {
    const r = await fetch('/tab/'+tab);
    document.getElementById('content').innerHTML = await r.text();
  } catch(e) {
    document.getElementById('content').innerHTML = '<p style="color:var(--red);padding:20px">Error loading tab.</p>';
  }
}

// ── Evaluate ──
function startEval() {
  const url   = document.getElementById('ev-url')?.value.trim();
  const text  = document.getElementById('ev-text')?.value.trim();
  const mode  = document.getElementById('ev-mode')?.value || 'evaluate';
  const input = url || text;
  if (!input) { alert('Paste a job URL or description first.'); return; }

  document.getElementById('ev-btn').disabled = true;
  document.getElementById('ev-output').style.display = 'block';
  const box = document.getElementById('ev-stream');
  box.textContent = '';
  document.getElementById('ev-downloads').style.display = 'none';

  const es = new EventSource('/stream/evaluate?url='+encodeURIComponent(url||'')+'&text='+encodeURIComponent(text||'')+'&mode='+mode);
  es.onmessage = e => {
    const d = JSON.parse(e.data);
    if (d.type === 'chunk')  { box.textContent += d.text; box.scrollTop = box.scrollHeight; }
    if (d.type === 'pdf')    {
      document.getElementById('ev-downloads').style.display = 'flex';
      document.getElementById('ev-dl-pdf').href  = '/download?file='+encodeURIComponent(d.pdf);
      document.getElementById('ev-dl-docx').href = '/download?file='+encodeURIComponent(d.docx);
      document.getElementById('ev-btn').disabled = false;
    }
    if (d.type === 'done')   { document.getElementById('ev-btn').disabled = false; es.close(); }
    if (d.type === 'error')  { box.textContent += '\n\nERROR: '+d.msg; document.getElementById('ev-btn').disabled = false; es.close(); }
  };
  es.onerror = () => { box.textContent += '\n\n[Connection lost]'; document.getElementById('ev-btn').disabled = false; es.close(); };
}

// ── Resume only ──
async function buildResume() {
  const url  = document.getElementById('rb-url')?.value.trim();
  const text = document.getElementById('rb-text')?.value.trim();
  if (!url && !text) { alert('Paste a job URL or description first.'); return; }
  const btn = document.getElementById('rb-btn');
  btn.disabled = true;
  document.getElementById('rb-status').style.display = 'block';
  document.getElementById('rb-status').textContent = '⏳ Building resume…';
  document.getElementById('rb-downloads').style.display = 'none';
  try {
    const r = await fetch('/generate', {
      method:'POST', headers:{'Content-Type':'application/json'},
      body: JSON.stringify({url, jd_text: text})
    });
    const d = await r.json();
    if (d.error) { document.getElementById('rb-status').textContent = '❌ '+d.error; }
    else {
      document.getElementById('rb-status').textContent = '✅ Resume ready for '+d.company;
      document.getElementById('rb-downloads').style.display = 'flex';
      document.getElementById('rb-dl-pdf').href  = '/download?file='+encodeURIComponent(d.pdf_file);
      document.getElementById('rb-dl-docx').href = '/download?file='+encodeURIComponent(d.docx_file);
    }
  } catch(e) { document.getElementById('rb-status').textContent = '❌ Request failed'; }
  btn.disabled = false;
}

// ── Pipeline ──
async function addPipeline() {
  const url = document.getElementById('pl-url').value.trim();
  if (!url) return;
  const r = await fetch('/pipeline/add', {method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({url})});
  const d = await r.json();
  if (d.ok) { document.getElementById('pl-url').value=''; loadTab('pipeline'); }
}

// ── Scanner ──
async function runScan() {
  const btn = document.getElementById('scan-btn');
  btn.disabled = true;
  const out = document.getElementById('scan-out');
  out.textContent = '⏳ Running scanner…\n';
  try {
    const r = await fetch('/scanner/run', {method:'POST'});
    const d = await r.json();
    out.textContent = d.output || d.error || 'Done.';
  } catch(e) { out.textContent = 'Error: '+e.message; }
  btn.disabled = false;
}

// ── Reports ──
async function loadReport(file) {
  document.getElementById('report-view').innerHTML = '<span class="spin"></span> Loading…';
  const r = await fetch('/reports/read?file='+encodeURIComponent(file));
  const d = await r.json();
  document.getElementById('report-view').innerHTML = d.html || '<p style="color:var(--red)">Not found</p>';
}

// Tab input switching
function switchInput(tab, id) {
  ['url','text'].forEach(t => {
    document.getElementById(tab+'-panel-'+t)?.classList.toggle('active', t===id);
  });
  document.querySelectorAll('#'+tab+'-tabs .tab').forEach((b,i) => b.classList.toggle('active', i===(id==='url'?0:1)));
}

// Start on dashboard
showTab('dashboard');
</script>
</body></html>"""

# ── Tab renderers ─────────────────────────────────────────────────────────────

@app.route("/tab/dashboard")
def tab_dashboard():
    if g := gate(): return g
    s = tracker_stats()
    status_pills = ""
    for st, cnt in sorted(s["statuses"].items(), key=lambda x: -x[1]):
        status_pills += f'<span class="pill pill-default" style="margin:2px">{st}: {cnt}</span> '
    recent_rows = ""
    for r in s["recent"]:
        recent_rows += f"""<tr>
          <td style="color:var(--muted)">{r['num']}</td>
          <td>{r['company']}</td>
          <td style="color:var(--muted);font-size:.8rem">{r['role'][:45]}</td>
          <td><span class="pill {'pill-eval' if 'Eval' in r['status'] else 'pill-applied' if 'Applied' in r['status'] else 'pill-skip' if 'SKIP' in r['status'] else 'pill-default'}">{r['status']}</span></td>
          <td style="color:var(--accent)">{r['score']}</td>
        </tr>"""
    return f"""
    <div class="cards">
      <div class="card"><div class="num">{s['total']}</div><div class="label">Total Applications</div></div>
      <div class="card"><div class="num">{s['avg_score']}</div><div class="label">Avg Score /5</div></div>
      <div class="card"><div class="num">{s['statuses'].get('Evaluated',0)}</div><div class="label">Evaluated</div></div>
      <div class="card"><div class="num">{s['statuses'].get('Applied',0)}</div><div class="label">Applied</div></div>
    </div>
    <div class="input-card" style="margin-bottom:16px">
      <div style="margin-bottom:12px;font-size:.85rem;color:var(--muted)">Status breakdown</div>
      {status_pills}
    </div>
    <div class="input-card">
      <div style="margin-bottom:12px;font-size:.85rem;color:var(--muted)">Recent applications</div>
      <div class="tbl-wrap"><table>
        <thead><tr><th>#</th><th>Company</th><th>Role</th><th>Status</th><th>Score</th></tr></thead>
        <tbody>{recent_rows}</tbody>
      </table></div>
    </div>"""


@app.route("/tab/evaluate")
def tab_evaluate():
    if g := gate(): return g
    return """
    <div class="input-card">
      <div style="display:flex;align-items:center;justify-content:space-between;margin-bottom:16px">
        <div style="font-weight:600">Job Description Input</div>
        <select id="ev-mode" style="width:auto;padding:6px 10px;font-size:.8rem">
          <option value="evaluate">Full Evaluation (A-F) + Resume</option>
          <option value="evaluate_only">Evaluation only (no PDF)</option>
        </select>
      </div>
      <div class="tabs" id="evaluate-tabs">
        <button class="tab active" onclick="switchInput('ev','url')">🔗 Job URL</button>
        <button class="tab" onclick="switchInput('ev','text')">📋 Paste Text</button>
      </div>
      <div id="ev-panel-url" class="active">
        <label>Job posting URL</label>
        <input type="url" id="ev-url" placeholder="https://careers.company.com/jobs/...">
      </div>
      <div id="ev-panel-text" style="display:none">
        <label>Paste full job description</label>
        <textarea id="ev-text" rows="8" placeholder="Paste the complete job description here..."></textarea>
      </div>
      <button class="btn btn-primary" id="ev-btn" onclick="startEval()" style="margin-top:16px;width:100%;padding:14px">
        ⚡ Run Full Pipeline
      </button>
    </div>
    <div id="ev-output" style="display:none">
      <div class="input-card">
        <div style="font-size:.8rem;color:var(--muted);margin-bottom:8px">Live output</div>
        <div class="stream-box" id="ev-stream"></div>
        <div class="dl-row" id="ev-downloads" style="display:none">
          <a class="dl-btn dl-pdf"  id="ev-dl-pdf"  download>⬇ Download PDF</a>
          <a class="dl-btn dl-docx" id="ev-dl-docx" download>⬇ Download Word (.docx)</a>
        </div>
      </div>
    </div>
    <style>
    #ev-panel-url.active,#ev-panel-text.active{display:block}
    #ev-panel-url:not(.active),#ev-panel-text:not(.active){display:none}
    </style>"""


@app.route("/tab/resume")
def tab_resume():
    if g := gate(): return g
    return """
    <div class="input-card">
      <div style="font-weight:600;margin-bottom:16px">Generate Tailored Resume</div>
      <div class="tabs" id="resume-tabs">
        <button class="tab active" onclick="switchInput('rb','url')">🔗 Job URL</button>
        <button class="tab" onclick="switchInput('rb','text')">📋 Paste Text</button>
      </div>
      <div id="rb-panel-url" class="active">
        <label>Job posting URL</label>
        <input type="url" id="rb-url" placeholder="https://careers.company.com/jobs/...">
      </div>
      <div id="rb-panel-text" style="display:none">
        <label>Paste full job description</label>
        <textarea id="rb-text" rows="8" placeholder="Paste the complete job description here..."></textarea>
      </div>
      <button class="btn btn-primary" id="rb-btn" onclick="buildResume()" style="margin-top:16px;width:100%;padding:14px">
        📄 Build Resume
      </button>
    </div>
    <div id="rb-status" style="display:none;padding:12px;background:var(--surface);border:1px solid var(--border);border-radius:8px;font-size:.9rem;margin-bottom:12px"></div>
    <div class="dl-row" id="rb-downloads" style="display:none">
      <a class="dl-btn dl-pdf"  id="rb-dl-pdf"  download>⬇ Download PDF</a>
      <a class="dl-btn dl-docx" id="rb-dl-docx" download>⬇ Download Word (.docx)</a>
    </div>
    <style>
    #rb-panel-url.active,#rb-panel-text.active{display:block}
    #rb-panel-url:not(.active),#rb-panel-text:not(.active){display:none}
    </style>"""


@app.route("/tab/tracker")
def tab_tracker():
    if g := gate(): return g
    rows = parse_tracker()
    trs = ""
    for r in rows:
        sc = r['score']
        score_color = "var(--green)" if "4" in sc[:2] or "5" in sc[:2] else "var(--yellow)" if "3" in sc[:2] else "var(--red)"
        st = r['status']
        pill_cls = 'pill-eval' if 'Eval' in st else 'pill-applied' if 'Applied' in st else 'pill-skip' if 'SKIP' in st else 'pill-default'
        rpt = r['report']
        rpt_file = re.search(r'\(([^)]+)\)', rpt)
        rpt_link = f'<button class="btn btn-sm" onclick="loadTab(\'reports\');setTimeout(()=>loadReport(\'{rpt_file.group(1)}\'),400)" style="padding:3px 8px;font-size:.75rem">View</button>' if rpt_file else ''
        trs += f"""<tr>
          <td style="color:var(--muted)">{r['num']}</td>
          <td style="font-size:.8rem;color:var(--muted)">{r['date']}</td>
          <td style="font-weight:500">{r['company']}</td>
          <td style="font-size:.8rem;color:var(--muted)">{r['role'][:40]}</td>
          <td><span class="pill {pill_cls}">{st}</span></td>
          <td style="color:{score_color};font-weight:600">{sc}</td>
          <td>{rpt_link}</td>
        </tr>"""
    return f"""
    <div class="tbl-wrap"><table>
      <thead><tr><th>#</th><th>Date</th><th>Company</th><th>Role</th><th>Status</th><th>Score</th><th></th></tr></thead>
      <tbody>{trs if trs else '<tr><td colspan="7" style="color:var(--muted);text-align:center;padding:40px">No applications yet</td></tr>'}</tbody>
    </table></div>"""


@app.route("/tab/reports")
def tab_reports():
    if g := gate(): return g
    reports = list_reports()
    btns = ""
    for rep in reports:
        btns += f'<button onclick="loadReport(\'{rep["file"]}\')" style="display:block;width:100%;text-align:left;padding:10px 14px;background:none;border:none;border-bottom:1px solid var(--border);color:var(--muted);cursor:pointer;font-size:.82rem;font-family:inherit" onmouseover="this.style.background=\'#ffffff08\'" onmouseout="this.style.background=\'none\'">{rep["name"]}</button>'
    return f"""
    <div style="display:grid;grid-template-columns:280px 1fr;gap:16px;height:calc(100vh - 130px)">
      <div style="background:var(--surface);border:1px solid var(--border);border-radius:12px;overflow-y:auto">
        <div style="padding:12px 14px;font-size:.8rem;color:var(--muted);border-bottom:1px solid var(--border)">
          {len(reports)} reports
        </div>
        {btns if btns else '<p style="padding:20px;color:var(--muted);font-size:.85rem">No reports yet</p>'}
      </div>
      <div>
        <div class="report-body" id="report-view" style="height:100%">
          <p style="color:var(--muted)">← Select a report to read</p>
        </div>
      </div>
    </div>"""


@app.route("/tab/pipeline")
def tab_pipeline():
    if g := gate(): return g
    urls = parse_pipeline()
    rows = ""
    for u in urls:
        rows += f"""<tr>
          <td style="font-size:.8rem;color:#60a5fa;word-break:break-all">{u['url']}</td>
          <td style="color:var(--muted);font-size:.8rem">{u['company']}</td>
          <td style="color:var(--muted);font-size:.8rem">{u['title']}</td>
          <td><button class="btn btn-sm btn-primary" onclick="evalFromPipeline('{u['url']}')">Evaluate</button></td>
        </tr>"""
    return f"""
    <div class="input-card" style="margin-bottom:16px">
      <label>Add job URL to pipeline</label>
      <div style="display:flex;gap:8px">
        <input type="url" id="pl-url" placeholder="https://careers.company.com/jobs/...">
        <button class="btn btn-primary" onclick="addPipeline()" style="white-space:nowrap">Add URL</button>
      </div>
    </div>
    <div class="tbl-wrap"><table>
      <thead><tr><th>URL</th><th>Company</th><th>Title</th><th></th></tr></thead>
      <tbody>{rows if rows else '<tr><td colspan="4" style="color:var(--muted);text-align:center;padding:40px">Pipeline is empty — add job URLs above</td></tr>'}</tbody>
    </table></div>
    <script>
    function evalFromPipeline(url) {{
      document.getElementById('ev-url') && (document.getElementById('ev-url').value = url);
      showTab('evaluate');
      setTimeout(startEval, 300);
    }}
    </script>"""


@app.route("/tab/scanner")
def tab_scanner():
    if g := gate(): return g
    return """
    <div class="input-card" style="margin-bottom:16px">
      <div style="font-weight:600;margin-bottom:8px">Portal Scanner</div>
      <p style="font-size:.85rem;color:var(--muted);margin-bottom:16px;line-height:1.6">
        Scans 45+ configured companies (Greenhouse, Ashby, Lever) for new openings
        matching your target roles. New jobs are added to the Pipeline inbox.
        <br><br>
        <span style="color:var(--yellow)">⚠ Playwright required — works when running locally on your machine.</span>
      </p>
      <button class="btn btn-primary" id="scan-btn" onclick="runScan()">🔍 Run Scanner Now</button>
    </div>
    <div class="input-card">
      <div style="font-size:.8rem;color:var(--muted);margin-bottom:8px">Output</div>
      <div class="stream-box" id="scan-out" style="min-height:120px">Click "Run Scanner" to start…</div>
    </div>"""

# ── Streaming evaluate ────────────────────────────────────────────────────────

@app.route("/stream/evaluate")
def stream_evaluate():
    if pin_required():
        return Response("data: {\"type\":\"error\",\"msg\":\"Not authorised\"}\n\n", mimetype="text/event-stream")

    url      = request.args.get("url", "").strip()
    text     = request.args.get("text", "").strip()
    mode     = request.args.get("mode", "evaluate")
    api_key  = os.environ.get("ANTHROPIC_API_KEY", "")

    def _sse(payload):
        return "data: " + json.dumps(payload) + "\n\n"

    def generate():
        try:
            # 1. Get JD text
            jd = text
            if url and not jd:
                yield _sse({"type": "chunk", "text": "Fetching job description…\n"})
                jd = scrape_jd(url)
                if not jd:
                    yield _sse({"type": "error", "msg": "Could not scrape URL — try pasting the text instead"})
                    return

            # 2. Evaluate via Claude API
            if api_key:
                import anthropic as ac
                cv        = read_file("cv.md")
                shared    = read_file("modes/_shared.md")
                oferta    = read_file("modes/oferta.md")
                profile   = read_file("modes/_profile.md")

                system = (
                    "You are a career advisor evaluating job fit for Prapanch (Punch) Kokkalemada.\n\n"
                    + shared + "\n\n" + profile
                    + "\n\nCandidate CV:\n" + cv
                    + "\n\nEvaluation instructions:\n" + oferta
                )
                user_msg = "Evaluate this job posting and provide the full A-G evaluation in English:\n\n" + jd

                client = ac.Anthropic(api_key=api_key)
                with client.messages.stream(
                    model="claude-haiku-4-5-20251001",
                    max_tokens=4096,
                    system=system,
                    messages=[{"role": "user", "content": user_msg}]
                ) as stream:
                    for chunk in stream.text_stream:
                        yield _sse({"type": "chunk", "text": chunk})
            else:
                yield _sse({"type": "chunk", "text": "No ANTHROPIC_API_KEY set — skipping evaluation, generating resume only…\n"})

            # 3. Generate resume (unless evaluate_only)
            if mode != "evaluate_only":
                yield _sse({"type": "chunk", "text": "\n\n---\nGenerating tailored resume…\n"})
                content   = tailor_for_jd(url=url, jd_text=jd)
                slug      = re.sub(r"[^a-z0-9]+", "-", (url.rstrip("/").split("/")[-1] or "resume").lower())[:30]
                date_str  = datetime.now().strftime("%Y-%m-%d")
                docx_path = str(OUTPUT_DIR / ("resume-" + slug + "-" + date_str + ".docx"))
                hosted    = os.environ.get("RENDER") is not None
                pdf_path  = build_resume(content, docx_path=docx_path, pdf=not hosted)
                pdf_name  = Path(pdf_path).name if pdf_path else None
                yield _sse({"type": "pdf", "pdf": pdf_name, "docx": Path(docx_path).name})

            yield _sse({"type": "done"})

        except Exception as e:
            import traceback; traceback.print_exc()
            yield _sse({"type": "error", "msg": str(e)})

    return Response(stream_with_context(generate()), mimetype="text/event-stream",
                    headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

# ── Resume only ───────────────────────────────────────────────────────────────

@app.route("/generate", methods=["POST"])
def generate():
    if pin_required(): return jsonify(error="Not authorised"), 403
    data     = request.get_json(force=True)
    url      = data.get("url", "").strip()
    jd_text  = data.get("jd_text", "").strip()
    try:
        if url and not jd_text:
            jd_text = scrape_jd(url)
            if not jd_text:
                return jsonify(error="Could not read the job posting. Try pasting the text instead."), 400
        if not jd_text:
            return jsonify(error="No job description provided."), 400

        content  = tailor_for_jd(url=url, jd_text=jd_text)
        slug     = re.sub(r"[^a-z0-9]+", "-", (url.rstrip("/").split("/")[-1] or "resume").lower())[:30]
        date_str = datetime.now().strftime("%Y-%m-%d")
        docx_path = str(OUTPUT_DIR / f"resume-{slug}-{date_str}.docx")
        # PDF requires LibreOffice — skip on hosted deployments (DOCX only)
        hosted = os.environ.get("RENDER") is not None
        pdf_path  = build_resume(content, docx_path=docx_path, pdf=not hosted)

        # Try to guess company from JD
        company = "the company"
        m = re.search(r'(?:at|join)\s+([A-Z][A-Za-z &]{2,30}?)[\s,–\-]', jd_text[:600])
        if m: company = m.group(1).strip()
        if url:
            slug2 = url.rstrip("/").split("/")[-1].replace("-"," ").title()
            if slug2: company = slug2[:40]

        pdf_name = Path(pdf_path).name if pdf_path else None
        return jsonify(pdf_file=pdf_name, docx_file=Path(docx_path).name, company=company, role="")
    except Exception as e:
        import traceback; traceback.print_exc()
        return jsonify(error=str(e)), 500

# ── Pipeline add ──────────────────────────────────────────────────────────────

@app.route("/pipeline/add", methods=["POST"])
def pipeline_add():
    if pin_required(): return jsonify(error="Not authorised"), 403
    url = request.get_json(force=True).get("url","").strip()
    if not url: return jsonify(ok=False, error="No URL")
    p = BASE / "data" / "pipeline.md"
    content = p.read_text(encoding="utf-8") if p.exists() else "# Pipeline — Pending URLs\n\n"
    content += f"- [ ] {url}\n"
    p.write_text(content, encoding="utf-8")
    return jsonify(ok=True)

# ── Reports read ──────────────────────────────────────────────────────────────

@app.route("/reports/read")
def reports_read():
    if pin_required(): return jsonify(error="Not authorised"), 403
    file = request.args.get("file","")
    p = BASE / "reports" / Path(file).name
    if not p.exists(): return jsonify(html="<p>Not found</p>")
    md = p.read_text(encoding="utf-8")
    # Very basic markdown → HTML
    html = md
    html = re.sub(r'^# (.+)$',   r'<h1>\1</h1>', html, flags=re.M)
    html = re.sub(r'^## (.+)$',  r'<h2>\1</h2>', html, flags=re.M)
    html = re.sub(r'^### (.+)$', r'<h3>\1</h3>', html, flags=re.M)
    html = re.sub(r'\*\*(.+?)\*\*', r'<strong>\1</strong>', html)
    html = re.sub(r'\*(.+?)\*',     r'<em>\1</em>', html)
    html = re.sub(r'`(.+?)`',       r'<code>\1</code>', html)
    html = re.sub(r'\n\n', '<br><br>', html)
    return jsonify(html=f'<div class="report-body">{html}</div>')

# ── Scanner run ───────────────────────────────────────────────────────────────

@app.route("/scanner/run", methods=["POST"])
def scanner_run():
    if pin_required(): return jsonify(error="Not authorised"), 403
    try:
        r = subprocess.run(
            ["node", "scan.mjs"], cwd=str(BASE),
            capture_output=True, text=True, timeout=120
        )
        return jsonify(output=(r.stdout or "") + (r.stderr or ""))
    except subprocess.TimeoutExpired:
        return jsonify(output="Scan timed out after 2 minutes.")
    except Exception as e:
        return jsonify(error=str(e))

# ── Download ──────────────────────────────────────────────────────────────────

@app.route("/download")
def download():
    if pin_required(): return redirect("/pin")
    filename = request.args.get("file","")
    filepath = OUTPUT_DIR / Path(filename).name
    if not filepath.exists(): return "File not found", 404
    return send_file(str(filepath), as_attachment=True)

# ── Root ──────────────────────────────────────────────────────────────────────

@app.route("/")
def index():
    if g := gate(): return g
    return render_template_string(SHELL)

# ── Launch ────────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    port  = int(os.environ.get("PORT", 5050))
    local = os.environ.get("RENDER") is None
    if local:
        url = f"http://localhost:{port}"
        threading.Timer(1.5, lambda: webbrowser.open(url)).start()
        print(f"\n  Career-Ops Web -> {url}\n  Press Ctrl+C to stop.\n")
    app.run(host="0.0.0.0", port=port, debug=False)
