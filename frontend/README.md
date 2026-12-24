# CookieLens Web Dashboard (Vanilla HTML5 / CSS3 / JavaScript)

Pixel-faithful migration of the original React + Vite + Recharts dashboard (`../CookieLens/frontend`) using **only HTML5, CSS3, and Vanilla JavaScript** — zero React, JSX, React runtime, compiled bundles, or frontend build step.

Served directly by FastAPI on `http://localhost:8080/`.

## Files
- `index.html` — Original layout, `<title>frontend</title>`, favicon, header, nav tabs, footer.
- `favicon.svg` — Byte-for-byte copy of original `frontend/public/favicon.svg`.
- `styles.css` — Combined exact rules from original `src/index.css` and `src/App.css`, plus minimal `.svg-chart-wrap` / legend / tooltip helpers.
- `js/charts.js` — Vanilla SVG donut (`innerRadius=55`, `outerRadius=90`, `paddingAngle=3`) and rounded bar charts with hover tooltips matching Recharts.
- `js/app.js` — Cookie Scanner tab state, fetch (`/api/scan`), cards, and tab switching.
- `js/policy.js` — Privacy Policy Analyzer tab (`/api/policy/analyze`), stats, report, collapsible evidence.
- `js/history.js` — Scan History tab (`/api/history`, `DELETE /api/history/{id}`), null-safe newest-first sort, confirm delete.

## Security
All dynamic values (cookie metadata, AI explanations, policy summaries, excerpts, URLs) are rendered strictly via `textContent` / DOM creation — zero `innerHTML` anywhere in `frontend/js/`.
