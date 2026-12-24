"""Automated tests for Feature 29: Original Scan History Dashboard & Extension UI.

Exercises:
- `frontend/js/history.js` (vanilla JS equivalent of original `ScanHistory.jsx`)
- `extension/popup.js` (`getWebsiteKey`, `loadScanHistory`, `displayHistory`, `deleteWebsiteHistory`)
using a lightweight Node.js DOM harness and identical database fixtures, plus isolated
FastAPI + SQLAlchemy tests for retrieval, repeated-scan update (duplicate prevention),
and deletion (`GET /api/history`, `DELETE /api/history/{id}`).
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.config import Settings
from backend.database.base import Base
from backend.database.session import get_db
from backend.main import create_app
from backend.services.history_service import ScanHistoryService

PROJECT_ROOT = Path(__file__).resolve().parent.parent
FRONTEND_HISTORY_JS = PROJECT_ROOT / "frontend" / "js" / "history.js"
FRONTEND_CHARTS_JS = PROJECT_ROOT / "frontend" / "js" / "charts.js"
EXT_DIR = PROJECT_ROOT / "extension"
POPUP_JS = EXT_DIR / "popup.js"
POPUP_HTML = EXT_DIR / "popup.html"


def _run_node(script: str) -> dict:
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node.js not available")
    proc = subprocess.run([node, "-e", script], capture_output=True, text=True, check=True)
    return json.loads(proc.stdout)


DB_FIXTURE = [
    {
        "id": 1,
        "websiteUrl": "https://www.example.com",
        "totalCookies": 4,
        "lowRiskCookies": 2,
        "mediumRiskCookies": 1,
        "highRiskCookies": 1,
        "scannedAt": "2026-12-20T10:00:00",
    },
    {
        "id": 2,
        "websiteUrl": "https://example.com",
        "totalCookies": 2,
        "lowRiskCookies": 2,
        "mediumRiskCookies": 0,
        "highRiskCookies": 0,
        "scannedAt": "2026-12-22T12:30:00",
    },
    {
        "id": 3,
        "websiteUrl": "https://zero.example.org",
        "totalCookies": 0,
        "lowRiskCookies": 0,
        "mediumRiskCookies": 0,
        "highRiskCookies": 0,
        "scannedAt": "2026-12-21T08:15:00",
    },
    {
        "id": 4,
        "websiteUrl": "https://news.test",
        "totalCookies": 3,
        "lowRiskCookies": 1,
        "mediumRiskCookies": 1,
        "highRiskCookies": 1,
        "scannedAt": None,
    },
]


def test_history_syntax_and_extension_html_elements() -> None:
    node = shutil.which("node")
    if node is not None:
        for path in (FRONTEND_HISTORY_JS, POPUP_JS):
            proc = subprocess.run([node, "--check", str(path)], capture_output=True, text=True)
            assert proc.returncode == 0, f"Syntax error in {path.name}: {proc.stderr}"

    html = POPUP_HTML.read_text(encoding="utf-8")
    for required_id in (
        'id="historyTab"',
        'id="historyView"',
        'id="refreshHistoryBtn"',
        'id="historyStats"',
        'id="historyStatus"',
        'id="historyResults"',
    ):
        assert required_id in html
    assert "↻ Refresh" in html
    assert "View the latest privacy analysis of each website." in html


def test_web_history_dashboard_sort_empty_refresh_delete_confirm_and_errors() -> None:
    history_src = FRONTEND_HISTORY_JS.read_text(encoding="utf-8")
    charts_src = FRONTEND_CHARTS_JS.read_text(encoding="utf-8")

    script = f"""
const listeners = new WeakMap();
class FakeNode {{
  constructor(tag) {{
    this.tagName = tag.toUpperCase();
    this._classSet = new Set();
    this.classList = {{
      add: (c) => {{ this._classSet.add(c); }},
      contains: (c) => this._classSet.has(c),
    }};
    this.children = [];
    this._text = '';
    this.disabled = false;
    this.type = '';
  }}
  get className() {{ return [...this._classSet].join(' '); }}
  set className(v) {{ this._classSet = new Set(String(v || '').split(/\\s+/).filter(Boolean)); }}
  get textContent() {{
    if (this.children.length === 0) return this._text;
    return this._text + this.children.map(c => c.textContent).join('');
  }}
  set textContent(v) {{ this._text = v == null ? '' : String(v); this.children = []; }}
  append(...nodes) {{
    for (const n of nodes) this.children.push(typeof n === 'string' ? Object.assign(new FakeNode('#text'), {{ textContent: n }}) : n);
  }}
  appendChild(n) {{ this.append(n); return n; }}
  replaceChildren(...nodes) {{ this.children = []; this._text = ''; this.append(...nodes); }}
  addEventListener(type, fn) {{
    const map = listeners.get(this) || {{}};
    map[type] = fn;
    listeners.set(this, map);
  }}
  async dispatch(type, event = {{}}) {{
    const map = listeners.get(this) || {{}};
    if (map[type]) await map[type](event);
  }}
  findAll(pred, out = []) {{
    if (pred(this)) out.push(this);
    for (const c of this.children) if (c instanceof FakeNode) c.findAll(pred, out);
    return out;
  }}
}}

