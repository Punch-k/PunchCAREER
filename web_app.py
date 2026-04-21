"""
web_app.py
==========
Local Flask web interface for the resume pipeline.
Parents paste a JD URL or text → get tailored PDF + DOCX back.

Run:  python web_app.py
Then: open http://localhost:5050 in any browser
"""

import os
import re
import subprocess
import threading
import webbrowser
from datetime import datetime
from flask import Flask, request, jsonify, send_file, render_template_string, session, redirect

from tailor import scrape_jd, tailor_for_jd
from resume_builder import build_resume

app = Flask(__name__)
app.secret_key = os.environ.get("SECRET_KEY", "punch-resume-secret-2026")

APP_PIN = os.environ.get("APP_PIN", "")   # set in Render dashboard; empty = no PIN locally

OUTPUT_DIR = os.path.join(os.path.dirname(__file__), "output")
os.makedirs(OUTPUT_DIR, exist_ok=True)

# ── HTML page (self-contained) ────────────────────────────────────────────────

HTML = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>Punch's Resume Builder</title>
  <style>
    * { box-sizing: border-box; margin: 0; padding: 0; }

    body {
      font-family: Georgia, "Times New Roman", serif;
      background: #f0f4f8;
      color: #1a202c;
      min-height: 100vh;
      display: flex;
      flex-direction: column;
      align-items: center;
      padding: 40px 20px 60px;
    }

    /* ── Header ── */
    .header {
      text-align: center;
      margin-bottom: 40px;
    }
    .header h1 {
      font-size: 2.4rem;
      color: #2b4c7e;
      margin-bottom: 10px;
    }
    .header p {
      font-size: 1.2rem;
      color: #555;
      max-width: 560px;
      line-height: 1.6;
    }

    /* ── Card ── */
    .card {
      background: white;
      border-radius: 16px;
      box-shadow: 0 4px 24px rgba(0,0,0,0.10);
      padding: 40px 44px;
      width: 100%;
      max-width: 700px;
    }

    /* ── Tabs ── */
    .tabs {
      display: flex;
      gap: 12px;
      margin-bottom: 28px;
    }
    .tab-btn {
      flex: 1;
      padding: 14px;
      font-size: 1.1rem;
      border: 2px solid #d1d5db;
      border-radius: 10px;
      background: #f9fafb;
      cursor: pointer;
      font-family: inherit;
      color: #374151;
      transition: all 0.2s;
    }
    .tab-btn.active {
      background: #2b4c7e;
      color: white;
      border-color: #2b4c7e;
    }
    .tab-btn:hover:not(.active) {
      background: #e5e7eb;
    }

    /* ── Panels ── */
    .panel { display: none; }
    .panel.active { display: block; }

    /* ── Labels & Inputs ── */
    label {
      display: block;
      font-size: 1.15rem;
      font-weight: bold;
      color: #374151;
      margin-bottom: 10px;
    }
    .hint {
      font-size: 0.95rem;
      color: #6b7280;
      font-weight: normal;
      margin-left: 6px;
    }
    input[type="url"],
    textarea {
      width: 100%;
      padding: 16px 18px;
      font-size: 1.1rem;
      font-family: inherit;
      border: 2px solid #d1d5db;
      border-radius: 10px;
      outline: none;
      transition: border-color 0.2s;
      resize: vertical;
    }
    input[type="url"]:focus,
    textarea:focus {
      border-color: #2b4c7e;
    }

    /* ── Submit button ── */
    .submit-btn {
      margin-top: 28px;
      width: 100%;
      padding: 20px;
      font-size: 1.3rem;
      font-family: inherit;
      font-weight: bold;
      background: #2b4c7e;
      color: white;
      border: none;
      border-radius: 12px;
      cursor: pointer;
      transition: background 0.2s, transform 0.1s;
      letter-spacing: 0.5px;
    }
    .submit-btn:hover { background: #1e3a6e; }
    .submit-btn:active { transform: scale(0.98); }
    .submit-btn:disabled { background: #9ca3af; cursor: not-allowed; }

    /* ── Status box ── */
    #status-box {
      display: none;
      margin-top: 28px;
      padding: 22px 24px;
      border-radius: 12px;
      font-size: 1.1rem;
      line-height: 1.7;
    }
    #status-box.working {
      background: #eff6ff;
      border: 2px solid #bfdbfe;
      color: #1e40af;
    }
    #status-box.success {
      background: #f0fdf4;
      border: 2px solid #86efac;
      color: #166534;
    }
    #status-box.error {
      background: #fef2f2;
      border: 2px solid #fca5a5;
      color: #991b1b;
    }

    /* ── Spinner ── */
    .spinner {
      display: inline-block;
      width: 20px; height: 20px;
      border: 3px solid #bfdbfe;
      border-top-color: #1e40af;
      border-radius: 50%;
      animation: spin 0.8s linear infinite;
      vertical-align: middle;
      margin-right: 10px;
    }
    @keyframes spin { to { transform: rotate(360deg); } }

    /* ── Download buttons ── */
    .downloads {
      display: flex;
      gap: 14px;
      margin-top: 18px;
      flex-wrap: wrap;
    }
    .dl-btn {
      flex: 1;
      min-width: 160px;
      padding: 16px 10px;
      font-size: 1.1rem;
      font-family: inherit;
      font-weight: bold;
      border-radius: 10px;
      border: none;
      cursor: pointer;
      text-align: center;
      text-decoration: none;
      display: inline-block;
      transition: opacity 0.2s, transform 0.1s;
    }
    .dl-btn:active { transform: scale(0.97); }
    .dl-pdf  { background: #dc2626; color: white; }
    .dl-pdf:hover  { opacity: 0.88; }
    .dl-docx { background: #2563eb; color: white; }
    .dl-docx:hover { opacity: 0.88; }

    /* ── Steps progress ── */
    .steps {
      list-style: none;
      padding: 0;
      margin-top: 12px;
    }
    .steps li {
      padding: 4px 0;
      font-size: 1rem;
    }
    .steps li::before { content: "⏳ "; }
    .steps li.done::before { content: "✅ "; }
    .steps li.active::before { content: "🔄 "; }

    /* ── Footer ── */
    .footer {
      margin-top: 40px;
      font-size: 0.95rem;
      color: #9ca3af;
      text-align: center;
    }
  </style>
</head>
<body>

<div class="header">
  <h1>📄 Punch's Resume Builder</h1>
  <p>Paste a job posting link or the job description text below.<br>
     We'll tailor Punch's resume and give you the files to download.</p>
</div>

<div class="card">

  <!-- Tabs -->
  <div class="tabs">
    <button class="tab-btn active" onclick="switchTab('url')">🔗 Job Link (URL)</button>
    <button class="tab-btn"        onclick="switchTab('text')">📋 Paste Job Text</button>
  </div>

  <!-- URL Panel -->
  <div id="panel-url" class="panel active">
    <label for="url-input">
      Paste the job posting link here
      <span class="hint">(copy it from your browser's address bar)</span>
    </label>
    <input type="url" id="url-input"
           placeholder="https://careers.company.com/jobs/12345/..."
           autocomplete="off" spellcheck="false" />
  </div>

  <!-- Text Panel -->
  <div id="panel-text" class="panel">
    <label for="text-input">
      Paste the full job description here
      <span class="hint">(copy all the text from the job posting)</span>
    </label>
    <textarea id="text-input" rows="12"
              placeholder="Paste the complete job description including responsibilities, requirements, and qualifications..."></textarea>
  </div>

  <button class="submit-btn" id="go-btn" onclick="generate()">
    ✨ Build Tailored Resume
  </button>

  <!-- Status -->
  <div id="status-box">
    <div id="status-msg"></div>
    <ul class="steps" id="steps-list"></ul>
    <div class="downloads" id="downloads" style="display:none"></div>
  </div>

</div>

<div class="footer">Runs on your computer — no data leaves your home ❤️</div>

<script>
  let activeTab = 'url';

  function switchTab(tab) {
    activeTab = tab;
    document.querySelectorAll('.tab-btn').forEach((b, i) => {
      b.classList.toggle('active', (tab === 'url') ? i === 0 : i === 1);
    });
    document.getElementById('panel-url').classList.toggle('active', tab === 'url');
    document.getElementById('panel-text').classList.toggle('active', tab === 'text');
    resetStatus();
  }

  function resetStatus() {
    const box = document.getElementById('status-box');
    box.style.display = 'none';
    box.className = '';
    document.getElementById('downloads').style.display = 'none';
  }

  function setStep(steps, activeIdx) {
    const items = document.querySelectorAll('#steps-list li');
    items.forEach((li, i) => {
      li.className = i < activeIdx ? 'done' : i === activeIdx ? 'active' : '';
    });
  }

  async function generate() {
    const btn = document.getElementById('go-btn');
    const box = document.getElementById('status-box');
    const msg = document.getElementById('status-msg');
    const stepsList = document.getElementById('steps-list');
    const downloads = document.getElementById('downloads');

    const url  = document.getElementById('url-input').value.trim();
    const text = document.getElementById('text-input').value.trim();

    if (activeTab === 'url' && !url) {
      alert('Please paste a job posting link first.');
      return;
    }
    if (activeTab === 'text' && !text) {
      alert('Please paste the job description text first.');
      return;
    }

    // Setup UI
    btn.disabled = true;
    downloads.style.display = 'none';
    downloads.innerHTML = '';
    box.style.display = 'block';
    box.className = 'working';

    const stepLabels = [
      'Reading the job description',
      'Matching your experience to the role',
      'Writing your tailored summary & skills',
      'Building the resume document',
      'Converting to PDF',
    ];
    stepsList.innerHTML = stepLabels.map(s => `<li>${s}</li>`).join('');
    msg.innerHTML = '<span class="spinner"></span> Working on it — this takes about 30 seconds…';

    // Animate steps while waiting
    let stepIdx = 0;
    const stepTimer = setInterval(() => {
      if (stepIdx < stepLabels.length) {
        setStep(stepLabels, stepIdx);
        stepIdx++;
      }
    }, 5000);

    try {
      const payload = activeTab === 'url'
        ? { url }
        : { jd_text: text };

      const resp = await fetch('/generate', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      });

      clearInterval(stepTimer);
      // Mark all steps done
      document.querySelectorAll('#steps-list li').forEach(li => li.className = 'done');

      const data = await resp.json();

      if (!resp.ok || data.error) {
        box.className = 'error';
        msg.innerHTML = '❌ Something went wrong:<br><strong>' + (data.error || 'Unknown error') + '</strong>';
        stepsList.innerHTML = '';
      } else {
        box.className = 'success';
        msg.innerHTML = `✅ <strong>Resume ready!</strong> Tailored for <em>${data.company}</em> — <em>${data.role}</em>.<br>Click a button below to download your file.`;
        stepsList.innerHTML = '';

        downloads.style.display = 'flex';
        downloads.innerHTML = `
          <a class="dl-btn dl-pdf"  href="/download?file=${encodeURIComponent(data.pdf_file)}"  download>⬇ Download PDF</a>
          <a class="dl-btn dl-docx" href="/download?file=${encodeURIComponent(data.docx_file)}" download>⬇ Download Word (.docx)</a>
        `;
      }
    } catch (err) {
      clearInterval(stepTimer);
      box.className = 'error';
      msg.innerHTML = '❌ Could not connect to the server. Is the app still running?';
      stepsList.innerHTML = '';
    }

    btn.disabled = false;
  }
</script>
</body>
</html>
"""

# ── PIN gate ─────────────────────────────────────────────────────────────────

PIN_HTML = """<!DOCTYPE html><html><head><meta charset="UTF-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Punch's Resume Builder</title>
<style>
  body{font-family:Georgia,serif;background:#f0f4f8;display:flex;align-items:center;
       justify-content:center;min-height:100vh;margin:0}
  .box{background:white;border-radius:16px;box-shadow:0 4px 24px rgba(0,0,0,.1);
       padding:48px 44px;text-align:center;max-width:360px;width:90%}
  h1{color:#2b4c7e;font-size:1.8rem;margin-bottom:8px}
  p{color:#6b7280;margin-bottom:28px;font-size:1.05rem}
  input{width:100%;padding:16px;font-size:1.4rem;text-align:center;letter-spacing:8px;
        border:2px solid #d1d5db;border-radius:10px;outline:none;font-family:monospace}
  input:focus{border-color:#2b4c7e}
  button{margin-top:18px;width:100%;padding:16px;font-size:1.1rem;font-family:inherit;
         font-weight:bold;background:#2b4c7e;color:white;border:none;border-radius:10px;cursor:pointer}
  button:hover{background:#1e3a6e}
  .err{color:#dc2626;margin-top:14px;font-size:1rem}
</style></head><body><div class="box">
  <h1>📄 Resume Builder</h1>
  <p>Enter the access PIN</p>
  <form method="post">
    <input type="password" name="pin" maxlength="8" autofocus placeholder="••••">
    <button type="submit">Unlock</button>
    {% if error %}<p class="err">Wrong PIN — try again</p>{% endif %}
  </form>
</div></body></html>"""

def pin_required():
    """Return True if request needs to be gated."""
    return APP_PIN and session.get("authed") != APP_PIN

@app.route("/pin", methods=["GET", "POST"])
def pin():
    error = False
    if request.method == "POST":
        if request.form.get("pin") == APP_PIN:
            session["authed"] = APP_PIN
            return redirect("/")
        error = True
    return render_template_string(PIN_HTML, error=error)

# ── Routes ────────────────────────────────────────────────────────────────────

@app.route("/")
def index():
    if pin_required():
        return redirect("/pin")
    return render_template_string(HTML)


@app.route("/generate", methods=["POST"])
def generate():
    if pin_required():
        return jsonify(error="Not authorised"), 403
    data = request.get_json(force=True)
    url      = data.get("url", "").strip()
    jd_text  = data.get("jd_text", "").strip()

    try:
        # 1. Get JD text
        if url:
            jd_text = scrape_jd(url)
            if not jd_text:
                return jsonify(error="Could not read the job posting. Try pasting the text instead."), 400
        if not jd_text:
            return jsonify(error="No job description provided."), 400

        # 2. Tailor content
        content = tailor_for_jd(url=url or "", jd_text=jd_text)

        # 3. Guess company + role from JD text for display & filename
        company = "the company"
        role    = "the role"
        m = re.search(r'(?:at|join|about)\s+([A-Z][A-Za-z &,\.]{2,40}?)(?:\s*[–\-\|,]|\s+is\b)', jd_text[:800])
        if m:
            company = m.group(1).strip()
        m2 = re.search(r'^([A-Z][A-Za-z &/\-]{3,60}?)\s*\n', jd_text[:400])
        if m2 and len(m2.group(1)) < 80:
            role = m2.group(1).strip()
        if url:
            # Pull from URL path as fallback
            slug = url.rstrip("/").split("/")[-1].replace("-", " ").title()
            if slug and len(slug) < 60:
                role = slug

        company_slug = re.sub(r"[^a-z0-9]+", "-",
                              company.lower())[:30].strip("-")
        date_str = datetime.now().strftime("%Y-%m-%d")
        base = f"resume-{company_slug}-{date_str}"
        docx_path = os.path.join(OUTPUT_DIR, base + ".docx")

        # 4. Build resume
        pdf_path = build_resume(content, docx_path=docx_path, pdf=True)

        return jsonify(
            pdf_file  = os.path.basename(pdf_path),
            docx_file = os.path.basename(docx_path),
            company   = company,
            role      = role,
        )

    except Exception as e:
        import traceback
        traceback.print_exc()
        return jsonify(error=str(e)), 500


@app.route("/download")
def download():
    filename = request.args.get("file", "")
    filepath = os.path.join(OUTPUT_DIR, os.path.basename(filename))
    if not os.path.exists(filepath):
        return "File not found", 404
    return send_file(filepath, as_attachment=True)


# ── Launch ────────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5050))
    local = os.environ.get("RENDER") is None   # RENDER env var is set automatically by Render
    if local:
        url = f"http://localhost:{port}"
        threading.Timer(1.5, lambda: webbrowser.open(url)).start()
        print(f"\n  Punch's Resume Builder → {url}")
        print("  Press Ctrl+C to stop.\n")
    else:
        print(f"\n  Punch's Resume Builder running on port {port}\n")
    app.run(host="0.0.0.0", port=port, debug=False)
