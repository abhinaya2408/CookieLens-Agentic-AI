# CookieLens Chrome Extension (Manifest V3)

Copied from the original `../CookieLens/extension` directory with **byte-for-byte unmodified icons**, `manifest.json`, `popup.html`, and `popup.css`, preserving exact visual design, branding, dimensions, colours, fonts, animations, storage keys, and API contracts (`http://localhost:8080/*`).

## Loading the Unpacked Extension in Chrome

1. Start the FastAPI backend on `localhost:8080`:
   ```cmd
   uvicorn backend.main:app --host 127.0.0.1 --port 8080 --reload
   ```
   *(If `localhost` resolves to IPv6 `::1` on your machine, start with `--host localhost --port 8080` instead.)*
2. Open Google Chrome and navigate to `chrome://extensions`.
3. Enable **Developer mode** (top-right toggle).
4. Click **Load unpacked** and select this `CookieLens-Agentic-Ai\extension` folder.
5. Pin **CookieLens** to the toolbar and open any public `http://` or `https://` website.

## Verified Differences vs. Original
- `icons/icon{16,32,48,128}.png`: **byte-for-byte identical** (SHA-256 verified).
- `manifest.json`, `popup.html`, `popup.css`: **byte-for-byte identical**.
- `popup.js`: Single essential copy update in the network-error message (`"Make sure Spring Boot is running."` → `"Make sure the CookieLens backend is running."`).
- Untrusted content audit: All cookie metadata, AI explanations, policy summaries, evidence excerpts, and website URLs render via `textContent` (safe against script injection). Only numeric counters and static templates use `innerHTML`.
