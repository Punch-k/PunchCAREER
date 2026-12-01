"""
live_tab.py — the Live Tracker and Applications tabs, read live from the "Job tracker" Google Sheet
==================================================================================================
Data comes through the Job Tracker Bridge (integrations/google_sheet_bridge.gs, see sheet.py):
  Job Tracker  every application (written by Claude and Muse; read only here, never deleted)
  Shortlist    roles found by the sourcing script (Claude - Recruit/.claude/scripts/source_jobs.py)

Live Tracker = what's sourced and not applied yet, what's waiting on you, what was applied today/this week.
It refreshes itself every 60 seconds while open, so you can follow an apply session as it happens.
"""

from __future__ import annotations

import html
import re
from collections import Counter
from datetime import date, datetime, timedelta

from flask import Blueprint, jsonify, request

import sheet

bp = Blueprint("live_tab", __name__)
MAX_YEARS = 4                       # roles asking more are out of scope (user, 2026-11-30)
SENIOR = re.compile(r"(senior|sr\.?|staff|principal|director|head of|vp|vice president)", re.I)
FOREIGN = re.compile(r"germany|india|united-kingdom|ireland|france|netherlands|spain|italy|poland|singapore|japan|china|"
                     r"australia|mexico|brazil|israel|switzerland|korea|taiwan|philippines|malaysia|bangalore|bengaluru|"
                     r"hyderabad|london|dublin|paris|munich|garching|berlin|tokyo|shanghai|sydney", re.I)
NEEDS_OPTIONS = ["Applied", "Interview", "Offer", "Rejected", "Withdrawn", "Skipped"]
_pin_required = lambda: True


def register(app, pin_required):
    global _pin_required
    _pin_required = pin_required
    app.register_blueprint(bp)


e = lambda s: html.escape(str(s or ""))


def _today() -> date:
    """Your local date (Eastern), not the server's UTC date."""
    try:
        from zoneinfo import ZoneInfo
        return datetime.now(ZoneInfo("America/New_York")).date()
    except Exception:
        return (datetime.utcnow() - timedelta(hours=5)).date()


def kind(status: str) -> str:
    """Group the sheet's free-text statuses (e.g. 'Pending - reCAPTCHA (hands-only)') into a few buckets."""
    s = (status or "").lower()
    if "offer" in s:
        return "offer"
    if "interview" in s or "assessment" in s or "screen" in s:
        return "interview"
    if "reject" in s or "declin" in s or "closed" in s:
        return "rejected"
    if "withdr" in s:
        return "withdrawn"
    if s.startswith(("pending", "draft", "needs", "opened")) or "hands-only" in s:
        return "needs"
    if s.startswith(("applied", "submitted")):
        return "applied"
    return "other"


def _date(s: str):
    for fmt in ("%Y-%m-%d", "%m/%d/%Y", "%m/%d/%y", "%d-%b-%Y"):
        try:
            return datetime.strptime((s or "").strip()[:10], fmt).date()
        except ValueError:
            continue
    return None


def _load(fresh: bool):
    age = 0 if fresh else 60
    return sheet.rows("Job Tracker", max_age=age), sheet.rows("Shortlist", max_age=age)


def _setup_box() -> str:
    return ('<div class="lt-box"><h3>Connect your Google Sheet</h3><p class="lt-m">On Render → Environment add '
            '<code>SHEET_WEBAPP_URL</code> (the Job Tracker Bridge /exec link) and <code>SHEET_TOKEN</code> '
            '(Apps Script → Project Settings → Script Properties → TOKEN), then save and deploy.</p></div>')


