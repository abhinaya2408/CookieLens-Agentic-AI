"""Automated tests for Feature 28: Original Privacy Policy Dashboard & Extension UI.

Exercises both:
- `frontend/js/policy.js` (vanilla JS equivalent of original `PolicyAnalyzer.jsx`)
- `extension/popup.js` (`detectPrivacyPolicy`, `analyzePrivacyPolicy`, `displayPolicyResults`)
using a lightweight Node.js DOM harness and identical response fixtures, plus FastAPI
contract checks for `GET /api/policy/discover` and `GET /api/policy/analyze`.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.config import Settings
from backend.main import create_app

PROJECT_ROOT = Path(__file__).resolve().parent.parent
FRONTEND_POLICY_JS = PROJECT_ROOT / "frontend" / "js" / "policy.js"
FRONTEND_CHARTS_JS = PROJECT_ROOT / "frontend" / "js" / "charts.js"
EXT_DIR = PROJECT_ROOT / "extension"
ORIGINAL_EXT_DIR = PROJECT_ROOT.parent / "CookieLens" / "extension"
POPUP_JS = EXT_DIR / "popup.js"
POPUP_HTML = EXT_DIR / "popup.html"
POPUP_CSS = EXT_DIR / "popup.css"


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _run_node(script: str) -> dict:
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node.js not available")
    proc = subprocess.run([node, "-e", script], capture_output=True, text=True, check=True)
    return json.loads(proc.stdout)


def test_extension_policy_html_and_css_match_original_byte_for_byte() -> None:
    if (ORIGINAL_EXT_DIR / "popup.html").is_file():
        assert _sha256(POPUP_HTML) == _sha256(ORIGINAL_EXT_DIR / "popup.html")
    if (ORIGINAL_EXT_DIR / "popup.css").is_file():
        assert _sha256(POPUP_CSS) == _sha256(ORIGINAL_EXT_DIR / "popup.css")

    html = POPUP_HTML.read_text(encoding="utf-8")
    for required_id in (
        'id="policyTab"',
        'id="policyView"',
        'id="policyUrl"',
        'id="findPolicyBtn"',
        'id="analyzePolicyBtn"',
        'id="policyStatus"',
        'id="policyResults"',
    ):
        assert required_id in html
    assert "Detect Privacy Policy ↗" in html
    assert "Analyze Privacy Policy" in html
    assert "Privacy Policy Intelligence" in html


def test_js_syntax_valid_for_policy_and_extension() -> None:
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node.js not available")
    for js_path in (FRONTEND_POLICY_JS, POPUP_JS):
        proc = subprocess.run([node, "--check", str(js_path)], capture_output=True, text=True)
        assert proc.returncode == 0, f"Syntax check failed for {js_path.name}: {proc.stderr}"


def test_web_policy_dashboard_lifecycle_evidence_xss_and_errors() -> None:
    policy_src = FRONTEND_POLICY_JS.read_text(encoding="utf-8")
    charts_src = FRONTEND_CHARTS_JS.read_text(encoding="utf-8")

    seven_topic_fixture = {
        "policyUrl": "https://example.com/privacy",
        "totalCharacters": 12450,
        "retrievedChunks": 2,
        "analysis": (
            "1. Data Collection: Collects email and usage logs.\n"
            "2. Cookies and Tracking: Uses session and analytics cookies.\n"
            "3. Personalized Ads: May show interest-based ads.\n"
            "4. Data Sharing: Shares data with analytics providers.\n"
            "5. Data Retention: Retains logs for 12 months.\n"
            "6. Privacy Rights: Users can request deletion.\n"
            "7. What You Should Do: Review cookie preferences."
        ),
        "evidence": [
            "Excerpt alpha about cookies and personal data.",
            "Excerpt beta about retention and deletion rights.",
        ],
    }

    xss_fixture = {
        "policyUrl": "https://example.com/privacy",
        "totalCharacters": 500,
        "retrievedChunks": 1,
        "analysis": "<script>alert(1)</script><img src=x onerror=alert(1)>",
        "evidence": ["<b>not html</b> <script>bad()</script>"],
    }

    malformed_fixture = {
        "policyUrl": "https://example.com/privacy",
        "totalCharacters": "oops",
        "retrievedChunks": None,
        "analysis": {"unexpected": "object"},
        "evidence": None,
    }

    script = f"""
