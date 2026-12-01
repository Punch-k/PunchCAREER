"""
live_tab.py — Live Tracker and Applications, read live from the "Job tracker" Google Sheet
==========================================================================================
Data comes through the Job Tracker Bridge (integrations/google_sheet_bridge.gs, see sheet.py):
  Job Tracker  every application (written by Claude and Muse; never deleted here)
  Shortlist    roles found by the sourcing script (Claude - Recruit/.claude/scripts/source_jobs.py)

Live Tracker: one screen (no scrolling on desktop) for following an apply session; refreshes every 60 s.
Applications: everything in one list, filtered by Applied / Shortlisted / Pending / Rejected, sortable by date.
"""

from __future__ import annotations

import html
import json
import re
from collections import Counter
from datetime import date, datetime, timedelta

from flask import Blueprint, jsonify, request

import sheet

bp = Blueprint("live_tab", __name__)
MAX_YEARS = 4                       # roles asking more are out of scope (user, 2026-11-30)
SENIOR = re.compile(r"\b(senior|sr\.?|staff|principal|director|head of|vp|vice president)\b", re.I)
FOREIGN = re.compile(r"germany|\bindia\b|united-kingdom|ireland|france|netherlands|spain|italy|poland|singapore|japan|china|"
                     r"australia|mexico|brazil|israel|switzerland|korea|taiwan|philippines|malaysia|bangalore|bengaluru|"
                     r"hyderabad|london|dublin|paris|munich|garching|berlin|tokyo|shanghai|sydney", re.I)
NEEDS_OPTIONS = ["Applied", "Interview", "Offer", "Rejected", "Withdrawn", "Skipped"]
_pin_required = lambda: True


def register(app, pin_required):
    global _pin_required
    _pin_required = pin_required
    app.register_blueprint(bp)


e = lambda s: html.escape(str(s or ""))
num = lambda v: int(re.sub(r"\D", "", str(v)) or 0)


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


SHORT = {"Product Manager": "PM", "Account Manager": "AM", "Business Development Manager": "BD",
         "Strategy & Operations Manager": "S&O", "Supply Chain Manager": "SCM"}
GROUP = {"applied": "Applied", "interview": "Applied", "offer": "Applied", "needs": "Pending", "other": "Pending",
         "rejected": "Rejected", "withdrawn": "Rejected"}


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


def _in_scope(r: dict) -> bool:
    return (num(r.get("Years Asked")) <= MAX_YEARS and not SENIOR.search(r.get("Role Title") or "")
            and not FOREIGN.search(f"{r.get('Location')} {r.get('Job URL')}"))


def _setup_box() -> str:
    return ('<div class="pc-panel pc-pad"><h3>Connect your Google Sheet</h3><p class="pc-muted">On Render → Environment add '
            '<code>SHEET_WEBAPP_URL</code>, <code>SHEET_TOKEN</code> and <code>SHEET_VIEW_URL</code>, then save and deploy.</p></div>')


def _header(meta: str, actions: str) -> str:
    """Put stats and buttons into the top bar next to the page title."""
    return (f"<script>document.getElementById('page-meta').innerHTML={json.dumps(meta)};"
            f"document.getElementById('page-actions').innerHTML={json.dumps(actions)};</script>")


# ── Live Tracker ──────────────────────────────────────────────────────────────

