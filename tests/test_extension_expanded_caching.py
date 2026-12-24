"""Automated tests for Feature 30: Expanded Extension Dashboard & Persistent Caching.

Executes the actual functions from `extension/popup.js` in Node.js with mocked Chrome
extension APIs (`chrome.storage.local`, `chrome.storage.session`, `chrome.runtime`,
`chrome.windows`) and a lightweight DOM stub.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
EXT_DIR = PROJECT_ROOT / "extension"
POPUP_JS = EXT_DIR / "popup.js"
MANIFEST_JSON = EXT_DIR / "manifest.json"


def _run_node(script: str) -> dict:
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node.js not available")
    proc = subprocess.run([node, "-e", script], capture_output=True, text=True, check=True)
    return json.loads(proc.stdout)


def test_expanded_manifest_permissions_and_js_syntax() -> None:
    manifest = json.loads(MANIFEST_JSON.read_text(encoding="utf-8"))
    assert manifest["manifest_version"] == 3
    assert "storage" in manifest["permissions"]
    assert "activeTab" in manifest["permissions"]
    assert manifest["host_permissions"] == ["http://localhost:8080/*"]

    node = shutil.which("node")
    if node is not None:
        proc = subprocess.run([node, "--check", str(POPUP_JS)], capture_output=True, text=True)
        assert proc.returncode == 0, f"Syntax error in popup.js: {proc.stderr}"


def test_persistent_caching_origin_isolation_and_delete_cleanup() -> None:
    source = POPUP_JS.read_text(encoding="utf-8")
    # Reuse actual getWebsiteKey, deleteWebsiteHistory, getScanStorageKey, saveScanResults, restoreScanResults
    start_idx = source.index("function getWebsiteKey(url)")
    end_idx = source.index("// ==========================================\n// USER-FRIENDLY ERROR HANDLING")
    extracted = source[start_idx:end_idx]

    script = f"""
const localStore = new Map();
const sessionStore = new Map();
const removedLocalKeys = [];
const removedSessionKeys = [];
const fetchCalls = [];

let failDelete = false;
let dbRows = [
  {{ id: 10, websiteUrl: 'https://www.example.com', totalCookies: 1, lowRiskCookies: 1, mediumRiskCookies: 0, highRiskCookies: 0, scannedAt: '2026-12-20T10:00:00' }},
  {{ id: 11, websiteUrl: 'https://example.com', totalCookies: 2, lowRiskCookies: 2, mediumRiskCookies: 0, highRiskCookies: 0, scannedAt: '2026-12-22T10:00:00' }},
  {{ id: 12, websiteUrl: 'https://other.org', totalCookies: 1, lowRiskCookies: 0, mediumRiskCookies: 1, highRiskCookies: 0, scannedAt: '2026-12-21T10:00:00' }},
];

class FakeNode {{
  constructor(tag) {{
    this.tagName = tag.toUpperCase();
    this.className = '';
    this.textContent = '';
    this.hidden = false;
    this.disabled = false;
    this.children = [];
    this.style = {{}};
    this.innerHTML = '';
  }}
  append(...nodes) {{ this.children.push(...nodes); }}
  appendChild(n) {{ this.children.push(n); return n; }}
  replaceChildren(...nodes) {{ this.children = [...nodes]; this.textContent = ''; this.innerHTML = ''; }}
  addEventListener() {{}}
}}

const byId = {{
  historyStatus: new FakeNode('p'),
  refreshHistoryBtn: new FakeNode('button'),
  historyStats: new FakeNode('div'),
  historyResults: new FakeNode('div'),
}};

let currentUrl = 'https://example.com';
let scannedCookies = null;
const dashboardBtn = new FakeNode('button');
const welcome = new FakeNode('div');
const statusEl = new FakeNode('p');
const scanBtn = new FakeNode('button');
let displayedCookies = null;

function displayResults(cookies) {{
  displayedCookies = cookies;
}}