@bp.get("/tab/live")
def tab_live():
    if _pin_required():
        return "Not authorised", 403
    if not sheet.configured():
        return STYLE + _setup_box()
    try:
        apps, short = _load(request.args.get("fresh") == "1")
    except Exception as ex:
        return STYLE + f'<div class="lt-box err">Could not read the sheet: {e(ex)}</div>'

    today = _today()
    week0 = today - timedelta(days=today.weekday())
    kinds = Counter(kind(r.get("Status")) for r in apps)
    submitted = [r for r in apps if kind(r.get("Status")) not in ("needs", "other")]
    applied_today = sum(1 for r in submitted if _date(r.get("Date Applied")) == today)
    applied_week = sum(1 for r in submitted if (_date(r.get("Date Applied")) or date.min) >= week0)
    responded = kinds["interview"] + kinds["offer"] + kinds["rejected"]
    rate = f"{100 * responded / len(submitted):.0f}%" if submitted else "–"

    tracked = set()
    for r in apps:
        tracked |= sheet.seen_key(r)
    num = lambda v: int(re.sub(r"\D", "", str(v)) or 0)
    ready = [r for r in short if (r.get("Status") or "") == "Shortlisted" and not (sheet.seen_key(r) & tracked)
             and num(r.get("Years Asked")) <= MAX_YEARS and not SENIOR.search(r.get("Role Title") or "")
             and not FOREIGN.search(f"{r.get('Location')} {r.get('Job URL')}")]
    blocked = [r for r in short if (r.get("Status") or "").startswith("Skip")]
    applying = [r for r in short if (r.get("Status") or "") == "Applying"]
    ready.sort(key=lambda r: (-num(r.get("AI Fit")), -num(r.get("Keyword Match %"))))
    by_resume = Counter(r.get("Resume") or "–" for r in ready)
    needs = [r for r in apps if kind(r.get("Status")) == "needs"]
    recent = sorted(submitted, key=lambda r: (_date(r.get("Date Applied")) or date.min, r.get("_row", 0)), reverse=True)[:12]

    weeks = []
    for i in range(7, -1, -1):
        w0 = week0 - timedelta(weeks=i)
        weeks.append((w0, sum(1 for r in submitted if w0 <= (_date(r.get("Date Applied")) or date.min) < w0 + timedelta(days=7))))
    peak = max((n for _, n in weeks), default=0) or 1

    kpi = lambda n, label, cls="": f'<div class="lt-k {cls}"><div class="lt-n">{n}</div><div class="lt-l">{label}</div></div>'
    kpis = "".join([
        kpi(len(ready), "Sourced, not applied", "hi"), kpi(len(blocked), "Skipped: blockers, >4 yrs, non-US"),
        kpi(applied_today, "Applied today"), kpi(applied_week, "Applied this week"), kpi(len(submitted), "Total applied"),
        kpi(len(needs), "Needs you", "warn" if needs else ""), kpi(kinds["interview"] + kinds["offer"], "Interviews & offers"),
        kpi(rate, "Response rate"),
    ])
    bars = "".join(f'<div class="lt-bar" title="Week of {w:%b %d}: {n}"><div style="height:{max(3, 100 * n // peak)}%"></div>'
                   f'<span>{n}</span><em>{w:%b %d}</em></div>' for w, n in weeks)
    resumes = "".join(f'<div class="lt-rs"><span>{e(k)}</span><b>{v}</b></div>' for k, v in by_resume.most_common())

    rows = "".join(
        f'<tr><td><b>{e(r.get("Company"))}</b></td><td><a href="{e(r.get("Job URL"))}" target="_blank">{e(r.get("Role Title"))}</a>'
        f'{"<div class=lt-m>" + e(r.get("AI Reason")) + "</div>" if r.get("AI Reason") else ""}</td>'
        f'<td>{e(r.get("Location"))}</td><td class="c">{e(r.get("Days Posted"))}</td>'
        f'<td class="c"><span class="lt-fit">{e(r.get("AI Fit") or r.get("Keyword Match %"))}</span></td>'
        f'<td>{e((r.get("Resume") or "").replace("_Prapanch", ""))}</td><td class="c">{e(r.get("Years Asked") or "–")}</td></tr>'
        for r in ready[:60]) or '<tr><td colspan="7" class="lt-m">Nothing new. Run the sourcing script in Claude - Recruit.</td></tr>'
    opts = "".join(f"<option>{o}</option>" for o in NEEDS_OPTIONS)
    need_html = "".join(
        f'<div class="lt-li warn"><b>{e(r.get("Company"))}</b> · '
        f'{"<a href=" + chr(34) + e(r.get("Job URL")) + chr(34) + " target=_blank>" if (r.get("Job URL") or "").startswith("http") else ""}'
        f'{e(r.get("Role Title"))}{"</a>" if (r.get("Job URL") or "").startswith("http") else ""}'
        f'<div class="lt-row"><span class="lt-m">{e(r.get("Status"))}</span>'
        f'<select class="lt-sel" onchange="ltSet(this,{int(r.get("_row") or 0)},{e(repr(r.get("Company") or ""))})">'
        f'<option value="">Change status…</option>{opts}</select></div></div>' for r in needs) or '<p class="lt-m">Nothing waiting on you.</p>'
    applying_html = "".join(f'<div class="lt-li now"><span class="lt-dot"></span><b>{e(r.get("Company"))}</b> · '
                            f'<a href="{e(r.get("Job URL"))}" target="_blank">{e(r.get("Role Title"))}</a>'
                            f'<div class="lt-m">resume: {e(r.get("Resume"))}</div></div>' for r in applying)
    recent_html = "".join(f'<div class="lt-li"><b>{e(r.get("Company"))}</b> · {e(r.get("Role Title"))}'
                          f'<div class="lt-m">{e(r.get("Date Applied"))} · {e(r.get("Applied By"))} · {e(r.get("Status"))}</div></div>'
                          for r in recent)

    return STYLE + f"""
<div class="lt-top"><span class="lt-m">Live from your Google Sheet · refreshes every minute · {datetime.now():%H:%M}</span>
  <button class="lt-btn" onclick="ltRefresh(true)">↻ Refresh now</button>
  <a class="lt-btn" href="{e(sheet.view_url() or '#')}" target="_blank">Open sheet ↗</a></div>
<div class="lt-kpis">{kpis}</div>
<div class="lt-grid">
  <section class="lt-box"><h3>Ready to apply <span class="lt-pill">{len(ready)}</span>
    <span class="lt-m"> · passes your filters, not in Job Tracker</span></h3>
    <div class="lt-scroll"><table class="lt-t"><thead><tr><th>Company</th><th>Role</th><th>Location</th><th>Days</th><th>Fit %</th><th>Resume</th><th>Yrs</th></tr></thead>
    <tbody>{rows}</tbody></table></div></section>
  <div class="lt-side">
    <section class="lt-box now"><h3>Claude is applying now <span class="lt-pill">{len(applying)}</span></h3>
      {applying_html or '<p class="lt-m">Idle. In Claude - Recruit, ask Claude to apply; roles appear here while it works.</p>'}</section>
    <section class="lt-box"><h3>Needs you <span class="lt-pill warn">{len(needs)}</span></h3>{need_html}</section>
    <section class="lt-box"><h3>Applications per week</h3><div class="lt-bars">{bars}</div></section>
    <section class="lt-box"><h3>Ready roles by resume</h3>{resumes or '<p class="lt-m">–</p>'}</section>
    <section class="lt-box"><h3>Latest applications</h3>{recent_html}</section>
  </div>
</div>
<script>
async function ltSet(sel, row, company) {{
  if (!sel.value) return;
  sel.disabled = true;
  const r = await fetch('/api/sheet/status', {{method:'POST', headers:{{'Content-Type':'application/json'}},
    body: JSON.stringify({{row: row, company: company, status: sel.value}})}});
  const d = await r.json();
  if (d.ok) ltRefresh(true); else {{ sel.disabled = false; sel.value = ''; alert(d.error || 'Not saved'); }}
}}
function ltRefresh(fresh) {{
  fetch('/tab/live' + (fresh ? '?fresh=1' : '')).then(r => r.text()).then(h => {{
    if (activeTab === 'live') document.getElementById('content').innerHTML = h; }});
}}
clearInterval(window.__lt); window.__lt = setInterval(() => {{ if (activeTab === 'live') ltRefresh(false); else clearInterval(window.__lt); }}, 60000);
</script>"""


