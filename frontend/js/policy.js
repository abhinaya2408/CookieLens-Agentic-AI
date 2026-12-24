/* Vanilla JS equivalent of original React PolicyAnalyzer.jsx. */
(function () {
  window.CookieLensPolicy = {
    mount(container) {
      const state = {
        url: '',
        policy: null,
        loading: false,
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

      const button = document.createElement('button');
      button.type = 'submit';
      button.textContent = 'Analyze Privacy Policy';
      form.append(input, button);

      const dynamicArea = document.createElement('div');

      function renderDynamic() {
        button.disabled = state.loading;
        button.textContent = state.loading ? 'Analyzing...' : 'Analyze Privacy Policy';
        dynamicArea.replaceChildren();

        if (state.loading) {
          const loading = document.createElement('p');
          loading.className = 'loading';
          loading.textContent =
            'Extracting privacy policy, retrieving relevant information and generating AI analysis... Please wait.';
          dynamicArea.appendChild(loading);
        }

        if (state.error) {
          const err = document.createElement('p');
          err.className = 'error';
          err.textContent = state.error;
          dynamicArea.appendChild(err);
        }

        if (state.policy) {
          const stats = document.createElement('div');
          stats.className = 'policy-stats';
          stats.append(
            window.CookieLensCharts.createStatCard(
              'Characters Extracted',
              state.policy.totalCharacters,
              ''
            ),
            window.CookieLensCharts.createStatCard(
              'Retrieved Chunks',
              state.policy.retrievedChunks,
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
          reportBody.textContent = state.policy.analysis || '';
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

          (state.policy.evidence || []).forEach((text, index) => {
            const details = document.createElement('details');
            const summary = document.createElement('summary');
            summary.textContent = `Retrieved Excerpt ${index + 1}`;
            const p = document.createElement('p');
            p.textContent = text;
            details.append(summary, p);
            evidenceCard.appendChild(details);
          });
          dynamicArea.appendChild(evidenceCard);

          const note = document.createElement('p');
          note.className = 'note';
          note.textContent =
            'AI analysis is based on retrieved excerpts and may not cover the complete privacy policy.';
          dynamicArea.appendChild(note);
        }
      }

      form.addEventListener('submit', async e => {
        e.preventDefault();
        state.loading = true;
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
