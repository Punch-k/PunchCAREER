/**
 * Job tracker sheet bridge (Apps Script web app) for .claude/scripts/source_jobs.py
 * ================================================================================
 * Set up once (about 3 minutes):
 *   1. Open the "Job tracker" Google Sheet -> Extensions -> Apps Script. Replace the editor contents with this file.
 *   2. Choose the function "setup" in the toolbar -> Run -> approve access. It creates the Shortlist tab and a secret
 *      token (shown in the Execution log; also kept in Project Settings -> Script properties).
 *   3. Deploy -> New deployment -> type "Web app" -> Execute as: Me -> Who has access: Anyone -> Deploy.
 *   4. Create tracking/sheet_bridge.json in Claude - Recruit:  {"url": "<the /exec link>", "token": "<the token>"}
 *      and set the same two values on Render as SHEET_WEBAPP_URL and SHEET_TOKEN.
 * Existing tabs are only read, except: Shortlist (script-owned) and Job Tracker status updates sent by Claude.
 *
 * GET  ?token=..&tab=Shortlist           -> {ok, rows:[{header: value, _row: n}]}
 * POST {token, tab, rows:[{...}]}        -> appends rows whose Job URL is not already in that tab (creates the tab if missing)
 * POST {token, tab, row:{...}}           -> updates the row with the same Job URL (or Company + Role Title), else appends
 */

function token_() { return PropertiesService.getScriptProperties().getProperty('TOKEN') || '__unset__'; }

function setup() {
  const props = PropertiesService.getScriptProperties();
  if (!props.getProperty('TOKEN')) props.setProperty('TOKEN', Utilities.getUuid().replace(/-/g, '') + Utilities.getUuid().replace(/-/g, ''));
  tab_('Shortlist', true);
  Logger.log('TOKEN = ' + props.getProperty('TOKEN'));
}
const SHORTLIST_COLUMNS = ['Date Found', 'Company', 'Role Title', 'Location', 'Days Posted', 'Keyword Match %', 'Resume',
                           'Years Asked', 'Flags', 'Job URL', 'Status', 'Source', 'AI Fit', 'AI Reason'];

function json_(o) { return ContentService.createTextOutput(JSON.stringify(o)).setMimeType(ContentService.MimeType.JSON); }

function tab_(name, create) {
  const ss = SpreadsheetApp.getActiveSpreadsheet();
  let sh = name ? ss.getSheetByName(name) : ss.getSheets()[0];
  if (!sh && name === 'Job Tracker') sh = ss.getSheets()[0];
  if (!sh && create) {
    sh = ss.insertSheet(name);
    sh.appendRow(SHORTLIST_COLUMNS);
    sh.getRange(1, 1, 1, SHORTLIST_COLUMNS.length).setFontWeight('bold');
    sh.setFrozenRows(1);
  }
  return sh;
}

function header_(sh) {   // header = first row containing "Company" (the tracker has a title row above it)
  const n = Math.max(1, Math.min(10, sh.getLastRow()));
  const top = sh.getRange(1, 1, n, Math.max(1, sh.getLastColumn())).getValues();
  for (let i = 0; i < top.length; i++) if (top[i].indexOf('Company') !== -1) return { row: i + 1, names: top[i].map(String) };
  return { row: 1, names: top[0].map(String) };
}

function data_(sh, h) {
  const last = sh.getLastRow();
  return last > h.row ? sh.getRange(h.row + 1, 1, last - h.row, h.names.length).getDisplayValues() : [];
}

function doGet(e) {
  if ((e.parameter.token || '') !== token_()) return json_({ ok: false, error: 'bad token' });
  const sh = tab_(e.parameter.tab, false);
  if (!sh) return json_({ ok: true, rows: [] });
  const h = header_(sh);
  const rows = data_(sh, h).map((r, i) => { const o = { _row: h.row + 1 + i }; h.names.forEach((n, k) => { if (n) o[n] = r[k]; }); return o; })
                           .filter(o => (o.Company || '').trim());
  return json_({ ok: true, rows: rows });
}

function doPost(e) {
  const body = JSON.parse(e.postData.contents || '{}');
  if (body.token !== token_()) return json_({ ok: false, error: 'bad token' });
  const lock = LockService.getScriptLock(); lock.waitLock(20000);
  try {
    const sh = tab_(body.tab, true); const h = header_(sh); const data = data_(sh, h);
    const urlCol = h.names.indexOf('Job URL'), coCol = h.names.indexOf('Company'), tiCol = h.names.indexOf('Role Title');
    const toRow = o => h.names.map(n => (o[n] !== undefined ? o[n] : ''));
    if (body.rows) {                                   // batch append, skipping Job URLs already present
      const have = new Set(data.map(r => urlCol >= 0 ? r[urlCol] : ''));
      const add = body.rows.filter(o => o['Job URL'] && !have.has(o['Job URL'])).map(toRow);
      if (add.length) sh.getRange(sh.getLastRow() + 1, 1, add.length, h.names.length).setValues(add);
      return json_({ ok: true, appended: add.length });
    }
    const row = body.row || {};
    const realUrl = u => u && /^https?:/i.test(u);          // 'N/A' never counts as a match
    let target = 0;
    if (body._row) {                                    // exact row (from a read), only if the company still matches
      const i = Number(body._row) - h.row - 1;
      if (i >= 0 && i < data.length && data[i][coCol] === row['Company']) target = Number(body._row);
      else return json_({ ok: false, error: 'row moved or company mismatch; nothing changed' });
    }
    for (let i = 0; i < data.length && !target; i++) {
      const r = data[i];
      if ((realUrl(row['Job URL']) && urlCol >= 0 && r[urlCol] === row['Job URL']) ||
          (row['Company'] && r[coCol] === row['Company'] && r[tiCol] === row['Role Title'])) target = h.row + 1 + i;
    }
    if (target) {
      h.names.forEach((n, k) => { if (n && row[n] !== undefined && row[n] !== '') sh.getRange(target, k + 1).setValue(row[n]); });
      return json_({ ok: true, updated: target });
    }
    sh.appendRow(toRow(row));
    return json_({ ok: true, appended: 1 });
  } finally { lock.releaseLock(); }
}