let confirmResult = true;
const confirmPrompts = [];
const fetchCalls = [];
let nextFetchImpl = async () => ({{ ok: true, json: async () => [] }});

global.window = {{
  confirm: (msg) => {{ confirmPrompts.push(msg); return confirmResult; }},
}};
global.document = {{
  createElement: (tag) => new FakeNode(tag),
  createTextNode: (t) => Object.assign(new FakeNode('#text'), {{ textContent: t }}),
}};
global.fetch = async (url, opts) => {{
  fetchCalls.push({{ url, method: (opts && opts.method) || 'GET' }});
  return nextFetchImpl(url, opts);
}};

{charts_src}
{history_src}

(async () => {{
  const root = new FakeNode('section');
  const controller = window.CookieLensHistory.mount(root);

  const heading = root.findAll(n => n.tagName === 'H2')[0].textContent;
  const subtitle = root.findAll(n => n.tagName === 'P')[0].textContent;
  const refreshBtn = root.findAll(n => n.tagName === 'BUTTON')[0];

  // 1) Loading state + sorted fixture load (null scannedAt does not crash)
  let resolveLoad;
  nextFetchImpl = () => new Promise(res => {{ resolveLoad = res; }});
  const loadPromise = controller.loadHistory();
  const loadingText = root.findAll(n => n.className === 'loading')[0]?.textContent || '';
  const refreshDisabledWhileLoading = refreshBtn.disabled;
  resolveLoad({{ ok: true, json: async () => ({json.dumps(DB_FIXTURE)}) }});
  await loadPromise;

  const loadedCards = root.findAll(n => n.className === 'cookie-card');
  const loadedUrls = loadedCards.map(c => c.findAll(n => n.tagName === 'H3')[0].textContent);
  const firstCardStats = loadedCards[0].findAll(n => n.classList.contains('stat')).map(s => s.textContent);
  const lastCardDate = loadedCards[loadedCards.length - 1].findAll(n => n.className === 'history-footer')[0].findAll(n => n.tagName === 'P')[0].textContent;
  const hasRiskBar = root.findAll(n => n.className === 'history-risk-bar').length > 0;

  // 2) Cancel delete confirmation makes zero DELETE calls
  const callsBeforeCancel = fetchCalls.length;
  confirmResult = false;
  await loadedCards[0].findAll(n => n.className === 'delete-btn')[0].dispatch('click');
  const deleteCallsAfterCancel = fetchCalls.length - callsBeforeCancel;

  // 3) Confirm delete removes item and calls DELETE /api/history/<id>
  confirmResult = true;
  nextFetchImpl = async () => ({{ ok: true, status: 204 }});
  await loadedCards[0].findAll(n => n.className === 'delete-btn')[0].dispatch('click');
  const lastDeleteCall = fetchCalls[fetchCalls.length - 1];
  const countAfterDelete = root.findAll(n => n.className === 'cookie-card').length;

  // 4) Delete HTTP error shows message and keeps remaining records
  nextFetchImpl = async () => ({{ ok: false, status: 500 }});
  await root.findAll(n => n.className === 'delete-btn')[0].dispatch('click');
  const deleteError = root.findAll(n => n.className === 'error')[0]?.textContent || '';

  // 5) Refresh button reloads empty history
  nextFetchImpl = async () => ({{ ok: true, json: async () => [] }});
  await refreshBtn.dispatch('click');
  const emptyText = root.findAll(n => n.tagName === 'P').map(p => p.textContent);

  // 6) Load error
  nextFetchImpl = async () => ({{ ok: false, status: 503 }});
  await refreshBtn.dispatch('click');
  const loadError = root.findAll(n => n.className === 'error')[0]?.textContent || '';

  console.log(JSON.stringify({{
    heading,
    subtitle,
    refreshLabel: refreshBtn.textContent,
    loadingText,
    refreshDisabledWhileLoading,
    loadedUrls,
    firstCardStats,
    lastCardDate,
    hasRiskBar,
    confirmPrompts,
    deleteCallsAfterCancel,
    lastDeleteCall,
    countAfterDelete,
    deleteError,
    emptyText,
    loadError,
  }}));
}})();
"""
    res = _run_node(script)

    assert res["heading"] == "Scan History"
    assert res["subtitle"] == "View and manage your previous website scans."
    assert res["refreshLabel"] == "Refresh"
    assert res["loadingText"] == "Processing... Please wait."
    assert res["refreshDisabledWhileLoading"] is True

    # Sorted descending by scannedAt string; null sorts last without crashing
    assert res["loadedUrls"] == [
        "https://example.com",
        "https://zero.example.org",
        "https://www.example.com",
        "https://news.test",
    ]
    assert res["firstCardStats"] == [
        "Total Cookies2",
        "Low Risk2",
        "Medium Risk0",
        "High Risk0",
    ]
    assert res["lastCardDate"] == "Scanned at: Unknown"
    assert res["hasRiskBar"] is False  # Not present in original React ScanHistory.jsx

    assert res["confirmPrompts"][0] == "Are you sure you want to delete this scan?"
    assert res["deleteCallsAfterCancel"] == 0
    assert res["lastDeleteCall"] == {"url": "/api/history/2", "method": "DELETE"}
    assert res["countAfterDelete"] == 3
    assert res["deleteError"] == "Unable to delete scan"
    assert "No scan history available." in res["emptyText"]
    assert res["loadError"] == "Unable to retrieve scan history"


def test_extension_history_dedupe_stats_risk_bars_delete_all_and_malformed_url() -> None:
    source = POPUP_JS.read_text(encoding="utf-8")
    start_idx = source.index("function getWebsiteKey(url)")
    end_idx = source.index("// ==========================================\n// PERSISTENT COOKIE SCAN RESULTS")
    history_funcs_js = source[start_idx:end_idx]

    script = f"""
