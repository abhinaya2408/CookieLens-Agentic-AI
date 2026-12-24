/* Vanilla JS Privacy Policy Analyzer with automatic policy URL discovery. */
(function () {
  window.CookieLensPolicy = {
    mount(container, options) {
      const getWebsiteUrl =
        options && typeof options.getWebsiteUrl === 'function'
          ? options.getWebsiteUrl
          : () => '';

      const state = {
        url: '',
        policy: null,
        loading: false,
        detecting: false,
        status: '',
        error: '',
      };

      const section = document.createElement('section');

      const heading = document.createElement('h2');
      heading.textContent = 'AI Privacy Policy Analyzer';

      const subtitle = document.createElement('p');
      subtitle.textContent =
        'Understand complex privacy policies using Retrieval-Augmented Generation and AI.';

      const form = document.createElement('form');
      const input = document.createElement('input');
      input.type = 'url';
      input.placeholder = 'Enter privacy policy URL';
      input.required = true;
      input.addEventListener('input', e => {
        state.url = e.target.value;
      });

      const detectBtn = document.createElement('button');
      detectBtn.type = 'button';
      detectBtn.textContent = 'Detect Privacy Policy ↗';

      const button = document.createElement('button');
      button.type = 'submit';
      button.textContent = 'Analyze Privacy Policy';
      form.append(input, detectBtn, button);

      const dynamicArea = document.createElement('div');

      function renderDynamic() {
        const busy = state.loading || state.detecting;
        button.disabled = busy;
        detectBtn.disabled = busy;
        button.textContent = state.loading ? 'Analyzing...' : 'Analyze Privacy Policy';
        detectBtn.textContent = state.detecting ? 'Detecting...' : 'Detect Privacy Policy ↗';
        dynamicArea.replaceChildren();

        if (state.loading) {
          const loading = document.createElement('p');
          loading.className = 'loading';
          loading.textContent =
            'Extracting privacy policy, retrieving relevant information and generating AI analysis... Please wait.';
          dynamicArea.appendChild(loading);
        }

        if (state.detecting) {
          const loading = document.createElement('p');
          loading.className = 'loading';
          loading.textContent = 'Finding the privacy policy...';
          dynamicArea.appendChild(loading);
        }

        if (state.status) {
          const statusEl = document.createElement('p');
          statusEl.className = 'low';
          statusEl.textContent = state.status;
          dynamicArea.appendChild(statusEl);
        }

        if (state.error) {
          const err = document.createElement('p');
          err.className = 'error';
          err.textContent = state.error;
          dynamicArea.appendChild(err);
        }

        if (state.policy) {
          const totalChars =
            typeof state.policy.totalCharacters === 'number'
              ? state.policy.totalCharacters
              : 0;
          const chunkCount =
            typeof state.policy.retrievedChunks === 'number'
              ? state.policy.retrievedChunks
              : 0;
          const analysisText =
            typeof state.policy.analysis === 'string'
              ? state.policy.analysis
              : '';
          const evidenceList = Array.isArray(state.policy.evidence)
            ? state.policy.evidence
            : [];

          const stats = document.createElement('div');
          stats.className = 'policy-stats';
          stats.append(
            window.CookieLensCharts.createStatCard(
              'Characters Extracted',
              totalChars,
              ''
            ),
            window.CookieLensCharts.createStatCard(
              'Retrieved Chunks',
              chunkCount,
              ''
            )
          );
          dynamicArea.appendChild(stats);

          const reportCard = document.createElement('div');
          reportCard.className = 'cookie-card';
          const reportTitle = document.createElement('h2');
          reportTitle.textContent = 'AI Privacy Policy Report';
          const reportBody = document.createElement('div');
          reportBody.className = 'policy-analysis';
          reportBody.textContent = analysisText;
          reportCard.append(reportTitle, reportBody);
          dynamicArea.appendChild(reportCard);

          const evidenceCard = document.createElement('div');
          evidenceCard.className = 'cookie-card';
          const evTitle = document.createElement('h2');
          evTitle.textContent = 'Supporting Evidence';
          const evDesc = document.createElement('p');
          evDesc.textContent =
            'Relevant privacy policy excerpts used to generate the AI report.';
          evidenceCard.append(evTitle, evDesc);

          if (evidenceList.length === 0) {
            const emptyEv = document.createElement('p');
            emptyEv.className = 'note';
            emptyEv.textContent = 'No supporting policy excerpts were retrieved.';
            evidenceCard.appendChild(emptyEv);
          } else {
            evidenceList.forEach((text, index) => {
              const details = document.createElement('details');
              const summary = document.createElement('summary');
              summary.textContent = `Retrieved Excerpt ${index + 1}`;
              const p = document.createElement('p');
              p.textContent = typeof text === 'string' ? text : '';
              details.append(summary, p);
              evidenceCard.appendChild(details);
            });
          }
          dynamicArea.appendChild(evidenceCard);

          const note = document.createElement('p');
          note.className = 'note';
          note.textContent =
            'AI analysis is based on retrieved excerpts and may not cover the complete privacy policy.';
          dynamicArea.appendChild(note);
        }
      }

      detectBtn.addEventListener('click', async () => {
        const sourceUrl = String(getWebsiteUrl() || '').trim();
        state.status = '';
        state.error = '';

        if (!sourceUrl) {
          state.error =
            'Enter or scan a website URL in the Cookie Scanner tab first, or paste the privacy policy URL manually.';
          renderDynamic();
          return;
        }

        state.detecting = true;
        state.policy = null;
        renderDynamic();

        try {
          const response = await fetch(
            `/api/policy/discover?url=${encodeURIComponent(sourceUrl)}`
          );
          if (!response.ok) {
            throw new Error('Could not detect the policy. Please enter its URL manually.');
          }
          const data = await response.json();
          if (!data || typeof data.policyUrl !== 'string' || !data.policyUrl.trim()) {
            throw new Error('Could not detect the policy. Please enter its URL manually.');
          }
          input.value = data.policyUrl;
          state.url = data.policyUrl;
          state.status = 'Privacy policy detected. Review the URL before analyzing.';
        } catch (err) {
          state.error = err.message;
        } finally {
          state.detecting = false;
          renderDynamic();
        }
      });

      form.addEventListener('submit', async e => {
        e.preventDefault();
        state.loading = true;
        state.status = '';
        state.error = '';
        state.policy = null;
        renderDynamic();

        try {
          const response = await fetch(
            `/api/policy/analyze?url=${encodeURIComponent(state.url)}`
          );
          if (!response.ok) {
            throw new Error('Unable to analyze privacy policy');
          }
          state.policy = await response.json();
        } catch (err) {
          state.error = err.message;
        } finally {
          state.loading = false;
          renderDynamic();
        }
      });

      section.append(heading, subtitle, form, dynamicArea);
      container.replaceChildren(section);
      renderDynamic();
    },
  };
})();
