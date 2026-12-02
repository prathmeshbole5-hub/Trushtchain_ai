# TrustChain AI — Phase 9.15 Report: Real Browser Verification & Frontend Regression Testing

**Assessed Application Version**: `0.9.0-phase9`  
**Verification Date**: `2026-12-01`  
**Overall Result**: **Passed in Real Chromium (`3 passed` / `37.1s` in Playwright Chromium `159.0.8154.6`)** after fixing 3 verified runtime/layout defects discovered during browser testing. Live Chrome MCP remote debugging (`chrome-devtools` on host user profile) remained **Blocked** (`DevToolsActivePort` absent because Chrome was not launched with remote debugging).

---

## 1. Browser & Runtime Environment Diagnostics

- **OS / Runtime**: Windows 11 (`x64`), Node.js `v24.19.0`, npm `11.17.0`, Python `3.13.14`
- **Playwright & Browser Versions**:
  - `@playwright/test`: `^1.65.1` (`Version 1.65.1`)
  - Playwright Chromium (`chromium-1255` / `chromium_headless_shell-1255`): **Chrome for Testing `159.0.8154.6`** (`Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/159.0.8154.6 Safari/537.36`)
- **Installed Host Browsers & Chrome Remote Debugging Diagnosis**:
  - Installed executables found on host: `C:\Program Files\Google\Chrome\Application\chrome.exe` (`158.0.8127.89`) and `C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe` (`158.0.4370.45`).
  - Why Chrome remote debugging failed: `C:\Users\prath\AppData\Local\Google\Chrome\User Data\DevToolsActivePort` returned `False`, and `Get-Process chrome` returned zero running Chrome instances, so the remote-debugging attach flow could not find an active debugging port (`ENOENT`).
  - Resolution: Installed `@playwright/test` (`1.65.1`) and Playwright's managed Chromium (`159.0.8154.6`) to execute real browser verification locally without modifying global Chrome settings.

---

## 2. Test Cases & Execution Results

Executed via `npx playwright test --reporter=list` (`frontend/tests/e2e/regression.spec.ts`) against `uvicorn app.main:app --port 8000` + Vite production preview `npx vite preview --host 127.0.0.1 --port 4173`:

| Suite / Case | Coverage | Result | Duration |
|---|---|---|---|
| **Test 1**: Production preview, backend proxy, deferred chunks & lab performance | Boot `/`, `/health` preview proxy (`200 ok`), Auth UI render, zero failed JS/CSS chunks, deferred chart/graph chunk isolation, lab performance telemetry | **Passed** | `1.6s` |
| **Test 2**: Auth, protected routes, invalid login, valid registration, refresh persistence, RBAC & logout | Unauthenticated `/launch-readiness` & `/settings` guard (`AuthPage`), invalid login `401` error banner, UI account/org registration with deep-link landing preservation, `page.reload()` session persistence, Viewer RBAC denial on `/monitoring` & `403` on `/api/audits/upload`, sidebar Sign out & post-logout route lock | **Passed** | `7.8s` |
| **Test 3**: Direct routes, hard refreshes, missing IDs, onboarding, charts & lazy tabs | Recharts rendering on `/` (`DashboardPage`) & `/self-audit`, `OnboardingWizard` open/close, direct nav + `page.reload()` across `/`, `/launch-readiness`, `/evaluation-lab`, `/knowledge-graph`, `/settings`, `/audits/AUD-TEST/results`, `/investigations/INV-TEST`, seeded `/investigations/<id>`, seeded `/audits/<id>/results` (`Overview` PieChart, lazy `EvidenceGraphView` `@xyflow/react` tab, `Source Provenance`, `Decision Trace`, `Feedback`, `AI Assistant`) | **Passed** | `19.6s` |
| **Host Chrome Remote-Debug Subagent** | Browser MCP attach via default profile `DevToolsActivePort` | **Blocked** | — |