const listeners = new WeakMap();
class FakeNode {{
  constructor(tag) {{
    this.tagName = tag.toUpperCase();
    this._classSet = new Set();
    this.classList = {{
      add: (c) => {{ this._classSet.add(c); }},
      contains: (c) => this._classSet.has(c),
    }};
    this.children = [];
    this._text = '';
    this._innerHTML = '';
    this.style = {{}};
    this.disabled = false;
  }}
  get className() {{ return [...this._classSet].join(' '); }}
  set className(v) {{ this._classSet = new Set(String(v || '').split(/\\s+/).filter(Boolean)); }}
  get innerHTML() {{ return this._innerHTML; }}
  set innerHTML(v) {{ this._innerHTML = String(v); this.children = []; this._text = ''; }}
  get textContent() {{
    if (this.children.length === 0) return this._text;
    return this._text + this.children.map(c => c.textContent).join('');
  }}
  set textContent(v) {{ this._text = v == null ? '' : String(v); this.children = []; this._innerHTML = ''; }}
  append(...nodes) {{
    for (const n of nodes) this.children.push(typeof n === 'string' ? Object.assign(new FakeNode('#text'), {{ textContent: n }}) : n);
  }}
  appendChild(n) {{ this.append(n); return n; }}
  replaceChildren(...nodes) {{ this.children = []; this._text = ''; this._innerHTML = ''; this.append(...nodes); }}
  addEventListener(type, fn) {{
    const map = listeners.get(this) || {{}};
    map[type] = fn;
    listeners.set(this, map);
  }}
  async dispatch(type, event = {{}}) {{
    const map = listeners.get(this) || {{}};
    if (map[type]) await map[type](event);
  }}
  findAll(pred, out = []) {{
    if (pred(this)) out.push(this);
    for (const c of this.children) if (c instanceof FakeNode) c.findAll(pred, out);
    return out;
  }}
}}

const byId = {{
  historyStatus: new FakeNode('p'),
  refreshHistoryBtn: new FakeNode('button'),
  historyStats: new FakeNode('div'),
  historyResults: new FakeNode('div'),
}};

let confirmResult = true;
const confirmPrompts = [];
const fetchCalls = [];
let dbRows = {json.dumps(DB_FIXTURE)};
let failNextLoad = false;

global.document = {{
  getElementById: (id) => byId[id],
  createElement: (tag) => new FakeNode(tag),
}};
global.confirm = (msg) => {{ confirmPrompts.push(msg); return confirmResult; }};
global.console = {{ log: console.log.bind(console), error: () => {{}} }};
global.fetch = async (url, opts) => {{
  const method = (opts && opts.method) || 'GET';
  fetchCalls.push({{ url, method }});
  if (method === 'GET') {{
    if (failNextLoad) return {{ ok: false, status: 500 }};
    return {{ ok: true, json: async () => dbRows.map(r => ({{ ...r }})) }};
  }}
  if (method === 'DELETE') {{
    const id = Number(url.split('/').pop());
    dbRows = dbRows.filter(r => r.id !== id);
    return {{ ok: true, status: 204 }};
  }}
  return {{ ok: false, status: 400 }};
}};

{history_funcs_js}