const listeners = new WeakMap();
class FakeNode {{
  constructor(tag) {{
    this.tagName = tag.toUpperCase();
    this.className = '';
    this.classList = {{
      _set: new Set(),
      add: (c) => {{ this.classList._set.add(c); this.className = [...this.classList._set].join(' '); }},
      toggle: (c, f) => {{ if (f) this.classList._set.add(c); else this.classList._set.delete(c); }},
      contains: (c) => this.classList._set.has(c),
    }};
    this.children = [];
    this._text = '';
    this.value = '';
    this.disabled = false;
    this.type = '';
    this.placeholder = '';
    this.required = false;
  }}
  get textContent() {{
    if (this.children.length === 0) return this._text;
    return this._text + this.children.map(c => c.textContent).join('');
  }}
  set textContent(v) {{
    this._text = v == null ? '' : String(v);
    this.children = [];
  }}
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

global.window = {{}};
global.document = {{
  createElement: (tag) => new FakeNode(tag),
  createTextNode: (t) => Object.assign(new FakeNode('#text'), {{ textContent: t }}),
}};

{charts_src}
{policy_src}

let nextFetchImpl = async () => ({{ ok: true, json: async () => ({{}}) }});
const fetchCalls = [];
global.fetch = async (url) => {{
  fetchCalls.push(url);
  return nextFetchImpl(url);
}};

(async () => {{
  const root = new FakeNode('section');
  let activeWebsiteUrl = '';
  window.CookieLensPolicy.mount(root, {{
    getWebsiteUrl: () => activeWebsiteUrl,
  }});

  const form = root.findAll(n => n.tagName === 'FORM')[0];
  const input = root.findAll(n => n.tagName === 'INPUT')[0];
  const detectBtn = root.findAll(n => n.tagName === 'BUTTON' && n.type === 'button')[0];
  const button = root.findAll(n => n.tagName === 'BUTTON' && n.type === 'submit')[0];

  const initialHeading = root.findAll(n => n.tagName === 'H2')[0].textContent;
  const hasDiscoverBtn = Boolean(detectBtn && detectBtn.textContent.includes('Detect Privacy Policy'));

  // 0a) Detect with no scanned website URL shows clear message and sends zero requests
  await detectBtn.dispatch('click');
  const detectNoUrlError = root.findAll(n => n.className === 'error')[0]?.textContent || '';
  const detectNoUrlFetches = fetchCalls.length;

  // 0b) Detect with scanned website URL populates input cleanly
  activeWebsiteUrl = 'https://example.com';
  nextFetchImpl = async () => ({{ ok: true, json: async () => ({{ policyUrl: 'https://example.com/privacy' }}) }});
  await detectBtn.dispatch('click');
  const detectSuccess = {{
    inputValue: input.value,
    fetchUrl: fetchCalls[fetchCalls.length - 1],
    status: root.findAll(n => n.className === 'low')[0]?.textContent || '',
  }};

  // 0c) Detect failure shows fallback message
  nextFetchImpl = async () => ({{ ok: false, status: 400 }});
  await detectBtn.dispatch('click');
  const detectFailError = root.findAll(n => n.className === 'error')[0]?.textContent || '';

  // 1) Successful 7-topic analysis with evidence
  const analyzeCallIndex = fetchCalls.length;
  input.value = 'https://example.com/privacy';
  await input.dispatch('input', {{ target: {{ value: input.value }} }});
  let resolveFetch;
  nextFetchImpl = () => new Promise(res => {{ resolveFetch = res; }});
  const submitPromise = form.dispatch('submit', {{ preventDefault() {{}} }});
  const loadingState = {{
    btnDisabled: button.disabled,
    btnText: button.textContent,
    loadingText: root.findAll(n => n.className === 'loading')[0]?.textContent || '',
  }};
  resolveFetch({{ ok: true, json: async () => ({json.dumps(seven_topic_fixture)}) }});
  await submitPromise;

  const statsTexts = root.findAll(n => n.className === 'stat').map(s => s.textContent);
  const reportText = root.findAll(n => n.className === 'policy-analysis')[0]?.textContent || '';
  const detailsEls = root.findAll(n => n.tagName === 'DETAILS');
  const summaries = detailsEls.map(d => d.findAll(n => n.tagName === 'SUMMARY')[0].textContent);
  const excerpts = detailsEls.map(d => d.findAll(n => n.tagName === 'P')[0].textContent);
  const noteText = root.findAll(n => n.className === 'note')[0]?.textContent || '';

  // 2) Missing evidence
  nextFetchImpl = async () => ({{ ok: true, json: async () => ({{ ...{json.dumps(seven_topic_fixture)}, retrievedChunks: 0, evidence: [] }}) }});
  await form.dispatch('submit', {{ preventDefault() {{}} }});
  const emptyEvText = root.findAll(n => n.tagName === 'DETAILS').length;
  const emptyEvNote = root.findAll(n => n.className === 'note').map(n => n.textContent);

  // 3) XSS payload rendered as plain text (no SCRIPT or IMG child elements created)
  nextFetchImpl = async () => ({{ ok: true, json: async () => ({json.dumps(xss_fixture)}) }});
  await form.dispatch('submit', {{ preventDefault() {{}} }});
  const xssScriptTags = root.findAll(n => n.tagName === 'SCRIPT' || n.tagName === 'IMG').length;
  const xssText = root.findAll(n => n.className === 'policy-analysis')[0]?.textContent || '';

  // 4) Malformed LLM / backend payload does not crash or render [object Object]
  nextFetchImpl = async () => ({{ ok: true, json: async () => ({json.dumps(malformed_fixture)}) }});
  await form.dispatch('submit', {{ preventDefault() {{}} }});
  const malformedStats = root.findAll(n => n.className === 'stat').map(s => s.textContent);
  const malformedReport = root.findAll(n => n.className === 'policy-analysis')[0]?.textContent || '';

  // 5) Backend HTTP error
  nextFetchImpl = async () => ({{ ok: false, status: 500 }});
  await form.dispatch('submit', {{ preventDefault() {{}} }});
  const errorText = root.findAll(n => n.className === 'error')[0]?.textContent || '';

  console.log(JSON.stringify({{
    initialHeading,
    hasDiscoverBtn,
    detectNoUrlError,
    detectNoUrlFetches,
    detectSuccess,
    detectFailError,
    fetchUrl: fetchCalls[analyzeCallIndex],
    loadingState,
    statsTexts,
    reportText,
    summaries,
    excerpts,
    noteText,
    emptyEvText,
    emptyEvNote,
    xssScriptTags,
    xssText,
    malformedStats,
    malformedReport,
    errorText,
    btnResetText: button.textContent,
    btnResetDisabled: button.disabled,
  }}));
}})();
"""
    res = _run_node(script)

    assert res["initialHeading"] == "AI Privacy Policy Analyzer"
    assert res["hasDiscoverBtn"] is True
    assert res["detectNoUrlFetches"] == 0
    assert "Cookie Scanner tab first" in res["detectNoUrlError"]
    assert res["detectSuccess"]["inputValue"] == "https://example.com/privacy"
    assert res["detectSuccess"]["fetchUrl"] == "/api/policy/discover?url=https%3A%2F%2Fexample.com"
    assert "Privacy policy detected" in res["detectSuccess"]["status"]
    assert res["detectFailError"] == "Could not detect the policy. Please enter its URL manually."
    assert res["fetchUrl"] == "/api/policy/analyze?url=https%3A%2F%2Fexample.com%2Fprivacy"
    assert res["loadingState"]["btnDisabled"] is True
    assert res["loadingState"]["btnText"] == "Analyzing..."
    assert "Extracting privacy policy" in res["loadingState"]["loadingText"]
    assert res["statsTexts"] == ["Characters Extracted12450", "Retrieved Chunks2"]
    assert "Data Collection: Collects email and usage logs." in res["reportText"]
    assert res["summaries"] == ["Retrieved Excerpt 1", "Retrieved Excerpt 2"]
    assert res["excerpts"] == seven_topic_fixture["evidence"]
    assert "may not cover the complete privacy policy" in res["noteText"]
    assert res["emptyEvText"] == 0
    assert any("No supporting policy excerpts were retrieved." in n for n in res["emptyEvNote"])
    assert res["xssScriptTags"] == 0
    assert res["xssText"] == "<script>alert(1)</script><img src=x onerror=alert(1)>"
    assert res["malformedStats"] == ["Characters Extracted0", "Retrieved Chunks0"]
    assert res["malformedReport"] == ""
    assert res["errorText"] == "Unable to analyze privacy policy"
    assert res["btnResetText"] == "Analyze Privacy Policy"
    assert res["btnResetDisabled"] is False


def test_extension_policy_discovery_analysis_cards_fallback_xss_and_validation() -> None:
    source = POPUP_JS.read_text(encoding="utf-8")
    start_idx = source.index("async function detectPrivacyPolicy()")
    end_idx = source.index("// ==========================================\n// SCAN HISTORY")
    policy_funcs_js = source[start_idx:end_idx]

    seven_topic_fixture = {
        "policyUrl": "https://example.com/privacy",
        "totalCharacters": 8420,
        "retrievedChunks": 2,
        "analysis": (
            "1. **Data Collection**: Collects email addresses.\n"
            "2. **Cookies and Tracking**: Sets essential and analytics cookies.\n"
            "3. **Personalized Ads**: Displays targeted ads.\n"
            "4. **Data Sharing**: Shares with partners.\n"
            "5. **Data Retention**: Keeps data for 1 year.\n"
            "6. **Privacy Rights**: Right to delete.\n"
            "7. **What You Should Do**: Opt out of tracking."
        ),
        "evidence": ["Chunk one text.", "Chunk two text."],
    }

    unrecognized_heading_fixture = {
        "policyUrl": "https://example.com/privacy",
        "totalCharacters": 5000,
        "retrievedChunks": 1,
        "analysis": (
            "Overview: Collects email (Excerpt 1).\n"
            "Cookie usage: Uses cookies (Excerpt 1)."
        ),
        "evidence": ["Chunk one text."],
    }

    partial_groq_heading_fixture = {
        "policyUrl": "https://example.com/privacy",
        "totalCharacters": 5000,
        "retrievedChunks": 1,
        "analysis": (
            "1. Data collection: Collects email (Excerpt 1).\n"
            "2. Cookie usage: Uses cookies (Excerpt 1)."
        ),
        "evidence": ["Chunk one text."],
    }

    xss_and_nonstring_fixture = {
        "policyUrl": "https://example.com/privacy",
        "totalCharacters": 300,
        "retrievedChunks": 1,
        "analysis": "<script>window.__xss=1</script><img src=x onerror=alert(1)>",
        "evidence": ["<svg onload=alert(1)>"],
    }

    script = f"""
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
    this.value = '';
    this.disabled = false;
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
  findAll(pred, out = []) {{
    if (pred(this)) out.push(this);
    for (const c of this.children) if (c instanceof FakeNode) c.findAll(pred, out);
    return out;
  }}
}}