@bp.get("/tab/live")
def tab_live():
    if _pin_required():
        return "Not authorised", 403
    if not sheet.configured():
        return _setup_box()
    try:
        apps, short = _load(request.args.get("fresh") == "1")
    except Exception as ex:
        return f'<div class="pc-panel pc-pad pc-err">Could not read the sheet: {e(ex)}</div>'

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
    ready = [r for r in short if (r.get("Status") or "") == "Shortlisted" and not (sheet.seen_key(r) & tracked) and _in_scope(r)]
    ready.sort(key=lambda r: (-num(r.get("AI Fit")), -num(r.get("Keyword Match %"))))
    skipped = sum(1 for r in short if (r.get("Status") or "").startswith("Skip"))
    applying = [r for r in short if (r.get("Status") or "") == "Applying"]
    needs = [r for r in apps if kind(r.get("Status")) == "needs"]
    recent = sorted(submitted, key=lambda r: (_date(r.get("Date Applied")) or date.min, r.get("_row", 0)), reverse=True)[:20]
    by_resume = Counter((r.get("Resume") or "–").replace("_Prapanch", "") for r in ready)

    weeks = []
    for i in range(7, -1, -1):
        w0 = week0 - timedelta(weeks=i)
        weeks.append((w0, sum(1 for r in submitted if w0 <= (_date(r.get("Date Applied")) or date.min) < w0 + timedelta(days=7))))
    peak = max((n for _, n in weeks), default=0) or 1

    stat = lambda n, label, cls="": f'<div class="pc-stat {cls}"><b>{n}</b><span>{label}</span></div>'
    stats = "".join([stat(len(ready), "Ready to apply", "accent"), stat(len(applying), "Applying now", "green" if applying else ""),
                     stat(len(needs), "Needs you", "amber" if needs else ""), stat(applied_today, "Applied today"),
                     stat(applied_week, "This week"), stat(len(submitted), "Total applied"), stat(skipped, "Skipped")])

    ready_rows = "".join(
        f'<tr><td class="pc-strong">{e(r.get("Company"))}</td>'
        f'<td><a href="{e(r.get("Job URL"))}" target="_blank">{e(r.get("Role Title"))}</a></td>'
        f'<td class="pc-muted">{e(r.get("Location"))}</td><td class="c">{e(r.get("Days Posted"))}</td>'
        f'<td class="c"><span class="pc-fit">{e(r.get("AI Fit") or r.get("Keyword Match %"))}</span></td>'
        f'<td class="c"><span class="pc-res">{e(SHORT.get((r.get("Resume") or "").replace("_Prapanch", ""), "–"))}</span></td></tr>'
        for r in ready) or '<tr><td colspan="6" class="pc-empty">Nothing new. Ask Claude to source jobs.</td></tr>'

    opts = "".join(f"<option>{o}</option>" for o in NEEDS_OPTIONS)
    need_rows = "".join(
        f'<div class="pc-item"><div class="pc-item-main"><div class="pc-strong">{e(r.get("Company"))}</div>'
        f'<div class="pc-item-sub">{e(r.get("Role Title"))}</div><div class="pc-tag amber">{e(r.get("Status"))}</div></div>'
        f'<select class="pc-select" onchange="pcSet(this,{int(r.get("_row") or 0)},{e(json.dumps(r.get("Company") or ""))})">'
        f'<option value="">Set status</option>{opts}</select></div>' for r in needs) or '<div class="pc-empty">Nothing waiting on you.</div>'

    applying_rows = "".join(
        f'<div class="pc-item"><span class="pc-dot"></span><div class="pc-item-main"><div class="pc-strong">{e(r.get("Company"))}</div>'
        f'<div class="pc-item-sub"><a href="{e(r.get("Job URL"))}" target="_blank">{e(r.get("Role Title"))}</a></div></div></div>'
        for r in applying) or '<div class="pc-empty">Idle. Claude shows here while it applies.</div>'

    recent_rows = "".join(
        f'<div class="pc-item"><div class="pc-item-main"><div class="pc-strong">{e(r.get("Company"))}</div>'
        f'<div class="pc-item-sub">{e(r.get("Role Title"))}</div></div><div class="pc-when">{e(r.get("Date Applied"))}</div></div>'
        for r in recent)
    bars = "".join(f'<div class="pc-bar" title="Week of {w:%b %d}: {n}"><i>{n}</i><div style="height:{max(4, 100 * n // peak)}%"></div>'
                   f'<em>{w:%b %d}</em></div>' for w, n in weeks)
    resumes = "".join(f'<div class="pc-kv"><span>{e(k)}</span><b>{v}</b></div>' for k, v in by_resume.most_common())

    meta = (f'<span class="pc-meta">Response rate <b>{rate}</b></span><span class="pc-sep">|</span>'
            f'<span class="pc-meta">Interviews <b>{kinds["interview"] + kinds["offer"]}</b></span>')
    actions = (f'<span class="pc-updated">Updated {datetime.now():%H:%M}</span>'
               f'<button class="pc-btn" onclick="pcRefresh(true)">Refresh</button>'
               f'<a class="pc-btn" href="{e(sheet.view_url() or "#")}" target="_blank">Open sheet</a>')

    return STYLE + _header(meta, actions) + f"""
<div class="pc-live">
  <div class="pc-stats">{stats}</div>
  <div class="pc-cols">
    <section class="pc-panel pc-flex">
      <header><h3>Ready to apply</h3><span class="pc-count">{len(ready)}</span><span class="pc-hint">in scope, not yet applied · best fit first</span></header>
      <div class="pc-scroll"><table class="pc-table fixed"><colgroup><col style="width:14%"><col style="width:40%"><col style="width:18%">
        <col style="width:7%"><col style="width:9%"><col style="width:12%"></colgroup><thead><tr><th>Company</th><th>Role</th><th>Location</th>
        <th class="c">Days</th><th class="c">Fit</th><th class="c">CV</th></tr></thead><tbody>{ready_rows}</tbody></table></div>
    </section>
    <div class="pc-stack">
      <section class="pc-panel pc-now"><header><h3>Claude is applying</h3><span class="pc-count">{len(applying)}</span></header>
        <div class="pc-list">{applying_rows}</div></section>
      <section class="pc-panel pc-flex"><header><h3>Needs you</h3><span class="pc-count amber">{len(needs)}</span></header>
        <div class="pc-scroll pc-list">{need_rows}</div></section>
    </div>
    <div class="pc-stack">
      <section class="pc-panel"><header><h3>Applications per week</h3></header><div class="pc-bars">{bars}</div></section>
      <section class="pc-panel"><header><h3>Ready by resume</h3></header><div class="pc-list pc-pad-x">{resumes or '<div class="pc-empty">–</div>'}</div></section>
      <section class="pc-panel pc-flex"><header><h3>Latest applications</h3></header><div class="pc-scroll pc-list">{recent_rows}</div></section>
    </div>
  </div>
</div>
<script>
document.querySelectorAll('.pc-table.fixed td').forEach(td => td.title = td.textContent.trim());
const pcRes = {{PM:'Product Manager', AM:'Account Manager', BD:'Business Development Manager', 'S&O':'Strategy & Operations Manager', SCM:'Supply Chain Manager'}};
document.querySelectorAll('.pc-res').forEach(x => x.parentElement.title = (pcRes[x.textContent] || '') + ' resume');
async function pcSet(sel, row, company) {{
  if (!sel.value) return;
  sel.disabled = true;
  const r = await fetch('/api/sheet/status', {{method:'POST', headers:{{'Content-Type':'application/json'}},
    body: JSON.stringify({{row: row, company: company, status: sel.value}})}});
  const d = await r.json();
  if (d.ok) pcRefresh(true); else {{ sel.disabled = false; sel.value = ''; alert(d.error || 'Not saved'); }}
}}
function pcRefresh(fresh) {{
  fetch('/tab/live' + (fresh ? '?fresh=1' : '')).then(r => r.text()).then(h => {{
    if (activeTab !== 'live') return;
    const el = document.getElementById('content'); el.innerHTML = h;
    el.querySelectorAll('script').forEach(o => {{ const s = document.createElement('script'); s.textContent = o.textContent; document.head.appendChild(s).remove(); }});
  }});
}}
clearInterval(window.__pc); window.__pc = setInterval(() => {{ if (activeTab === 'live') pcRefresh(false); else clearInterval(window.__pc); }}, 60000);
</script>"""


