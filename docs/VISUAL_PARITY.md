# CookieLens Agentic AI — Visual Parity Verification Report

**Date:** 2026-12-24  
**Browser Used:** Headless Chromium (`chromium-1161\chrome-win\chrome.exe`) via Playwright Python  
**Reference Sources (read-only):** `../CookieLens/src/main/resources/static/` (original compiled React dashboard) and `../CookieLens/extension/` (original MV3 extension)  
**Target Sources:** `CookieLens-Agentic-Ai/frontend/` (pure HTML5/CSS3/Vanilla JS) and `CookieLens-Agentic-Ai/extension/` (MV3)  
**Method:** Ephemeral localhost HTTP servers with identical deterministic JSON fixtures intercepted via Playwright `page.route("**/api/**", ...)`, `reduced_motion="reduce"`, `timezone_id="UTC"`, `locale="en-US"`, and full-page PNG decode + RGB pixel comparison (tolerance `> 2` per channel).

---

## 1. Static Asset SHA-256 Parity (8 / 8 Exact Matches)

| Target File | Original File | Size (Orig / New) | SHA-256 Match | Full SHA-256 |
|---|---|---|---|---|
| `extension/icons/icon16.png` | `extension/icons/icon16.png` | `818 B / 818 B` | **EXACT** | `0838C5336E7D630AC140BF034E76CB1329D435839A1889B64B6ECA176DCE91CE` |
| `extension/icons/icon32.png` | `extension/icons/icon32.png` | `2,112 B / 2,112 B` | **EXACT** | `707EDC2DEF28A98AC713BF989FAE31C3EB6398C33FA3C38DC0C02A8CDE336EDC` |
| `extension/icons/icon48.png` | `extension/icons/icon48.png` | `3,493 B / 3,493 B` | **EXACT** | `19C1E39959514BC1B8947211D1E2DDB4F6AEE62BD1B651601CAE1A4A1F97CCEB` |
| `extension/icons/icon128.png` | `extension/icons/icon128.png` | `9,435 B / 9,435 B` | **EXACT** | `5EA23401A78DDD43BCCCFCD032C7ED1A408B9031B0780B60197A83DE77FD51CE` |
| `frontend/favicon.svg` | `frontend/public/favicon.svg` | `9,522 B / 9,522 B` | **EXACT** | `61BC9A161DE58248288E6905425D7180F0624C2865007B97D763FDAC12043A66` |
| `extension/manifest.json` | `extension/manifest.json` | `773 B / 773 B` | **EXACT** | `DE645F665B2943BE0DB8EBB1203645A1A7C96E978F26070590098676F7124E63` |
| `extension/popup.html` | `extension/popup.html` | `3,111 B / 3,111 B` | **EXACT** | `073D2ABA5715DB5AF3485C43261E8055685D3D08E69E95409AF18020D3ADE320` |
| `extension/popup.css` | `extension/popup.css` | `18,113 B / 18,113 B` | **EXACT** | `1B33505FBAE1EFA7BF55273B4A268B2BFB8FCB1D34199A5F00DB2C6D469DBD06` |

---

## 2. Avoidable Visual Differences Fixed During Verification (`frontend/js/charts.js`)

Manual side-by-side inspection of the initial chart crops (`web_scanner_results`) revealed 4 avoidable Recharts-vs-Vanilla-SVG differences, all fixed without introducing React:

1. **Donut slice border:** Added `stroke: '#ffffff'`, `'stroke-width': 1` matching Recharts `<Pie>` default stroke.
2. **Donut legend ordering:** Sorted legend items alphabetically (`High Risk`, `Low Risk`, `Medium Risk`) matching Recharts default `<Legend>` ordering.
3. **Bar chart Y-axis headroom:** Updated `yMax` to match Recharts nice integer ticks (`0, 1, 2, 3, 4` for small counts instead of `0, 1, 2`).
4. **Bar chart bar width:** Widened bars from `Math.min(72, slotW * 0.6)` to `slotW * 0.8`.