@bp.post("/api/sheet/status")
def api_status():
    """Needs-you dropdown: change one Job Tracker row's Status (exact row; refused if the company there differs)."""
    if _pin_required():
        return jsonify(ok=False, error="not authorised"), 403
    b = request.get_json(force=True) or {}
    if b.get("status") not in NEEDS_OPTIONS or not b.get("row"):
        return jsonify(ok=False, error="bad request"), 400
    res = sheet.update_exact("Job Tracker", int(b["row"]), b.get("company", ""), {"Status": b["status"]})
    return jsonify(ok=bool(res.get("ok")), error=res.get("error"))


@bp.post("/api/shortlist/add")
def api_shortlist_add():
    """Scanner -> Shortlist: jobs you pick by hand join the queue Claude applies from."""
    if _pin_required():
        return jsonify(ok=False, error="not authorised"), 403
    jobs = (request.get_json(force=True) or {}).get("jobs", [])
    rows = [{"Date Found": _today().isoformat(), "Company": j.get("company", ""), "Role Title": j.get("title", ""),
             "Location": j.get("location", ""), "Days Posted": j.get("posted", ""), "Job URL": j.get("url", ""),
             "Status": "Shortlisted", "Source": "scanner (manual)"} for j in jobs if j.get("url")]
    res = sheet.append_rows("Shortlist", rows) if rows else {"ok": True, "appended": 0}
    return jsonify(ok=bool(res.get("ok")), added=res.get("appended", 0), error=res.get("error"))