@bp.post("/api/sheet/status")
def api_status():
    """Needs-you control: change one Job Tracker row's Status (exact row; refused if the company there differs)."""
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


# ── Applications ──────────────────────────────────────────────────────────────

@bp.get("/tab/applications")
def tab_applications():
    if _pin_required():
        return "Not authorised", 403
    if not sheet.configured():
        return _setup_box()
    try:
        apps, short = _load(request.args.get("fresh") == "1")
    except Exception as ex:
        return f'<div class="pc-panel pc-pad pc-err">Could not read the sheet: {e(ex)}</div>'

    items = [{"g": GROUP[kind(r.get("Status"))], "date": r.get("Date Applied"), "co": r.get("Company"), "role": r.get("Role Title"),
              "loc": r.get("Location"), "by": r.get("Applied By"), "status": r.get("Status"), "notes": (r.get("Notes") or "")[:160],
              "url": r.get("Job URL"), "k": kind(r.get("Status"))} for r in apps]
    items += [{"g": "Shortlisted", "date": r.get("Date Found"), "co": r.get("Company"), "role": r.get("Role Title"),
               "loc": r.get("Location"), "by": "Shortlist", "status": f"Shortlisted · fit {r.get('AI Fit') or r.get('Keyword Match %')}",
               "notes": (r.get("Resume") or "").replace("_Prapanch", " resume"), "url": r.get("Job URL"), "k": "short"}
              for r in short if (r.get("Status") or "") == "Shortlisted" and _in_scope(r)]
    for it in items:
        d = _date(it["date"])
        it["sort"] = d.isoformat() if d else "0000"
    counts = Counter(it["g"] for it in items)

    def row(it):
        role = f'<a href="{e(it["url"])}" target="_blank">{e(it["role"])}</a>' if (it["url"] or "").startswith("http") else e(it["role"])
        return (f'<tr data-g="{it["g"]}" data-d="{it["sort"]}"><td class="pc-nowrap pc-muted">{e(it["date"])}</td>'
                f'<td class="pc-strong">{e(it["co"])}</td><td>{role}</td><td class="pc-muted">{e(it["loc"])}</td>'
                f'<td class="pc-muted">{e(it["by"])}</td><td><span class="pc-tag {it["k"]}">{e(it["status"])}</span></td>'
                f'<td class="pc-muted pc-notes">{e(it["notes"])}</td></tr>')

    items.sort(key=lambda it: it["sort"], reverse=True)
    seg = "".join(f'<button class="pc-seg-btn{" on" if g == "All" else ""}" data-g="{g}" onclick="pcGroup(this)">{g} '
                  f'<span>{len(items) if g == "All" else counts[g]}</span></button>'
                  for g in ["All", "Applied", "Shortlisted", "Pending", "Rejected"])
    actions = f'<a class="pc-btn" href="{e(sheet.view_url() or "#")}" target="_blank">Open sheet</a>'
    return STYLE + _header("", actions) + f"""
<div class="pc-toolbar">
  <div class="pc-seg">{seg}</div>
  <input id="pcq" class="pc-search" placeholder="Search company, role, notes" oninput="pcFilter()">
  <button class="pc-btn" id="pcsort" onclick="pcSort()">By date ↓</button>
  <span class="pc-hint" id="pcc">{len(items)} shown</span>
</div>
<section class="pc-panel"><div class="pc-scroll pc-tall"><table class="pc-table fixed"><colgroup>
  <col style="width:9%"><col style="width:13%"><col style="width:23%"><col style="width:14%"><col style="width:9%"><col style="width:13%">
  <col style="width:19%"></colgroup><thead><tr><th>Date</th><th>Company</th><th>Role</th>
  <th>Location</th><th>Channel</th><th>Status</th><th>Notes</th></tr></thead><tbody id="pcb">{"".join(row(it) for it in items)}</tbody></table></div></section>
<script>
document.querySelectorAll('.pc-table.fixed td').forEach(td => td.title = td.textContent.trim());
let pcG = 'All', pcDesc = true;
function pcGroup(b) {{ pcG = b.dataset.g; document.querySelectorAll('.pc-seg-btn').forEach(x => x.classList.toggle('on', x === b)); pcFilter(); }}
function pcFilter() {{
  const q = document.getElementById('pcq').value.toLowerCase(); let n = 0;
  document.querySelectorAll('#pcb tr').forEach(tr => {{
    const ok = (pcG === 'All' || tr.dataset.g === pcG) && (!q || tr.textContent.toLowerCase().includes(q));
    tr.style.display = ok ? '' : 'none'; if (ok) n++; }});
  document.getElementById('pcc').textContent = n + ' shown';
}}
function pcSort() {{
  pcDesc = !pcDesc; const tb = document.getElementById('pcb');
  [...tb.rows].sort((a, b) => pcDesc ? b.dataset.d.localeCompare(a.dataset.d) : a.dataset.d.localeCompare(b.dataset.d)).forEach(r => tb.appendChild(r));
  document.getElementById('pcsort').textContent = 'By date ' + (pcDesc ? '↓' : '↑');
}}
</script>"""