const byId = {{
  findPolicyBtn: new FakeNode('button'),
  analyzePolicyBtn: new FakeNode('button'),
  policyUrl: new FakeNode('input'),
  policyStatus: new FakeNode('p'),
  policyResults: new FakeNode('div'),
}};

let currentUrl = '';
const fetchCalls = [];
let nextFetchImpl = async () => ({{ ok: true, json: async () => ({{}}) }});

global.document = {{
  getElementById: (id) => byId[id],
  createElement: (tag) => new FakeNode(tag),
}};
global.fetch = async (url) => {{
  fetchCalls.push(url);
  return nextFetchImpl(url);
}};
global.console = {{ log: console.log.bind(console), error: () => {{}} }};

{policy_funcs_js}

(async () => {{
  // 1) Discover with missing currentUrl
  currentUrl = '';
  await detectPrivacyPolicy();
  const missingUrlStatus = byId.policyStatus.textContent;

  // 2) Discover success
  currentUrl = 'https://example.com';
  nextFetchImpl = async () => ({{ ok: true, json: async () => ({{ policyUrl: 'https://example.com/privacy' }}) }});
  await detectPrivacyPolicy();
  const discoverSuccess = {{
    url: byId.policyUrl.value,
    status: byId.policyStatus.textContent,
    fetchUrl: fetchCalls[fetchCalls.length - 1],
  }};

  // 3) Discover missing policy (HTTP 400/404)
  nextFetchImpl = async () => ({{ ok: false, status: 400 }});
  await detectPrivacyPolicy();
  const discoverMissingStatus = byId.policyStatus.textContent;

  // 4) Invalid URL MUST NOT call fetch (regression check for missing return fix)
  const callsBeforeInvalid = fetchCalls.length;
  byId.policyUrl.value = 'ftp://not-http.example.com';
  await analyzePrivacyPolicy();
  const invalidUrlCheck = {{
    fetchCountDelta: fetchCalls.length - callsBeforeInvalid,
    statusClass: byId.policyStatus.className,
    statusText: byId.policyStatus.textContent,
  }};

  // 5) 7-topic cards rendering
  byId.policyUrl.value = 'https://example.com/privacy';
  nextFetchImpl = async () => ({{ ok: true, json: async () => ({json.dumps(seven_topic_fixture)}) }});
  await analyzePrivacyPolicy();
  const cards = byId.policyResults.findAll(n => n.classList.contains('privacy-summary-card'));
  const topicCards = cards.map(c => ({{
    icon: c.findAll(n => n.className === 'privacy-icon')[0].textContent,
    title: c.findAll(n => n.tagName === 'H3')[0].textContent,
    desc: c.findAll(n => n.tagName === 'P')[0].textContent,
    isSuggestion: c.classList.contains('suggestion-card'),
  }}));
  const techStats = byId.policyResults.findAll(n => n.className === 'technical-stats')[0].textContent;
  const evTitles = byId.policyResults.findAll(n => n.className === 'evidence-card').map(c => c.findAll(n => n.tagName === 'H3')[0].textContent);
  const evSummary = byId.policyResults.findAll(n => n.tagName === 'SUMMARY')[0].textContent;

  // 6a) Partial match (e.g. GroqService "Data collection:") renders 7 cards with unavailable placeholders
  displayPolicyResults({json.dumps(partial_groq_heading_fixture)});
  const partialCardCount = byId.policyResults.findAll(n => n.classList.contains('privacy-summary-card')).length;
  const partialDescs = byId.policyResults.findAll(n => n.classList.contains('privacy-summary-card')).map(c => c.findAll(n => n.tagName === 'P')[0].textContent);

  // 6b) Unrecognized format triggers raw text fallback cleanly
  displayPolicyResults({json.dumps(unrecognized_heading_fixture)});
  const fallbackText = byId.policyResults.findAll(n => n.className === 'policy-analysis')[0]?.textContent || '';
  const fallbackCardCount = byId.policyResults.findAll(n => n.classList.contains('privacy-summary-card')).length;

  // 7) Missing evidence
  displayPolicyResults({{ ...{json.dumps(unrecognized_heading_fixture)}, retrievedChunks: 0, evidence: [] }});
  const missingEvText = byId.policyResults.findAll(n => n.tagName === 'DETAILS')[0].textContent;

  // 8) XSS payload & non-string analysis do not crash or create HTML elements
  displayPolicyResults({json.dumps(xss_and_nonstring_fixture)});
  const xssTags = byId.policyResults.findAll(n => ['SCRIPT', 'IMG', 'SVG'].includes(n.tagName)).length;
  displayPolicyResults({{ totalCharacters: 'bad', retrievedChunks: null, analysis: {{ obj: true }}, evidence: 'nope' }});
  const nonStringFallback = byId.policyResults.findAll(n => n.className === 'policy-analysis')[0]?.textContent || '';
  const nonStringStats = byId.policyResults.findAll(n => n.className === 'technical-stats')[0].textContent;

  // 9) Backend failure
  nextFetchImpl = async () => ({{ ok: false, status: 500 }});
  await analyzePrivacyPolicy();
  const backendError = {{
    statusClass: byId.policyStatus.className,
    statusText: byId.policyStatus.textContent,
    analyzeDisabled: byId.analyzePolicyBtn.disabled,
    detectDisabled: byId.findPolicyBtn.disabled,
  }};

  console.log(JSON.stringify({{
    missingUrlStatus,
    discoverSuccess,
    discoverMissingStatus,
    invalidUrlCheck,
    topicCards,
    techStats,
    evTitles,
    evSummary,
    fallbackText,
    fallbackCardCount,
    partialCardCount,
    partialDescs,
    missingEvText,
    xssTags,
    nonStringFallback,
    nonStringStats,
    backendError,
  }}));
}})();
"""
    res = _run_node(script)

    assert res["missingUrlStatus"] == "Website URL unavailable."
    assert res["discoverSuccess"]["url"] == "https://example.com/privacy"
    assert res["discoverSuccess"]["fetchUrl"] == "http://localhost:8080/api/policy/discover?url=https%3A%2F%2Fexample.com"
    assert "Privacy policy detected" in res["discoverSuccess"]["status"]
    assert res["discoverMissingStatus"] == "Could not detect the policy. Please enter its URL manually."

    assert res["invalidUrlCheck"]["fetchCountDelta"] == 0
    assert res["invalidUrlCheck"]["statusClass"] == "error"
    assert res["invalidUrlCheck"]["statusText"] == "Invalid URL"

    assert len(res["topicCards"]) == 7
    assert [(c["title"], c["icon"]) for c in res["topicCards"]] == [
        ("Data Collection", "📋"),
        ("Cookies and Tracking", "🍪"),
        ("Personalized Ads", "🎯"),
        ("Data Sharing", "👥"),
        ("Data Retention", "🕒"),
        ("Privacy Rights", "🛡️"),
        ("What You Should Do", "💡"),
    ]
    assert res["topicCards"][6]["isSuggestion"] is True
    assert res["techStats"] == "Extracted characters: 8420 | Retrieved chunks: 2"
    assert res["evTitles"] == ["Excerpt 1", "Excerpt 2"]
    assert res["evSummary"] == "View Original Policy Evidence & Technical Details"

    assert res["partialCardCount"] == 7
    assert res["partialDescs"][0] == "Collects email (Excerpt 1)."
    assert res["partialDescs"][1] == "Summary unavailable for this topic."
    assert res["fallbackCardCount"] == 0
    assert "Overview: Collects email (Excerpt 1)." in res["fallbackText"]
    assert "No supporting policy excerpts were retrieved." in res["missingEvText"]

    assert res["xssTags"] == 0
    assert res["nonStringFallback"] == "AI summary unavailable."
    assert res["nonStringStats"] == "Extracted characters: 0 | Retrieved chunks: 0"

    assert res["backendError"]["statusClass"] == "error"
    assert res["backendError"]["statusText"] == "Unable to analyze policy. Check the URL and backend."
    assert res["backendError"]["analyzeDisabled"] is False
    assert res["backendError"]["detectDisabled"] is False


def test_policy_api_contracts_match_ui_expectations() -> None:
    from backend.services.policy_discovery import PolicyDiscoveryError

    app = create_app(Settings(app_env="test", log_level="WARNING"))

    class _FakeDiscovery:
        async def discover_policy(self, url: str) -> str:
            if "missing" in url:
                raise PolicyDiscoveryError("Privacy policy link not found")
            return "https://example.com/privacy"

    class _FakeAnalysisResult:
        def __init__(self, url: str) -> None:
            self._url = url

        def to_api_dict(self) -> dict:
            return {
                "policyUrl": self._url,
                "totalCharacters": 12450,
                "retrievedChunks": 2,
                "analysis": "1. Data collection: Email.",
                "evidence": ["Excerpt 1 text", "Excerpt 2 text"],
            }

    class _FakeAnalysis:
        async def analyze_policy(self, url: str) -> _FakeAnalysisResult:
            return _FakeAnalysisResult(url)

    app.state.policy_discovery_service = _FakeDiscovery()
    app.state.policy_analysis_service = _FakeAnalysis()

    with TestClient(app) as client:
        disc = client.get("/api/policy/discover", params={"url": "https://example.com"})
        assert disc.status_code == 200
        assert disc.json() == {"policyUrl": "https://example.com/privacy"}

        disc_miss = client.get("/api/policy/discover", params={"url": "https://missing.example.com"})
        assert disc_miss.status_code == 400

        ana = client.get("/api/policy/analyze", params={"url": "https://example.com/privacy"})
        assert ana.status_code == 200
        body = ana.json()
        assert set(body.keys()) == {
            "policyUrl",
            "totalCharacters",
            "retrievedChunks",
            "analysis",
            "evidence",
        }