global.document = {{
  getElementById: (id) => byId[id],
  createElement: (tag) => new FakeNode(tag),
}};
global.confirm = () => true;
global.console = {{ log: console.log.bind(console), error: () => {{}} }};
global.chrome = {{
  storage: {{
    local: {{
      set: async (obj) => {{ for (const [k, v] of Object.entries(obj)) localStore.set(k, v); }},
      get: async (key) => (localStore.has(key) ? {{ [key]: localStore.get(key) }} : {{}}),
      remove: async (keys) => {{
        const list = Array.isArray(keys) ? keys : [keys];
        for (const k of list) {{ removedLocalKeys.push(k); localStore.delete(k); }}
      }},
    }},
    session: {{
      set: async (obj) => {{ for (const [k, v] of Object.entries(obj)) sessionStore.set(k, v); }},
      get: async (key) => (sessionStore.has(key) ? {{ [key]: sessionStore.get(key) }} : {{}}),
      remove: async (keys) => {{
        const list = Array.isArray(keys) ? keys : [keys];
        for (const k of list) {{ removedSessionKeys.push(k); sessionStore.delete(k); }}
      }},
    }},
  }},
}};
global.fetch = async (url, opts) => {{
  const method = (opts && opts.method) || 'GET';
  fetchCalls.push({{ url, method }});
  if (method === 'GET') return {{ ok: true, json: async () => dbRows.map(r => ({{ ...r }})) }};
  if (method === 'DELETE') {{
    if (failDelete) return {{ ok: false, status: 500 }};
    const id = Number(url.split('/').pop());
    dbRows = dbRows.filter(r => r.id !== id);
    return {{ ok: true, status: 204 }};
  }}
  return {{ ok: false, status: 400 }};
}};

{extracted}

(async () => {{
  // 1) Key format & save
  const key = getScanStorageKey('https://example.com/some/path?a=1');
  await saveScanResults('https://example.com', [{{ name: 'sessionid', riskLevel: 'Low' }}]);
  const savedFirst = localStore.get(key);

  // 2) Update cache on rescan
  await saveScanResults('https://example.com', [{{ name: 'IDE', riskLevel: 'High' }}, {{ name: '_ga', riskLevel: 'Medium' }}]);
  const savedUpdated = localStore.get(key);

  // 3) Restore on popup reopen (zero fetch calls!)
  const fetchBeforeRestore = fetchCalls.length;
  const restored = await restoreScanResults('https://example.com');
  const restoreState = {{
    restored,
    fetchDelta: fetchCalls.length - fetchBeforeRestore,
    displayedCount: displayedCookies ? displayedCookies.length : -1,
    statusText: statusEl.textContent,
    scanBtnText: scanBtn.textContent,
    dashboardDisabled: dashboardBtn.disabled,
    welcomeHidden: welcome.hidden,
  }};

  // 4) Cross-website isolation: different target origin rejected
  displayedCookies = null;
  const crossOriginResult = await restoreScanResults('https://other.org');

  // 5) Tampered cache entry whose savedScan.url belongs to another origin rejected
  localStore.set('cookielens_scan_https://example.com', {{
    url: 'https://evil.example',
    cookies: [{{ name: 'evil', riskLevel: 'High' }}],
    scannedAt: '2026-12-24T12:00:00Z',
  }});
  const tamperedResult = await restoreScanResults('https://example.com');

  // 6) Seed valid caches for example.com, www.example.com, other.org + session latestScan
  await saveScanResults('https://example.com', [{{ name: 'a' }}]);
  await saveScanResults('https://www.example.com', [{{ name: 'b' }}]);
  await saveScanResults('https://other.org', [{{ name: 'c' }}]);
  await chrome.storage.session.set({{ latestScan: {{ url: 'https://www.example.com', cookies: [{{ name: 'b' }}] }} }});

  // 7) Failed backend delete MUST NOT wipe local cache
  failDelete = true;
  await deleteWebsiteHistory('https://example.com', new FakeNode('button'));
  const keptAfterFailedDelete = localStore.has('cookielens_scan_https://example.com') && localStore.has('cookielens_scan_https://www.example.com');

  // 8) Successful backend delete removes BOTH example.com + www.example.com caches and matching session latestScan, preserving other.org
  failDelete = false;
  await deleteWebsiteHistory('https://example.com', new FakeNode('button'));

  console.log(JSON.stringify({{
    key,
    savedFirstKeys: Object.keys(savedFirst).sort(),
    savedFirstCount: savedFirst.cookies.length,
    savedUpdatedCount: savedUpdated.cookies.length,
    restoreState,
    crossOriginResult,
    tamperedResult,
    keptAfterFailedDelete,
    removedLocalKeys: removedLocalKeys.sort(),
    removedSessionKeys,
    remainingLocalKeys: [...localStore.keys()],
    hasSessionLatestScan: sessionStore.has('latestScan'),
  }}));
}})();
"""
    res = _run_node(script)

    assert res["key"] == "cookielens_scan_https://example.com"
    assert res["savedFirstKeys"] == ["cookies", "scannedAt", "url"]
    assert res["savedFirstCount"] == 1
    assert res["savedUpdatedCount"] == 2

    assert res["restoreState"]["restored"] is True
    assert res["restoreState"]["fetchDelta"] == 0
    assert res["restoreState"]["displayedCount"] == 2
    assert res["restoreState"]["statusText"].startswith("Saved scan: ")
    assert res["restoreState"]["scanBtnText"] == "Scan Again"
    assert res["restoreState"]["dashboardDisabled"] is False
    assert res["restoreState"]["welcomeHidden"] is True

    assert res["crossOriginResult"] is False
    assert res["tamperedResult"] is False

    assert res["keptAfterFailedDelete"] is True
    assert res["removedLocalKeys"] == [
        "cookielens_scan_https://example.com",
        "cookielens_scan_https://www.example.com",
    ]
    assert res["removedSessionKeys"] == ["latestScan"]
    assert res["remainingLocalKeys"] == ["cookielens_scan_https://other.org"]
    assert res["hasSessionLatestScan"] is False


def test_expand_analysis_handoff_and_expanded_window_restore_without_rescanning() -> None:
    source = POPUP_JS.read_text(encoding="utf-8")
    # Assert key expanded-mode & handoff mechanics directly from popup.js
    assert "new URLSearchParams(location.search)" in source
    assert ".get('expanded') === 'true'" in source
    assert "document.body.classList.add('expanded')" in source
    assert "dashboardBtn.hidden = true" in source
    assert "chrome.storage.session.get('latestScan')" in source
    assert "chrome.storage.session.set({" in source
    assert "latestScan: {" in source
    assert "url: chrome.runtime.getURL(" in source
    assert "'popup.html?expanded=true'" in source
    assert "type: 'popup'," in source
    assert "state: 'maximized'" in source
    assert "if (expandedMode) {" in source
    assert "initializePolicyDashboard()" in source

    # Execute the actual Expand Analysis button handler & verify zero fetch calls
    handler_start = source.index("dashboardBtn.addEventListener('click', async function () {")
    handler_end = source.index("// Additional analytics for expanded dashboard", handler_start)
    handler_src = source[handler_start:handler_end]

    script = f"""