@bp.get("/tab/applications")
def tab_applications():
    if _pin_required():
        return "Not authorised", 403
    if not sheet.configured():
        return STYLE + _setup_box()
    try:
        apps, _ = _load(request.args.get("fresh") == "1")
    except Exception as ex:
        return STYLE + f'<div class="lt-box err">Could not read the sheet: {e(ex)}</div>'
    apps = sorted(apps, key=lambda r: (_date(r.get("Date Applied")) or date.min, r.get("_row", 0)), reverse=True)
    statuses = Counter(r.get("Status") or "–" for r in apps)
    opts = "".join(f'<option value="{e(s)}">{e(s)} ({n})</option>' for s, n in statuses.most_common())
    link = lambda u, t: f'<a href="{e(u)}" target="_blank">{e(t)}</a>' if (u or "").startswith("http") else e(t)
    body = "".join(
        f'<tr data-s="{e(r.get("Status"))}"><td>{e(r.get("Date Applied"))}</td><td><b>{e(r.get("Company"))}</b></td>'
        f'<td>{link(r.get("Job URL"), r.get("Role Title"))}</td><td>{e(r.get("Location"))}</td><td>{e(r.get("Applied By"))}</td>'
        f'<td><span class="lt-st {kind(r.get("Status"))}">{e(r.get("Status"))}</span></td><td class="lt-m">{e(r.get("Notes"))[:140]}</td></tr>'
        for r in apps)
    return STYLE + f"""
<div class="lt-top"><input id="ltq" class="lt-in" placeholder="Search company, role, notes…" oninput="ltFilter()">
  <select id="lts" class="lt-in" onchange="ltFilter()"><option value="">All statuses ({len(apps)})</option>{opts}</select>
  <span class="lt-m" id="ltc">{len(apps)} applications</span>
  <a class="lt-btn" href="{e(sheet.view_url() or '#')}" target="_blank">Open sheet ↗</a></div>
<div class="lt-box"><div class="lt-scroll tall"><table class="lt-t"><thead><tr><th>Date</th><th>Company</th><th>Role</th><th>Location</th>
<th>Applied by</th><th>Status</th><th>Notes</th></tr></thead><tbody id="ltb">{body}</tbody></table></div></div>
<script>
function ltFilter() {{
  const q = document.getElementById('ltq').value.toLowerCase(), s = document.getElementById('lts').value; let n = 0;
  document.querySelectorAll('#ltb tr').forEach(tr => {{
    const ok = (!s || tr.dataset.s === s) && (!q || tr.textContent.toLowerCase().includes(q));
    tr.style.display = ok ? '' : 'none'; if (ok) n++; }});
  document.getElementById('ltc').textContent = n + ' applications';
}}
</script>"""