**Measured impact:**
- `web_scanner_results` diff dropped from **`0.996%` (`54,580 px`) → `0.682%` (`37,377 px`)** (**−31.5%**).
- `web_scanner_mobile_500` diff dropped from **`2.122%` (`53,461 px`) → `1.460%` (`36,794 px`)** (**−31.2%**).

---

## 3. Side-by-Side Screenshot Pixel-Diff Results (11 Major Screens)

| Screen / Interaction State | Viewport | Full-Page Size | Diff Pixels (Before Fix) | Diff Pixels (After Fix) | Diff % (After Fix) | Status |
|---|---|---|---:|---:|---:|---|
| Web — Scanner initial | `1280×900` | `1280×946` | `0` | **`0`** | **`0.0%`** | **Pixel-identical** |
| Web — Scanner with results & charts | `1280×900` | `1280×4281` | `54,580` (`0.996%`) | **`37,377`** | **`0.682%`** | Minor SVG/Recharts chart diff |
| Web — Scanner empty (`0` cookies) | `1280×900` | `1280×946` | `0` | **`0`** | **`0.0%`** | **Pixel-identical** |
| Web — Privacy Policy Analyzer results | `1280×900` | `1280×1388` | `0` | **`0`** | **`0.0%`** | **Pixel-identical** |
| Web — Scan History records | `1280×900` | `1280×1189` | `0` | **`0`** | **`0.0%`** | **Pixel-identical** |
| Web — Mobile responsive scanner | `500×900` | `500×5039` | `53,461` (`2.122%`) | **`36,794`** | **`1.460%`** | Minor SVG/Recharts chart diff |
| Extension — Popup initial | `390×600` | `390×600` | `0` | **`0`** | **`0.0%`** | **Pixel-identical** |
| Extension — Popup cached results | `390×600` | `390×600` | `0` | **`0`** | **`0.0%`** | **Pixel-identical** |
| Extension — Expanded Cookie Analysis | `1280×900` | `1280×1826` | `0` | **`0`** | **`0.0%`** | **Pixel-identical** |
| Extension — Expanded Privacy Policy | `1280×900` | `1280×1629` | `0` | **`0`** | **`0.0%`** | **Pixel-identical** |
| Extension — Expanded Scan History | `1280×900` | `1280×1158` | `0` | **`0`** | **`0.0%`** | **Pixel-identical** |

**Summary:** **9 of 11** major screens rendered with **`0` differing pixels (`0.0%`)** at identical dimensions.

---

## 4. Remaining Differences & Honest Caveats

1. **Web dashboard charts (`0.682%` desktop / `1.460%` mobile):** The original app uses Recharts 3.11; the migrated app uses pure vanilla SVG with no React runtime. Remaining pixels are minor geometric differences in donut start angle / padding arc curvature, SVG viewBox scaling, and bar corner/axis tick positioning. Colours, legends, labels, card framing, and tooltips match the original design.
2. **Subpixel text anti-aliasing (`74 px` on one cookie card `"Party:"` label):** ClearType RGB subpixel fringe shifted slightly on the `P` glyph (`x=254..266`, `y=1276..1287`), visually indistinguishable at normal zoom.
3. **Original `extension/popup.css` missing selectors:** `.privacy-summary-grid`, `.privacy-summary-card`, `.suggestion-card`, `.privacy-icon`, `.technical-stats`, and `.analytics-overview` are undefined in both original and migrated `popup.css`, intentionally kept unchanged to preserve byte-for-byte parity.
4. **Interactive states not separately screenshot-diffed:** Hover tooltips (`chart-tooltip`), live pulsing loading animations (`pulse`), error banner states, and live unpacked Chrome extension popup chrome frame (tested via headless Chromium with mocked `chrome.*` APIs rather than Chrome's native extension toolbar window).
5. **Claim precision:** Pixel-exact `0.0%` equivalence is **verified for 9 of 11 screens** (all Chrome extension views and all non-chart web views). The 2 web chart views are **close visual matches (`0.682%` / `1.460%` diff)** — not claimed as 0-pixel-identical to Recharts.