**Blocked / Not Tested Reason**:
- **Live host Chrome profile attach (`chrome-devtools` subagent)**: **Blocked** (`DevToolsActivePort` missing; Chrome not running with `--remote-debugging-port`). Replaced with full managed Chromium (`159.0.8154.6`) via Playwright.
- **Nginx Docker container runtime**: **Not tested** in this phase (`docker` unavailable locally); production SPA routing behavior was verified in Vite `preview` (matching `frontend/nginx.conf`'s `/api`, `/health`, `/ready`, `/metrics`, and SPA fallback rules).

---

## 3. Defects Discovered & Fixes Applied

Real-browser Chromium execution uncovered **3 functional defects** (no visual redesigns or extra bundle optimizations were performed):

1. **Defect #1 (Critical Layout Bug) — Fixed desktop sidebar clipped footer on standard laptop viewports (`frontend/src/layouts/AppLayout.tsx`)**:
   - *Discovery*: At `1440x900` in Chromium, the 20-link sidebar navigation overflowed vertical height inside `<aside className="hidden lg:fixed lg:inset-y-0 ...">`, pushing the bottom footer (`Organization` switcher, `Product Tour & Onboarding`, and `Sign out` button) below the viewport where neither users nor Playwright could scroll to click them without zooming.
   - *Fix*: Added `overflow-hidden` to the sidebar root container, `min-h-0 flex-1 flex-col` on the upper wrapper, `flex-1 overflow-y-auto` on `<nav>`, and `shrink-0` on Brand header & bottom footer so nav items scroll cleanly while account/org controls stay anchored on screen.
2. **Defect #2 (Proxy Parity Bug) — Missing `/metrics` and `/ready` Vite proxy routes (`frontend/vite.config.ts`)**:
   - *Discovery*: On `MonitoringPage` (`/monitoring`), `fetch('/metrics')` hit Vite's SPA HTML fallback instead of FastAPI `:8000`, causing `res.json()` to throw `SyntaxError` (`Unable to load monitoring metrics.`) instead of returning live metrics for Admins or displaying the RBAC denial message for Viewers.
   - *Fix*: Added `/ready` and `/metrics` proxies to both `server.proxy` and `preview.proxy` in `frontend/vite.config.ts`, aligning dev/preview behavior with `frontend/nginx.conf`.
3. **Defect #3 (Unhandled Error & Infinite Skeleton Bug) — Missing investigation ID hung indefinitely (`frontend/src/pages/InvestigationWorkspacePage.tsx`)**:
   - *Discovery*: `loadResults()` had `try ... finally` without `catch`, and `if (loading || !results)` rendered a permanent pulsing skeleton with an unhandled Promise rejection whenever `/api/investigations/INV-TEST/results` returned `404`.
   - *Fix*: Added `error` state + `catch` handler in `loadResults()`, and rendered `EmptyState` (`Unable to load investigation` + `Back to Investigations`) matching `AuditResultsPage.tsx`.

Post-fix `npm run build` (`tsc -b && vite build`) exited `0` in `4.83s` with zero TypeScript errors and zero Vite chunk warnings.

---

## 4. Laboratory Performance Measurements

> **Important**: Numbers below are **controlled local laboratory measurements** collected in headless Chromium (`159.0.8154.6`) against local loopback (`127.0.0.1:4173` Vite preview -> `127.0.0.1:8000` Uvicorn), **not** real-user field telemetry or CrUX Core Web Vitals (CLS was not sampled over interactive scroll sessions; TBT is approximated from browser `longtask` entries > 50 ms during initial boot).

- **Navigation & Paint Timing (`/` unauthenticated boot, `boot_metrics.json`)**:
  - TTFB (`responseStart - requestStart`): **`2 ms`**
  - DOM Interactive: **`12 ms`**
  - DOMContentLoaded: **`150 ms`**
  - Window `loadEventEnd`: **`150 ms`**
  - First Contentful Paint (`FCP`): **`644 ms`**
  - Largest Contentful Paint (`LCP`): **`644 ms`**
  - Total Blocking Time (`TBT`, `longtask > 50ms`): **`0 ms`**
- **Measured Initial Boot Asset Transfer Sizes (Decoded -> Wire Transfer)**:
  - `index-s3yQ6sF7.js`: `18,221 B` decoded -> **`6,115 B`** transferred (`5,815 B` encoded)
  - `vendor-react-DDyAUGdT.js`: `183,604 B` decoded -> **`60,742 B`** transferred (`60,442 B` encoded)
  - `vendor-icons-CJWTURLv.js`: `34,996 B` decoded -> **`7,097 B`** transferred (`6,797 B` encoded)
  - `AuthPage-BT1DxwmR.js`: `4,338 B` decoded -> **`1,642 B`** transferred (`1,342 B` encoded)
  - `index-gujnQRF4.css`: `31,931 B` decoded -> **`6,679 B`** transferred (`6,379 B` encoded)
  - **Total Initial JS Transferred on Boot**: **`75,596 B` (~73.8 KiB)** across 4 JS files (`+ 6,679 B` CSS).
- **Deferred Chunk Loading Verified in Network Trace**:
  - `EvidenceGraphView-*.js` + `EvidenceGraphView-*.css` (`@xyflow/react`) and `generateCategoricalChart-*.js` (`recharts`) did **not** load on `/` initial boot.
  - On `AuditResultsPage`, `EvidenceGraphView` remained unloaded while viewing the `Overview` tab (`PieChart`), and loaded on demand with HTTP `200` strictly upon clicking the **Evidence Graph** tab.

---

## 5. Runtime Diagnostics (Console & Network)

- **Uncaught JS Exceptions (`pageerror`)**: **0** across all 3 suites after fixes.
- **Console Warnings**: **0** across all recorded diagnostic sessions.
- **Asset / Dynamic Import Failures (`/assets/*.js`, `/assets/*.css`)**: **0** (all lazy route/tab chunks loaded with HTTP `200`).
- **Expected / Negative-Test HTTP Responses Captured in Trace**:
  - `GET /api/auth/me -> 401` during initial unauthenticated `/` boot (`boot_metrics.json`, expected unauthenticated check).
  - `GET /api/audits/AUD-TEST/results` & `quality-summary -> 404` and `GET /api/investigations/INV-TEST/results -> 404` during intentional nonexistent-ID route tests (`interaction_diagnostics.json`).
  - `POST /api/onboarding/progress` & `GET /api/audits/AUD-BBAE0308/chat -> net::ERR_ABORTED` when test immediately navigated/reloaded while optional background telemetry/chat fetches were in flight.

---

## 6. Captured Verification Screenshots

Stored in the conversation artifact folder (`phase9_15_screenshots`):
- `01_auth_page.png` — Unauthenticated Sign-In screen
- `02_dashboard.png` — Authenticated Dashboard with KPI cards, Recent Reports & Recharts chart
- `03_onboarding_wizard.png` — Lazy-loaded Onboarding Wizard modal open over Dashboard
- `04_launch_readiness.png` — Launch Readiness & Verification Center (showing pinned sidebar footer & active staging blockers)
- `05_evaluation_lab.png` — Evaluation & Annotation Lab after direct navigation & refresh
- `06_knowledge_graph.png` — Knowledge Graph Explorer after direct navigation & refresh
- `07_settings.png` — Settings page after direct navigation & refresh
- `08_inv_test_state.png` — `/investigations/INV-TEST` graceful `Unable to load investigation` empty state
- `09_audit_results_overview.png` — Seeded Audit Results Overview tab with Recharts PieChart
- `10_evidence_graph.png` — Lazy-loaded `@xyflow/react` Evidence Graph canvas rendered on tab click
- `11_source_provenance.png` — Lazy-loaded Source Provenance tab

---

## 7. Remaining Production Risks

1. **Docker/Nginx Runtime Parity**: Verified against `vite preview` proxy locally; live Nginx static serving + gzip/brotli headers + backend reverse proxy still need verification once Docker is available on staging.
2. **Real-User Network Latency on Multi-Step Lazy Tabs**: On slower cellular/WAN links, clicking **Evidence Graph** (`186.7 kB` uncompressed / `~59 kB` gzip) or chart-heavy routes triggers an initial async fetch; the bright `PageLoadingFallback` spinner mitigates visual flash, though first tab switch has network latency on cold cache.
3. **E2E Test Artifacts in SQLite DB**: Running `npm run test:e2e` registers fresh timestamped test orgs/users in the local SQLite database; CI should execute against an ephemeral/clean database.
