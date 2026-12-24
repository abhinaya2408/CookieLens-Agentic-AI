/* Vanilla JS equivalent of original React App.jsx. */
(function () {
  const state = {
    url: '',
    cookies: [],
    loading: false,
    error: '',
    scanned: false,
    tab: 'scanner',
  };

  const tabScanner = document.getElementById('tabScanner');
  const tabPolicy = document.getElementById('tabPolicy');
  const tabHistory = document.getElementById('tabHistory');
  const scannerView = document.getElementById('scannerView');
  const policyView = document.getElementById('policyView');
  const historyView = document.getElementById('historyView');

  let historyController = null;
  let policyMounted = false;

  function createLabeledLine(label, value, className) {
    const p = document.createElement('p');
    if (className) p.className = className;
    const b = document.createElement('b');
    b.textContent = label;
    p.append(b, document.createTextNode(' ' + value));
    return p;
  }

  function updateNav() {
    const tabs = [
      [tabScanner, 'scanner', scannerView],
      [tabPolicy, 'policy', policyView],
      [tabHistory, 'history', historyView],
    ];
    tabs.forEach(([btn, name, view]) => {
      btn.disabled = state.loading;
      btn.classList.toggle('active', state.tab === name);
      view.hidden = state.tab !== name;
    });
  }

  function switchTab(nextTab) {
    state.tab = nextTab;
    updateNav();

    if (nextTab === 'policy' && !policyMounted) {
      window.CookieLensPolicy.mount(policyView, {
        getWebsiteUrl: () => state.url,
      });
      policyMounted = true;
    }
    if (nextTab === 'history') {
      if (!historyController) {
        historyController = window.CookieLensHistory.mount(historyView);
      }
      historyController.loadHistory();
    }
  }

  function buildScannerView() {
    const heading = document.createElement('h2');
    heading.textContent = 'Website Cookie Scanner';

    const tagline = document.createElement('p');
    tagline.textContent =
      'Understand your cookies. Know your risks. Control your privacy.';

    const form = document.createElement('form');
    const input = document.createElement('input');
    input.type = 'url';
    input.placeholder = 'https://www.google.com';
    input.required = true;
    input.addEventListener('input', e => {
      state.url = e.target.value;
    });

    const scanBtn = document.createElement('button');
    scanBtn.type = 'submit';
    scanBtn.textContent = 'Scan Website';
    form.append(input, scanBtn);

    const resultsArea = document.createElement('div');

    function renderScannerDynamic() {
      scanBtn.disabled = state.loading;
      scanBtn.textContent = state.loading ? 'Scanning...' : 'Scan Website';
      updateNav();
      resultsArea.replaceChildren();

      if (state.loading) {
        const loading = document.createElement('p');
        loading.className = 'loading';
        loading.textContent =
          'Detecting cookies and generating AI analysis... Please wait.';
        resultsArea.appendChild(loading);
      }

      if (state.error) {
        const err = document.createElement('p');
        err.className = 'error';
        err.textContent = state.error;
        resultsArea.appendChild(err);
      }

      if (state.scanned) {
        resultsArea.appendChild(
          window.CookieLensCharts.renderRiskOverview(state.cookies)
        );
      }

      if (state.scanned && state.cookies.length === 0) {
        const empty = document.createElement('p');
        empty.textContent = 'No cookies observed during this scan.';
        resultsArea.appendChild(empty);
      }

      state.cookies.forEach(cookie => {
        const card = document.createElement('div');
        card.className = 'cookie-card';

        const cardHeading = document.createElement('div');
        cardHeading.className = 'card-heading';

        const cookieName = document.createElement('h2');
        cookieName.textContent = cookie.name || '';

        const badge = document.createElement('span');
        const rec = cookie.recommendation || '';
        badge.className = rec.toLowerCase();
        badge.textContent = rec;

        cardHeading.append(cookieName, badge);
        card.appendChild(cardHeading);

        card.append(
          createLabeledLine('Domain:', cookie.domain || ''),
          createLabeledLine('Category:', cookie.category || ''),
          createLabeledLine('Party:', cookie.party || ''),
          createLabeledLine('Secure:', cookie.secure ? 'Yes' : 'No'),
          createLabeledLine('HttpOnly:', cookie.httpOnly ? 'Yes' : 'No'),
          createLabeledLine('SameSite:', cookie.sameSite || ''),
          createLabeledLine(
            'Risk:',
            `${cookie.riskLevel || ''} - ${cookie.riskScore}/100`,
            (cookie.riskLevel || '').toLowerCase()
          )
        );

        const aiHeading = document.createElement('h3');
        aiHeading.textContent = ' AI Explanation';
        const aiText = document.createElement('p');
        aiText.textContent = cookie.aiExplanation || '';

        const recHeading = document.createElement('h3');
        recHeading.textContent = 'Privacy Recommendation';
        const recText = document.createElement('p');
        recText.textContent = cookie.recommendationReason || '';

        card.append(aiHeading, aiText, recHeading, recText);
        resultsArea.appendChild(card);
      });

      if (state.scanned) {
        const note = document.createElement('p');
        note.className = 'note';
        note.textContent =
          'Risk scores are estimates. Recommendations do not automatically block cookies.';
        resultsArea.appendChild(note);
      }
    }

    form.addEventListener('submit', async e => {
      e.preventDefault();
      state.loading = true;
      state.error = '';
      state.cookies = [];
      state.scanned = false;
      renderScannerDynamic();

      try {
        const response = await fetch(`/api/scan?url=${encodeURIComponent(state.url)}`);
        if (!response.ok) {
          throw new Error('Unable to scan website');
        }
        state.cookies = await response.json();
        state.scanned = true;
      } catch (err) {
        state.error = err.message;
      } finally {
        state.loading = false;
        renderScannerDynamic();
      }
    });

    scannerView.replaceChildren(heading, tagline, form, resultsArea);
    renderScannerDynamic();
  }

  tabScanner.addEventListener('click', () => switchTab('scanner'));
  tabPolicy.addEventListener('click', () => switchTab('policy'));
  tabHistory.addEventListener('click', () => switchTab('history'));

  buildScannerView();
  updateNav();
})();