const listeners = {{}};
const sessionStore = {{}};
const createdWindows = [];
const fetchCalls = [];
const currentUrl = 'https://example.com';
const scannedCookies = [{{ name: 'sessionid', riskLevel: 'Low' }}];
const statusEl = {{ className: '', textContent: '' }};
const dashboardBtn = {{
  disabled: false,
  addEventListener: (type, fn) => {{ listeners[type] = fn; }},
}};

global.fetch = async (url) => {{ fetchCalls.push(url); return {{ ok: true }}; }};
global.chrome = {{
  storage: {{ session: {{ set: async (obj) => Object.assign(sessionStore, obj) }} }},
  runtime: {{ getURL: (p) => 'chrome-extension://test-id/' + p }},
  windows: {{ create: async (opts) => {{ createdWindows.push(opts); }} }},
}};

{handler_src};

(async () => {{
  await listeners.click();
  console.log(JSON.stringify({{
    sessionStore,
    createdWindows,
    fetchCount: fetchCalls.length,
    btnDisabledAfter: dashboardBtn.disabled,
  }}));
}})();
"""
    res = _run_node(script)

    assert res["fetchCount"] == 0
    assert res["sessionStore"] == {
        "latestScan": {
            "url": "https://example.com",
            "cookies": [{"name": "sessionid", "riskLevel": "Low"}],
        }
    }
    assert res["createdWindows"] == [
        {
            "url": "chrome-extension://test-id/popup.html?expanded=true",
            "type": "popup",
            "state": "maximized",
        }
    ]
    assert res["btnDisabledAfter"] is False