(async () => {{
  // 1) Malformed URL handled safely by getWebsiteKey
  const malformedKey = getWebsiteKey('not-a-valid-url');
  const wwwKey = getWebsiteKey('https://www.Example.COM/path');

  // 2) Load & deduplicate (www.example.com and example.com collapse to latest record id=2)
  await loadScanHistory();
  const statusAfterLoad = byId.historyStatus.textContent;
  const statsHtml = byId.historyStats.innerHTML;
  const cards = byId.historyResults.findAll(n => n.className === 'history-card');
  const sites = cards.map(c => c.findAll(n => n.tagName === 'H3')[0].textContent);
  const zeroBarWidths = cards[1].findAll(n => n.className === 'history-risk-bar')[0].children.map(seg => seg.style.width);
  const latestBarWidths = cards[0].findAll(n => n.className === 'history-risk-bar')[0].children.map(seg => seg.style.width);

  // 3) Delete example.com deletes BOTH matching records (id=1 and id=2)
  const callsBeforeDelete = fetchCalls.length;
  await cards[0].findAll(n => n.className === 'delete-history-btn')[0].dispatch('click');
  await new Promise(r => setTimeout(r, 20));
  const deleteCalls = fetchCalls.slice(callsBeforeDelete).filter(c => c.method === 'DELETE').map(c => c.url);
  const sitesAfterDelete = byId.historyResults.findAll(n => n.className === 'history-card').map(c => c.findAll(n => n.tagName === 'H3')[0].textContent);

  // 4) Empty history state
  dbRows = [];
  await loadScanHistory();
  const emptyMsg = byId.historyResults.textContent;

  // 5) Backend load failure
  failNextLoad = true;
  await loadScanHistory();
  const loadError = {{
    className: byId.historyStatus.className,
    text: byId.historyStatus.textContent,
    refreshDisabled: byId.refreshHistoryBtn.disabled,
  }};

  console.log(JSON.stringify({{
    malformedKey,
    wwwKey,
    statusAfterLoad,
    statsHtml,
    sites,
    zeroBarWidths,
    latestBarWidths,
    confirmPrompts,
    deleteCalls,
    sitesAfterDelete,
    emptyMsg,
    loadError,
  }}));
}})();
"""
    res = _run_node(script)

    assert res["malformedKey"] == "not-a-valid-url"
    assert res["wwwKey"] == "example.com"
    assert res["statusAfterLoad"] == "3 unique websites found"
    assert res["sites"] == ["example.com", "zero.example.org", "news.test"]
    # Latest scan counts: example.com(2 low,0 med,0 high) + zero(0) + news.test(3 total, 1 high)
    assert "3" in res["statsHtml"]  # Websites Scanned
    assert "5" in res["statsHtml"]  # Cookies in Latest Scans (2 + 0 + 3)
    assert "1" in res["statsHtml"]  # High Risk Cookies (0 + 0 + 1)
    # Zero-cookie bar avoids division by zero
    assert res["zeroBarWidths"] == ["0%", "0%", "0%"]
    assert res["latestBarWidths"] == ["100%", "0%", "0%"]
    assert res["confirmPrompts"] == ["Delete all saved scan records for example.com?"]
    assert sorted(res["deleteCalls"]) == [
        "http://localhost:8080/api/history/1",
        "http://localhost:8080/api/history/2",
    ]
    assert res["sitesAfterDelete"] == ["zero.example.org", "news.test"]
    assert res["emptyMsg"] == "No scan history available. Scan a website first."
    assert res["loadError"] == {
        "className": "error",
        "text": "Unable to load history",
        "refreshDisabled": False,
    }


def test_history_api_repeat_scan_updates_without_duplicate_and_deletes() -> None:
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    TestingSession = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)

    app = create_app(Settings(app_env="test", log_level="WARNING"))

    def _override_db():
        session = TestingSession()
        try:
            yield session
        finally:
            session.close()

    app.dependency_overrides[get_db] = _override_db

    service = ScanHistoryService()
    with TestingSession() as session:
        service.save_history(
            session,
            "https://example.com/page-a?x=1",
            [{"riskLevel": "Low"}, {"riskLevel": "High"}],
        )
        # Repeat scan for same origin updates existing record instead of duplicating
        service.save_history(
            session,
            "https://example.com/page-b",
            [{"riskLevel": "Low"}, {"riskLevel": "Medium"}, {"riskLevel": "High"}],
        )

    with TestClient(app) as client:
        rows = client.get("/api/history").json()
        assert len(rows) == 1
        assert rows[0]["websiteUrl"] == "https://example.com"
        assert rows[0]["totalCookies"] == 3
        assert rows[0]["lowRiskCookies"] == 1
        assert rows[0]["mediumRiskCookies"] == 1
        assert rows[0]["highRiskCookies"] == 1

        record_id = rows[0]["id"]
        del_resp = client.delete(f"/api/history/{record_id}")
        assert del_resp.status_code == 204
        assert client.get("/api/history").json() == []

    engine.dispose()
