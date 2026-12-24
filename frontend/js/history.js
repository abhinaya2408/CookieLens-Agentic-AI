/* Vanilla JS equivalent of original React ScanHistory.jsx. */
(function () {
  window.CookieLensHistory = {
    mount(container) {
      const state = {
        history: [],
        loading: true,
        error: '',
      };

      const section = document.createElement('section');

      const headingRow = document.createElement('div');
      headingRow.className = 'history-heading';
      const title = document.createElement('h2');
      title.textContent = 'Scan History';
      const refreshBtn = document.createElement('button');
      refreshBtn.type = 'button';
      refreshBtn.textContent = 'Refresh';
      headingRow.append(title, refreshBtn);

      const subtitle = document.createElement('p');
      subtitle.textContent = 'View and manage your previous website scans.';

      const dynamicArea = document.createElement('div');

      function render() {
        refreshBtn.disabled = state.loading;
        dynamicArea.replaceChildren();

        if (state.loading) {
          const loading = document.createElement('p');
          loading.className = 'loading';
          loading.textContent = 'Processing... Please wait.';
          dynamicArea.appendChild(loading);
        }

        if (state.error) {
          const err = document.createElement('p');
          err.className = 'error';
          err.textContent = state.error;
          dynamicArea.appendChild(err);
        }

        if (!state.loading && !state.error && state.history.length === 0) {
          const empty = document.createElement('p');
          empty.textContent = 'No scan history available.';
          dynamicArea.appendChild(empty);
        }

        state.history.forEach(item => {
          const card = document.createElement('div');
          card.className = 'cookie-card';

          const h3 = document.createElement('h3');
          h3.textContent = item.websiteUrl || '';
          card.appendChild(h3);

          const stats = document.createElement('div');
          stats.className = 'stats';
          stats.append(
            window.CookieLensCharts.createStatCard('Total Cookies', item.totalCookies, ''),
            window.CookieLensCharts.createStatCard('Low Risk', item.lowRiskCookies, 'low'),
            window.CookieLensCharts.createStatCard('Medium Risk', item.mediumRiskCookies, 'medium'),
            window.CookieLensCharts.createStatCard('High Risk', item.highRiskCookies, 'high')
          );
          card.appendChild(stats);

          const footer = document.createElement('div');
          footer.className = 'history-footer';

          const dateP = document.createElement('p');
          const dateText = item.scannedAt
            ? new Date(item.scannedAt).toLocaleString()
            : 'Unknown';
          dateP.textContent = `Scanned at: ${dateText}`;

          const delBtn = document.createElement('button');
          delBtn.type = 'button';
          delBtn.className = 'delete-btn';
          delBtn.disabled = state.loading;
          delBtn.textContent = 'Delete';
          delBtn.addEventListener('click', () => deleteHistory(item.id));

          footer.append(dateP, delBtn);
          card.appendChild(footer);
          dynamicArea.appendChild(card);
        });
      }

      async function loadHistory() {
        state.loading = true;
        state.error = '';
        render();

        try {
          const response = await fetch('/api/history');
          if (!response.ok) {
            throw new Error('Unable to retrieve scan history');
          }
          const data = await response.json();
          const list = Array.isArray(data) ? data : [];
          list.sort((a, b) =>
            String(b.scannedAt || '').localeCompare(String(a.scannedAt || ''))
          );
          state.history = list;
        } catch (err) {
          state.error = err.message;
        } finally {
          state.loading = false;
          render();
        }
      }

      async function deleteHistory(id) {
        const confirmed = window.confirm('Are you sure you want to delete this scan?');
        if (!confirmed) return;

        state.loading = true;
        state.error = '';
        render();

        try {
          const response = await fetch(`/api/history/${encodeURIComponent(id)}`, {
            method: 'DELETE',
          });
          if (!response.ok) {
            throw new Error('Unable to delete scan');
          }
          state.history = state.history.filter(item => item.id !== id);
        } catch (err) {
          state.error = err.message;
        } finally {
          state.loading = false;
          render();
        }
      }

      refreshBtn.addEventListener('click', loadHistory);
      section.append(headingRow, subtitle, dynamicArea);
      container.replaceChildren(section);

      return { loadHistory };
    },
  };
})();