STYLE = """<style>
.pc-live{display:flex;flex-direction:column;gap:14px;height:calc(100vh - 104px)}
.pc-stats{display:grid;grid-template-columns:repeat(7,1fr);gap:10px;flex:none}
.pc-stat{background:var(--surface);border:1px solid var(--border);border-radius:10px;padding:10px 14px;display:flex;flex-direction:column;gap:2px}
.pc-stat b{font-size:1.35rem;font-weight:650;letter-spacing:-.02em;color:var(--text)}
.pc-stat span{font-size:.72rem;color:var(--muted)}
.pc-stat.accent{border-color:#c7d2fe;background:#eef2ff}.pc-stat.accent b{color:var(--accent)}
.pc-stat.green{border-color:#bbf7d0;background:#f0fdf4}.pc-stat.green b{color:#15803d}
.pc-stat.amber{border-color:#fde68a;background:#fffbeb}.pc-stat.amber b{color:#b45309}
.pc-cols{display:grid;grid-template-columns:minmax(0,2fr) minmax(0,1fr) minmax(0,.8fr);gap:14px;flex:1;min-height:0}
.pc-stack{display:flex;flex-direction:column;gap:14px;min-height:0}
.pc-panel{background:var(--surface);border:1px solid var(--border);border-radius:12px;display:flex;flex-direction:column;min-height:0;overflow:hidden}
.pc-panel.pc-flex{flex:1}.pc-pad{padding:18px}.pc-pad-x{padding:0 14px 10px}
.pc-panel header{display:flex;align-items:center;gap:8px;padding:12px 14px 8px;flex:none}
.pc-panel h3{font-size:.84rem;font-weight:600;color:var(--text)}
.pc-count{background:#f1f5f9;color:var(--muted);border-radius:20px;padding:1px 8px;font-size:.72rem;font-weight:600}
.pc-count.amber{background:#fef3c7;color:#b45309}
.pc-hint{font-size:.74rem;color:var(--muted)}
.pc-scroll{overflow:auto;flex:1;min-height:0}.pc-tall{max-height:calc(100vh - 170px)}
.pc-table{width:100%;border-collapse:collapse;font-size:.79rem}
.pc-table th{position:sticky;top:0;background:var(--surface);text-align:left;font-weight:500;color:var(--muted);padding:7px 10px;border-bottom:1px solid var(--border);z-index:1}
.pc-table td{padding:7px 10px;border-bottom:1px solid #f1f5f9;vertical-align:top}
.pc-table tr:hover td{background:#f8fafc}.pc-table .c{text-align:center}
.pc-table a{color:var(--text);text-decoration:none}.pc-table a:hover{color:var(--accent)}
.pc-table.fixed{table-layout:fixed}.pc-table.fixed td{white-space:nowrap;overflow:hidden;text-overflow:ellipsis;vertical-align:middle}
.pc-strong{font-weight:600;color:var(--text)}.pc-muted{color:var(--muted)}.pc-nowrap{white-space:nowrap}
.pc-notes{max-width:280px;font-size:.74rem}
.pc-fit{background:#eef2ff;color:var(--accent);border-radius:6px;padding:1px 7px;font-weight:600;font-size:.75rem}
.pc-res{background:#f1f5f9;color:#334155;border-radius:6px;padding:1px 6px;font-size:.7rem;font-weight:600}
.pc-list{display:flex;flex-direction:column}
.pc-item{display:flex;align-items:center;gap:10px;padding:8px 14px;border-top:1px solid #f1f5f9;font-size:.78rem}
.pc-item-main{flex:1;min-width:0}.pc-item-sub{color:var(--muted);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.pc-item-sub a{color:var(--muted);text-decoration:none}
.pc-when{font-size:.72rem;color:var(--muted);white-space:nowrap}
.pc-tag{display:inline-block;margin-top:3px;border-radius:6px;padding:1px 7px;font-size:.7rem;background:#f1f5f9;color:#475569;white-space:nowrap;max-width:100%;overflow:hidden;text-overflow:ellipsis}
.pc-tag.amber,.pc-tag.needs,.pc-tag.other{background:#fef3c7;color:#92400e}.pc-tag.applied{background:#dbeafe;color:#1e40af}
.pc-tag.interview,.pc-tag.offer{background:#dcfce7;color:#166534}.pc-tag.rejected,.pc-tag.withdrawn{background:#fee2e2;color:#991b1b}
.pc-tag.short{background:#eef2ff;color:#4338ca}
.pc-select{width:auto!important;padding:4px 8px!important;font-size:.74rem!important;background:var(--surface)!important;flex:none}
.pc-empty{padding:14px;color:var(--muted);font-size:.78rem}
.pc-now{flex:none;max-height:30%}.pc-dot{width:8px;height:8px;border-radius:50%;background:#22c55e;flex:none;animation:pcp 1.2s infinite}
@keyframes pcp{50%{opacity:.25}}
.pc-bars{display:flex;align-items:flex-end;gap:6px;height:110px;padding:4px 14px 12px}
.pc-bar{flex:1;display:flex;flex-direction:column;justify-content:flex-end;align-items:center;height:100%;font-size:.64rem;color:var(--muted)}
.pc-bar div{width:100%;background:var(--accent);opacity:.85;border-radius:4px 4px 0 0}.pc-bar em{font-style:normal;margin-top:4px}.pc-bar i{font-style:normal}
.pc-kv{display:flex;justify-content:space-between;font-size:.78rem;padding:5px 0;border-top:1px solid #f1f5f9}
.pc-meta{font-size:.8rem;color:var(--muted)}.pc-meta b{color:var(--text)}.pc-sep{color:var(--border);margin:0 8px}
.pc-updated{font-size:.74rem;color:var(--muted)}
.pc-btn{padding:6px 12px;border:1px solid var(--border);border-radius:8px;background:var(--surface);color:var(--text);font-size:.78rem;font-weight:500;cursor:pointer;text-decoration:none;font-family:inherit}
.pc-btn:hover{background:#f8fafc}
.pc-toolbar{display:flex;align-items:center;gap:10px;margin-bottom:14px;flex-wrap:wrap}
.pc-seg{display:inline-flex;background:#f1f5f9;border-radius:10px;padding:3px;gap:2px}
.pc-seg-btn{border:none;background:none;padding:6px 12px;border-radius:8px;font-size:.8rem;color:var(--muted);cursor:pointer;font-family:inherit;font-weight:500}
.pc-seg-btn span{font-size:.7rem;margin-left:4px;color:#94a3b8}
.pc-seg-btn.on{background:var(--surface);color:var(--text);box-shadow:0 1px 2px rgba(15,23,42,.08)}
.pc-search{width:260px!important;padding:7px 11px!important;font-size:.8rem!important}
.pc-err{color:#b91c1c}
@media(max-width:1100px){.pc-live{height:auto}.pc-cols{grid-template-columns:1fr}.pc-stats{grid-template-columns:repeat(4,1fr)}
  .pc-panel.pc-flex{max-height:480px}}
@media(max-width:640px){.pc-stats{grid-template-columns:repeat(2,1fr)}.pc-search{width:100%!important}}
</style>"""