STYLE = """<style>
.lt-top{display:flex;align-items:center;gap:10px;flex-wrap:wrap;margin-bottom:14px}
.lt-btn{padding:7px 12px;border-radius:8px;border:1px solid var(--border);background:var(--surface);color:var(--text);font-size:.8rem;cursor:pointer;text-decoration:none}
.lt-in{width:auto;flex:0 1 auto;padding:8px 11px;border-radius:8px;border:1px solid var(--border);background:var(--surface);color:var(--text);font-size:.85rem;min-width:220px}
.lt-kpis{display:grid;grid-template-columns:repeat(auto-fit,minmax(130px,1fr));gap:10px;margin-bottom:16px}
.lt-k{background:var(--surface);border:1px solid var(--border);border-radius:12px;padding:14px 16px}
.lt-k.hi{border-color:var(--accent);box-shadow:inset 0 3px 0 var(--accent)}.lt-k.warn{border-color:#b45309;box-shadow:inset 0 3px 0 #f59e0b}
.lt-n{font-size:1.7rem;font-weight:700;line-height:1.1}.lt-l{font-size:.74rem;color:var(--muted);margin-top:4px}
.lt-grid{display:grid;grid-template-columns:minmax(0,2.1fr) minmax(280px,1fr);gap:16px}
.lt-side{display:flex;flex-direction:column;gap:16px}
.lt-box{background:var(--surface);border:1px solid var(--border);border-radius:12px;padding:16px 18px}
.lt-box.err{border-color:#7f1d1d;color:#fca5a5}.lt-box h3{font-size:.92rem;margin:0 0 12px}
.lt-m{color:var(--muted);font-size:.76rem;font-weight:400}
.lt-pill{background:var(--accent);color:#fff;border-radius:10px;padding:1px 8px;font-size:.72rem;margin-left:4px}.lt-pill.warn{background:#b45309}
.lt-scroll{max-height:640px;overflow:auto}.lt-scroll.tall{max-height:calc(100vh - 210px)}
.lt-t{width:100%;border-collapse:collapse;font-size:.8rem}
.lt-t th{position:sticky;top:0;background:var(--surface);text-align:left;color:var(--muted);font-weight:500;padding:7px 8px;border-bottom:1px solid var(--border)}
.lt-t td{padding:8px;border-bottom:1px solid #ffffff0d;vertical-align:top}.lt-t td.c{text-align:center}.lt-t td:first-child{white-space:nowrap}
.lt-t a{color:var(--text);text-decoration:none}.lt-t a:hover{color:#a5b4fc}
.lt-fit{background:#312e81;border-radius:6px;padding:2px 7px;font-weight:600}
.lt-li{padding:8px 0;border-bottom:1px solid #ffffff0d;font-size:.8rem}.lt-li:last-child{border:none}.lt-li.warn b{color:#fbbf24}
.lt-row{display:flex;justify-content:space-between;align-items:center;gap:8px;margin-top:4px}
.lt-sel{background:var(--bg);color:var(--text);border:1px solid var(--border);border-radius:6px;font-size:.74rem;padding:3px 6px}
.lt-li a{color:var(--text);text-decoration:none}.lt-box.now{border-color:#166534}
.lt-dot{display:inline-block;width:8px;height:8px;border-radius:50%;background:#22c55e;margin-right:6px;animation:ltp 1.2s infinite}
@keyframes ltp{50%{opacity:.25}}
.lt-rs{display:flex;justify-content:space-between;font-size:.8rem;padding:5px 0;border-bottom:1px solid #ffffff0d}
.lt-bars{display:flex;align-items:flex-end;gap:6px;height:120px}
.lt-bar{flex:1;display:flex;flex-direction:column;justify-content:flex-end;align-items:center;height:100%;font-size:.66rem;color:var(--muted)}
.lt-bar div{width:100%;background:var(--accent);border-radius:4px 4px 0 0;min-height:3px}.lt-bar span{order:-1;margin-bottom:2px}.lt-bar em{font-style:normal;margin-top:3px}
.lt-st{border-radius:6px;padding:2px 7px;font-size:.72rem;background:#334155;white-space:nowrap}
.lt-st.applied{background:#1e3a8a}.lt-st.needs{background:#78350f}.lt-st.interview,.lt-st.offer{background:#14532d}.lt-st.rejected{background:#450a0a}
@media(max-width:900px){.lt-grid{grid-template-columns:1fr}.lt-in{min-width:0;flex:1}}
</style>"""
