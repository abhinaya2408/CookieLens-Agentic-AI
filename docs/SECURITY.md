# CookieLens Security Notes & SSRF Limitations

## Controls Implemented in Feature 4

1. **Strict URL Validation (`backend/utils/url_validation.py`):**
   - Allows only public `http` and `https` URLs (rejects `file://`, `ftp://`, `javascript:`, `data:`, `gopher:`, `chrome://`, `ws://`, etc.).
   - Rejects malformed URLs, control characters, URLs > 2048 chars, backslash authority confusion, and **all embedded credentials** (`user:pass@host`, `user@host`).
   - Blocks `localhost`, `*.localhost`, `*.local`, `*.internal`, `*.home.arpa`, `metadata`, `metadata.google.internal`, and `metadata.goog`.
   - Validates IPv4 and IPv6 literals including obfuscated IPv4 notations (`2130706433`, `0x7f000001`, `0177.0.0.1`, `127.1`), IPv4-mapped IPv6 (`::ffff:127.0.0.1`), 6to4, Teredo, IPv6 zone IDs (`fe80::1%eth0`), loopback, private, link-local (including `169.254.169.254`), multicast, unspecified, reserved, CGNAT (`100.64.0.0/10`), documentation, and benchmarking ranges.
   - Resolves DNS and rejects destinations if **any** resolved IP address is non-public.

2. **Browser Hardening & Resource Bounds (`backend/utils/browser_security.py`):**
   - Pre-validates target URLs **before** launching Chromium.
   - Uses `service_workers="block"` across all browser sessions (fixing the gap in original `CookieService.java`).
   - Disables downloads (`accept_downloads=False`).
   - Intercepts all outbound requests via `context.route("**/*")` and aborts blocked destinations or requests exceeding `BROWSER_MAX_REQUESTS_PER_PAGE`.
   - Watches HTTP `3xx` `Location` redirect headers (capped at `10` redirects) and re-validates final `page.url` after navigation.
   - Enforces navigation/default timeouts and bounded concurrency (`asyncio.Semaphore`).
   - Guarantees cleanup (`page.close()`, `context.close()`, `browser.close()`, `playwright.stop()`) in `finally`.
   - Exposes `validate_agent_target_url()` so LangGraph agents/tools share a single mandatory guard.

3. **Safe API Error Responses:**
   - `UrlValidationError` maps to HTTP `400 Bad Request` with safe, original-parity messages (`Invalid website URL`, `Only HTTP and HTTPS are allowed`, `Private network URLs are not allowed`, `Invalid or unreachable website`) without exposing resolved IPs, DNS internals, or stack traces.

---

## Remaining SSRF Limitations (Important for Public Deployment)

Application-layer validation **cannot** completely eliminate SSRF on its own:

1. **DNS Rebinding (TOCTOU):**
   - A malicious DNS server can return a public IP during `UrlValidator.validate()` and switch to a private/metadata IP before Chromium opens the TCP socket (or during a redirect/keep-alive change).
2. **Chromium Internal Network Stack & Redirects:**
   - Playwright's `context.route` intercepts requests before dispatch, and `page.on("response")` detects HTTP `3xx` `Location` headers *after* the response arrives — meaning Chromium could briefly attempt a socket connection to a redirected target before cancellation if the server does not enforce egress controls.
3. **Browser-Level Side Channels:**
   - Features like DNS prefetching, WebRTC, or future Chromium protocol quirks may bypass application-level routing hooks.
4. **Requirement for Network-Level Egress Restrictions:**
   - In any **public or shared deployment**, run the Playwright worker inside an **isolated container / network namespace / sandboxed VM** with strict firewall/egress rules (e.g., iptables, nftables, VPC security groups, or an egress proxy) that block RFC 1918, loopback, link-local (`169.254.169.254`), IPv6 ULA/link-local, and internal cluster CIDRs at the TCP/IP layer.
   - Also restrict container filesystem access (read-only rootfs, no secrets mounted in the browser worker) and run Chromium under a non-root user.
