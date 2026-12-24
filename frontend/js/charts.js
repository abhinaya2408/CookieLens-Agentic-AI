/* Vanilla SVG equivalent of original React RiskChart.jsx (Recharts PieChart & BarChart). */
(function () {
  const SVG_NS = 'http://www.w3.org/2000/svg';

  function svgEl(tag, attrs) {
    const node = document.createElementNS(SVG_NS, tag);
    if (attrs) {
      Object.entries(attrs).forEach(([k, v]) => node.setAttribute(k, String(v)));
    }
    return node;
  }

  function showTooltip(container, tooltip, event, text) {
    const rect = container.getBoundingClientRect();
    tooltip.textContent = text;
    tooltip.hidden = false;
    const x = event.clientX - rect.left + 12;
    const y = event.clientY - rect.top - 28;
    tooltip.style.left = Math.max(4, Math.min(x, rect.width - 130)) + 'px';
    tooltip.style.top = Math.max(4, y) + 'px';
  }

  function donutArcPath(cx, cy, innerR, outerR, startAngle, endAngle) {
    const fullCircle = endAngle - startAngle >= Math.PI * 2 - 1e-4;
    if (fullCircle) {
      const mid = startAngle + Math.PI;
      return [
        donutArcPath(cx, cy, innerR, outerR, startAngle, mid),
        donutArcPath(cx, cy, innerR, outerR, mid, endAngle),
      ].join(' ');
    }
    const x1 = cx + outerR * Math.cos(startAngle);
    const y1 = cy + outerR * Math.sin(startAngle);
    const x2 = cx + outerR * Math.cos(endAngle);
    const y2 = cy + outerR * Math.sin(endAngle);
    const x3 = cx + innerR * Math.cos(endAngle);
    const y3 = cy + innerR * Math.sin(endAngle);
    const x4 = cx + innerR * Math.cos(startAngle);
    const y4 = cy + innerR * Math.sin(startAngle);
    const largeArc = endAngle - startAngle > Math.PI ? 1 : 0;

    return [
      `M ${x1} ${y1}`,
      `A ${outerR} ${outerR} 0 ${largeArc} 1 ${x2} ${y2}`,
      `L ${x3} ${y3}`,
      `A ${innerR} ${innerR} 0 ${largeArc} 0 ${x4} ${y4}`,
      'Z',
    ].join(' ');
  }

  function renderDonutChart(riskData) {
    const wrap = document.createElement('div');
    wrap.className = 'svg-chart-wrap';

    const tooltip = document.createElement('div');
    tooltip.className = 'chart-tooltip';
    tooltip.hidden = true;

    const svg = svgEl('svg', { viewBox: '0 0 360 230', role: 'img', 'aria-label': 'Privacy Risk Distribution' });
    const cx = 180;
    const cy = 115;
    const innerR = 55;
    const outerR = 90;
    const padAngle = (3 * Math.PI) / 180;

    const total = riskData.reduce((sum, item) => sum + item.value, 0);
    const nonZero = riskData.filter(item => item.value > 0);
    let currentAngle = -Math.PI / 2;

    if (total > 0) {
      nonZero.forEach(item => {
        const sliceAngle = (item.value / total) * Math.PI * 2;
        const gap = nonZero.length > 1 ? Math.min(padAngle, sliceAngle * 0.25) : 0;
        const start = currentAngle + gap / 2;
        const end = currentAngle + sliceAngle - gap / 2;
        const path = svgEl('path', {
          d: donutArcPath(cx, cy, innerR, outerR, start, end),
          fill: item.color,
          style: 'cursor: pointer;',
        });
        path.addEventListener('mousemove', e => showTooltip(wrap, tooltip, e, `${item.name} : ${item.value}`));
        path.addEventListener('mouseleave', () => {
          tooltip.hidden = true;
        });
        svg.appendChild(path);
        currentAngle += sliceAngle;
      });
    }

    const legend = document.createElement('div');
    legend.className = 'chart-legend';
    riskData.forEach(item => {
      const entry = document.createElement('span');
      entry.className = 'chart-legend-item';
      entry.style.color = item.color;

      const swatch = document.createElement('span');
      swatch.className = 'chart-legend-swatch';
      swatch.style.background = item.color;

      const label = document.createElement('span');
      label.textContent = item.name;

      entry.append(swatch, label);
      legend.appendChild(entry);
    });

    wrap.append(svg, legend, tooltip);
    return wrap;
  }

  function renderRecommendationBarChart(recommendationData) {
    const wrap = document.createElement('div');
    wrap.className = 'svg-chart-wrap';

    const tooltip = document.createElement('div');
    tooltip.className = 'chart-tooltip';
    tooltip.hidden = true;

    const width = 400;
    const height = 280;
    const margin = { top: 20, right: 20, bottom: 38, left: 46 };
    const plotW = width - margin.left - margin.right;
    const plotH = height - margin.top - margin.bottom;

    const svg = svgEl('svg', { viewBox: `0 0 ${width} ${height}`, role: 'img', 'aria-label': 'Consent Recommendations' });
    const maxVal = Math.max(1, ...recommendationData.map(item => item.count));
    const yMax = Math.ceil(maxVal);
    const tickStep = Math.max(1, Math.ceil(yMax / 4));

    // Axes
    svg.appendChild(
      svgEl('line', {
        x1: margin.left,
        y1: margin.top,
        x2: margin.left,
        y2: margin.top + plotH,
        stroke: '#94a3b8',
      })
    );
    svg.appendChild(
      svgEl('line', {
        x1: margin.left,
        y1: margin.top + plotH,
        x2: margin.left + plotW,
        y2: margin.top + plotH,
        stroke: '#94a3b8',
      })
    );

    // Integer Y-axis ticks
    for (let v = 0; v <= yMax; v += tickStep) {
      const y = margin.top + plotH - (v / yMax) * plotH;
      svg.appendChild(
        svgEl('line', {
          x1: margin.left - 6,
          y1: y,
          x2: margin.left,
          y2: y,
          stroke: '#94a3b8',
        })
      );
      const tick = svgEl('text', {
        x: margin.left - 10,
        y: y + 4,
        fill: '#94a3b8',
        'font-size': 12,
        'text-anchor': 'end',
      });
      tick.textContent = String(v);
      svg.appendChild(tick);
    }

    const slotW = plotW / recommendationData.length;
    const barW = Math.min(72, slotW * 0.6);

    recommendationData.forEach((item, index) => {
      const centerX = margin.left + slotW * index + slotW / 2;
      const barH = (item.count / yMax) * plotH;
      const x = centerX - barW / 2;
      const y = margin.top + plotH - barH;
      const r = Math.min(6, barH / 2, barW / 2);

      if (barH > 0) {
        const d = [
          `M ${x} ${margin.top + plotH}`,
          `L ${x} ${y + r}`,
          `Q ${x} ${y} ${x + r} ${y}`,
          `L ${x + barW - r} ${y}`,
          `Q ${x + barW} ${y} ${x + barW} ${y + r}`,
          `L ${x + barW} ${margin.top + plotH}`,
          'Z',
        ].join(' ');
        const bar = svgEl('path', { d, fill: item.color, style: 'cursor: pointer;' });
        bar.addEventListener('mousemove', e => showTooltip(wrap, tooltip, e, `${item.name} — count : ${item.count}`));
        bar.addEventListener('mouseleave', () => {
          tooltip.hidden = true;
        });
        svg.appendChild(bar);
      }

      const xLabel = svgEl('text', {
        x: centerX,
        y: margin.top + plotH + 22,
        fill: '#94a3b8',
        'font-size': 13,
        'text-anchor': 'middle',
      });
      xLabel.textContent = item.name;
      svg.appendChild(xLabel);
    });

    wrap.append(svg, tooltip);
    return wrap;
  }

  function createStatCard(label, value, extraClass) {
    const card = document.createElement('div');
    card.className = extraClass ? `stat ${extraClass}` : 'stat';
    const p = document.createElement('p');
    p.textContent = label;
    const h2 = document.createElement('h2');
    h2.textContent = String(value);
    card.append(p, h2);
    return card;
  }

  window.CookieLensCharts = {
    createStatCard,
    renderRiskOverview(cookies) {
      const section = document.createElement('section');

      const heading = document.createElement('h2');
      heading.textContent = 'Privacy Overview';
      section.appendChild(heading);

      const low = cookies.filter(c => c.riskLevel === 'Low').length;
      const medium = cookies.filter(c => c.riskLevel === 'Medium').length;
      const high = cookies.filter(c => c.riskLevel === 'High').length;

      const stats = document.createElement('div');
      stats.className = 'stats';
      stats.append(
        createStatCard('Total Cookies', cookies.length, ''),
        createStatCard('Low Risk', low, 'low'),
        createStatCard('Medium Risk', medium, 'medium'),
        createStatCard('High Risk', high, 'high')
      );
      section.appendChild(stats);

      if (cookies.length > 0) {
        const riskData = [
          { name: 'Low Risk', value: low, color: '#4ade80' },
          { name: 'Medium Risk', value: medium, color: '#facc15' },
          { name: 'High Risk', value: high, color: '#f87171' },
        ];
        const recommendationData = [
          {
            name: 'Accept',
            count: cookies.filter(c => c.recommendation === 'Accept').length,
            color: '#4ade80',
          },
          {
            name: 'Reject',
            count: cookies.filter(c => c.recommendation === 'Reject').length,
            color: '#f87171',
          },
          {
            name: 'Customize',
            count: cookies.filter(c => c.recommendation === 'Customize').length,
            color: '#facc15',
          },
        ];

        const charts = document.createElement('div');
        charts.className = 'charts';

        const pieCard = document.createElement('div');
        pieCard.className = 'chart-card';
        const pieTitle = document.createElement('h3');
        pieTitle.textContent = 'Privacy Risk Distribution';
        pieCard.append(pieTitle, renderDonutChart(riskData));

        const barCard = document.createElement('div');
        barCard.className = 'chart-card';
        const barTitle = document.createElement('h3');
        barTitle.textContent = 'Consent Recommendations';
        barCard.append(barTitle, renderRecommendationBarChart(recommendationData));

        charts.append(pieCard, barCard);
        section.appendChild(charts);
      }

      return section;
    },
  };
})();
