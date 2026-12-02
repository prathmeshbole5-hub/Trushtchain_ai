import fs from 'node:fs';
import path from 'node:path';
import { expect, test, type Page, type BrowserContext } from '@playwright/test';

const DIAG_DIR = process.env.PLAYWRIGHT_DIAG_DIR || '';

interface RuntimeDiagnostics {
  consoleErrors: string[];
  consoleWarnings: string[];
  pageErrors: string[];
  failedNetworkRequests: { url: string; method: string; status: number | string }[];
  loadedChunks: string[];
}

function attachDiagnostics(page: Page, diag: RuntimeDiagnostics) {
  page.on('console', (msg) => {
    const loc = msg.location()?.url || '';
    const entry = `[${msg.type()}] ${msg.text()} (${loc})`;
    if (msg.type() === 'error') {
      diag.consoleErrors.push(entry);
    } else if (msg.type() === 'warning') {
      diag.consoleWarnings.push(entry);
    }
  });
  page.on('pageerror', (err) => {
    diag.pageErrors.push(`${err.name}: ${err.message}`);
  });
  page.on('requestfailed', (req) => {
    diag.failedNetworkRequests.push({
      url: req.url(),
      method: req.method(),
      status: req.failure()?.errorText || 'FAILED',
    });
  });
  page.on('response', (res) => {
    const url = res.url();
    if (url.includes('/assets/') && (url.endsWith('.js') || url.endsWith('.css'))) {
      const name = url.split('/assets/')[1];
      if (!diag.loadedChunks.includes(name)) diag.loadedChunks.push(name);
    }
    if (res.status() >= 400) {
      diag.failedNetworkRequests.push({
        url,
        method: res.request().method(),
        status: res.status(),
      });
    }
  });
}

async function saveScreenshot(page: Page, filename: string) {
  if (!DIAG_DIR) return;
  fs.mkdirSync(DIAG_DIR, { recursive: true });
  await page.screenshot({ path: path.join(DIAG_DIR, filename), fullPage: false });
}

function writeDiagJson(filename: string, payload: unknown) {
  if (!DIAG_DIR) return;
  fs.mkdirSync(DIAG_DIR, { recursive: true });
  fs.writeFileSync(path.join(DIAG_DIR, filename), JSON.stringify(payload, null, 2));
}

async function dismissOnboardingIfOpen(page: Page) {
  const skipBtn = page.getByRole('button', { name: 'Skip onboarding' });
  if (await skipBtn.isVisible({ timeout: 2000 }).catch(() => false)) {
    await skipBtn.click();
    await expect(skipBtn).toBeHidden();
  }
}

async function registerUserAndSeedData(page: Page, email: string, orgName: string) {
  const regRes = await page.request.post('/api/auth/register', {
    data: {
      email,
      full_name: 'Phase 9.15 Test Admin',
      password: 'TestPassword123!',
      organization_name: orgName,
    },
  });
  expect(regRes.ok(), await regRes.text()).toBeTruthy();
  const regJson = await regRes.json();
  const token = regJson.access_token as string;
  const csrf = regJson.csrf_token as string;
  const orgId = regJson.user.organizations[0].organization_id as string;

  const headers = {
    Authorization: `Bearer ${token}`,
    'X-Organization-Id': orgId,
    'X-CSRF-Token': csrf,
  };

  // Seed a synthetic multi-claim report so AuditResultsPage, EvidenceGraph, Charts & Tabs have real data
  const sampleReport = [
    'ACME Synthetic Phase 9.15 Financial & Compliance Verification Document',
    'Section 1: Revenue reached USD 42.5 million in FY2026 representing 18% annual growth.',
    'Section 2: Quarterly revenue summary states USD 40.0 million total net revenue for FY2026.',
    'Section 3: SOC 2 Type II certification remains valid through December 2026 (Control Ref: SOC2-88).',
    'Section 4: Vendor disaster recovery SLA requires RTO under 30 minutes across active regions.',
  ].join('\n');

  const uploadRes = await page.request.post('/api/audits/upload', {
    headers,
    multipart: {
      file: {
        name: 'phase915_synthetic_report.txt',
        mimeType: 'text/plain',
        buffer: Buffer.from(sampleReport, 'utf-8'),
      },
    },
  });
  expect(uploadRes.ok(), await uploadRes.text()).toBeTruthy();
  const audit = await uploadRes.json();
  const auditId = audit.id as string;

  const startRes = await page.request.post(`/api/audits/${auditId}/start`, { headers });
  expect(startRes.ok(), await startRes.text()).toBeTruthy();

  // Wait up to 20s for deterministic/local audit processing completion
  let completed = false;
  let lastStatus = '';
  for (let i = 0; i < 40; i++) {
    const statusRes = await page.request.get(`/api/audits/${auditId}`, { headers });
    if (statusRes.ok()) {
      const detail = await statusRes.json();
      lastStatus = String(detail.processing_status || '').toLowerCase();
      if (lastStatus === 'completed' || lastStatus === 'failed') {
        completed = lastStatus === 'completed';
        break;
      }
    }
    await page.waitForTimeout(500);
  }
  expect(completed, `Audit ${auditId} ended with status=${lastStatus}`).toBeTruthy();

  // Create a synthetic Investigation so real investigation workspace route renders cleanly
  const invRes = await page.request.post('/api/investigations', {
    headers,
    data: {
      name: 'Phase 9.15 Browser Investigation',
      description: 'Synthetic multi-document regression verification workspace.',
    },
  });
  expect(invRes.ok(), await invRes.text()).toBeTruthy();
  const investigation = await invRes.json();
  const investigationId = investigation.id as string;

  return { token, csrf, orgId, auditId, investigationId, headers };
}

test.describe('TrustChain AI Phase 9.15 Production Preview Regression', () => {
  test('1. Production preview, backend proxy, deferred chunks, and lab performance metrics', async ({
    page,
  }) => {
    const diag: RuntimeDiagnostics = {
      consoleErrors: [],
      consoleWarnings: [],
      pageErrors: [],
      failedNetworkRequests: [],
      loadedChunks: [],
    };
    attachDiagnostics(page, diag);

    // Observer for FCP, LCP, Long Tasks before navigation
    await page.addInitScript(() => {
      (window as any).__pwMetrics = { fcp: null, lcp: null, longTasks: [] as number[] };
      try {
        new PerformanceObserver((list) => {
          for (const e of list.getEntries()) {
            if (e.name === 'first-contentful-paint') {
              (window as any).__pwMetrics.fcp = e.startTime;
            }
          }
        }).observe({ type: 'paint', buffered: true });
        new PerformanceObserver((list) => {
          const entries = list.getEntries();
          if (entries.length > 0) {
            (window as any).__pwMetrics.lcp = entries[entries.length - 1].startTime;
          }
        }).observe({ type: 'largest-contentful-paint', buffered: true });
        new PerformanceObserver((list) => {
          for (const e of list.getEntries()) {
            (window as any).__pwMetrics.longTasks.push(e.duration);
          }
        }).observe({ type: 'longtask', buffered: true });
      } catch {
        // unsupported metric observer ignored
      }
    });

    await page.goto('/', { waitUntil: 'networkidle' });

    // Confirm /health proxy works
    const healthRes = await page.request.get('/health');
    expect(healthRes.status()).toBe(200);
    const healthJson = await healthRes.json();
    expect(healthJson.status).toBe('ok');

    // Verify unauthenticated Sign In UI renders
    await expect(page.getByRole('heading', { name: 'TrustChain AI' })).toBeVisible();
    await expect(page.getByRole('button', { name: 'Sign In to Workspace' })).toBeVisible();
    await saveScreenshot(page, '01_auth_page.png');

    // Measure navigation + asset sizes
    const perfData = await page.evaluate(() => {
      const nav = performance.getEntriesByType('navigation')[0] as PerformanceNavigationTiming | undefined;
      const resources = performance.getEntriesByType('resource') as PerformanceResourceTiming[];
      const jsResources = resources
        .filter((r) => r.name.includes('/assets/') && r.name.endsWith('.js'))
        .map((r) => ({
          name: r.name.split('/assets/')[1],
          transferSize: r.transferSize,
          encodedBodySize: r.encodedBodySize,
          decodedBodySize: r.decodedBodySize,
        }));
      const cssResources = resources
        .filter((r) => r.name.includes('/assets/') && r.name.endsWith('.css'))
        .map((r) => ({
          name: r.name.split('/assets/')[1],
          transferSize: r.transferSize,
          encodedBodySize: r.encodedBodySize,
          decodedBodySize: r.decodedBodySize,
        }));
      const pw = (window as any).__pwMetrics || {};
      const tbt = (pw.longTasks || []).reduce(
        (acc: number, dur: number) => acc + Math.max(0, dur - 50),
        0
      );
      return {
        userAgent: navigator.userAgent,
        navigation: nav
          ? {
              ttfbMs: Math.round(nav.responseStart - nav.requestStart),
              domContentLoadedMs: Math.round(nav.domContentLoadedEventEnd),
              loadEventMs: Math.round(nav.loadEventEnd),
              domInteractiveMs: Math.round(nav.domInteractive),
            }
          : null,
        fcpMs: pw.fcp !== null ? Math.round(pw.fcp * 100) / 100 : null,
        lcpMs: pw.lcp !== null ? Math.round(pw.lcp * 100) / 100 : null,
        tbtMs: Math.round(tbt * 100) / 100,
        jsResources,
        cssResources,
      };
    });

    // Ensure heavy chart & graph chunks are NOT loaded on initial Auth boot
    const initialNames = diag.loadedChunks.join(',');
    expect(initialNames).toContain('index-');
    expect(initialNames).toContain('vendor-react-');
    expect(initialNames).not.toContain('EvidenceGraphView-');
    expect(initialNames).not.toContain('generateCategoricalChart-');

    // Note: /api/auth/me returning 401 when unauthenticated is expected
    const unexpectedErrors = diag.failedNetworkRequests.filter(
      (r) => !(r.url.includes('/api/auth/me') && r.status === 401)
    );
    const unexpectedConsoleErrors = diag.consoleErrors.filter(
      (msg) => !(msg.includes('/api/auth/me') && msg.includes('401'))
    );
    writeDiagJson('boot_metrics.json', { perfData, diag });

    expect(unexpectedErrors).toEqual([]);
    expect(unexpectedConsoleErrors).toEqual([]);
    expect(diag.pageErrors).toEqual([]);
  });

  test('2. Authentication: protected routes, invalid login, valid login, refresh persistence, RBAC & logout', async ({
    browser,
    page,
  }) => {
    const unique = `${Date.now()}_${Math.floor(Math.random() * 1000)}`;
    const adminEmail = `phase915_admin_${unique}@trustchain.test`;
    const viewerEmail = `phase915_viewer_${unique}@trustchain.test`;

    // 2a. Protected routes while unauthenticated must render Sign In instead of workspace
    await page.goto('/launch-readiness', { waitUntil: 'networkidle' });
    await expect(page.getByRole('button', { name: 'Sign In to Workspace' })).toBeVisible();
    await page.goto('/settings', { waitUntil: 'networkidle' });
    await expect(page.getByRole('button', { name: 'Sign In to Workspace' })).toBeVisible();

    // 2b. Invalid login shows readable error banner without crash
    await page.locator('input[type="email"]').fill('nonexistent@trustchain.test');
    await page.locator('input[type="password"]').fill('WrongPassword123!');
    await page.getByRole('button', { name: 'Sign In to Workspace' }).click();
    await expect(page.locator('form')).toContainText(/invalid|failed|credentials/i);

    // 2c. Create valid account + org via UI registration flow
    await page.getByRole('button', { name: 'Create Account' }).click();
    await page.getByPlaceholder('Alex Rivera').fill('Phase 9.15 Admin');
    await page
      .getByPlaceholder('Leave blank to join Default Organization')
      .fill(`Phase 9.15 Org ${unique}`);
    await page.locator('input[type="email"]').fill(adminEmail);
    await page.locator('input[type="password"]').fill('TestPassword123!');
    await page.getByRole('button', { name: 'Create Account & Workspace' }).click();

    // Registering from protected /settings preserves deep-linked route after auth
    await expect(page.getByRole('heading', { name: 'Settings' })).toBeVisible();
    await dismissOnboardingIfOpen(page);
    await page.goto('/', { waitUntil: 'networkidle' });
    await expect(page.getByRole('heading', { name: 'Audit Operations Overview' })).toBeVisible();

    // 2d. Session persistence across hard page refresh
    await page.reload({ waitUntil: 'networkidle' });
    await expect(page.getByRole('heading', { name: 'Audit Operations Overview' })).toBeVisible();

    // 2e. Seed Viewer member via Admin API and verify RBAC isolation in separate browser context
    const orgId = await page.evaluate(() => localStorage.getItem('tc_active_org_id') || '');
    const token = await page.evaluate(() => localStorage.getItem('tc_access_token') || '');
    const csrf = await page.evaluate(() => localStorage.getItem('tc_csrf_token') || '');
    expect(orgId).toBeTruthy();

    const invRes = await page.request.post(`/api/organizations/${orgId}/members`, {
      headers: {
        Authorization: `Bearer ${token}`,
        'X-Organization-Id': orgId,
        'X-CSRF-Token': csrf,
      },
      data: { email: viewerEmail, role: 'Viewer' },
    });
    expect(invRes.ok(), await invRes.text()).toBeTruthy();

    const resetReq = await page.request.post('/api/auth/password-reset-request', {
      data: { email: viewerEmail },
    });
    expect(resetReq.ok()).toBeTruthy();
    const devResetToken = (await resetReq.json()).dev_reset_token;
    const resetConfirm = await page.request.post('/api/auth/password-reset-confirm', {
      data: { reset_token: devResetToken, new_password: 'ViewerPassword123!' },
    });
    expect(resetConfirm.ok()).toBeTruthy();

    const viewerCtx: BrowserContext = await browser.newContext();
    const viewerPage = await viewerCtx.newPage();
    await viewerPage.goto('/', { waitUntil: 'networkidle' });
    await viewerPage.locator('input[type="email"]').fill(viewerEmail);
    await viewerPage.locator('input[type="password"]').fill('ViewerPassword123!');
    await viewerPage.getByRole('button', { name: 'Sign In to Workspace' }).click();
    await expect(viewerPage.getByRole('heading', { name: 'Audit Operations Overview' })).toBeVisible();
    await dismissOnboardingIfOpen(viewerPage);

    // Viewer should be denied admin Monitoring metrics (RBAC message visible)
    await viewerPage.goto('/monitoring', { waitUntil: 'networkidle' });
    await expect(
      viewerPage.getByText('System monitoring requires Organization Admin or Super Admin role.')
    ).toBeVisible();

    // Viewer upload endpoint returns 403
    const viewerToken = await viewerPage.evaluate(() => localStorage.getItem('tc_access_token') || '');
    const viewerCsrf = await viewerPage.evaluate(() => localStorage.getItem('tc_csrf_token') || '');
    const viewerUpload = await viewerPage.request.post('/api/audits/upload', {
      headers: {
        Authorization: `Bearer ${viewerToken}`,
        'X-Organization-Id': orgId,
        'X-CSRF-Token': viewerCsrf,
      },
      multipart: {
        file: { name: 'forbidden.txt', mimeType: 'text/plain', buffer: Buffer.from('test') },
      },
    });
    expect(viewerUpload.status()).toBe(403);
    await viewerCtx.close();

    // 2f. Logout returns user to AuthPage and revokes workspace access
    await page.getByTitle('Sign out').click();
    await expect(page.getByRole('button', { name: 'Sign In to Workspace' })).toBeVisible();
    await page.goto('/launch-readiness', { waitUntil: 'networkidle' });
    await expect(page.getByRole('button', { name: 'Sign In to Workspace' })).toBeVisible();
  });

  test('3. Direct navigation, page refresh, missing IDs, onboarding wizard, charts & lazy tabs', async ({
    page,
  }) => {
    const diag: RuntimeDiagnostics = {
      consoleErrors: [],
      consoleWarnings: [],
      pageErrors: [],
      failedNetworkRequests: [],
      loadedChunks: [],
    };
    attachDiagnostics(page, diag);

    const unique = `${Date.now()}_${Math.floor(Math.random() * 1000)}`;
    const email = `phase915_e2e_${unique}@trustchain.test`;

    // Register & seed real audit + investigation via API (sets HttpOnly auth cookies on context)
    const seeded = await registerUserAndSeedData(page, email, `E2E Org ${unique}`);

    await page.goto('/', { waitUntil: 'networkidle' });
    await page.evaluate(
      ({ token, csrf, orgId }) => {
        localStorage.setItem('tc_access_token', token);
        localStorage.setItem('tc_csrf_token', csrf);
        localStorage.setItem('tc_active_org_id', orgId);
      },
      { token: seeded.token, csrf: seeded.csrf, orgId: seeded.orgId }
    );
    await page.reload({ waitUntil: 'networkidle' });
    await expect(page.getByRole('heading', { name: 'Audit Operations Overview' })).toBeVisible();
    await dismissOnboardingIfOpen(page);

    // Dashboard Chart rendering (Recharts)
    await expect(page.locator('.recharts-surface').first()).toBeVisible();
    await saveScreenshot(page, '02_dashboard.png');

    // Onboarding Wizard open/close interaction
    await page.getByTitle('Product Tour & Onboarding').click();
    await expect(page.getByRole('heading', { name: 'Welcome to TrustChain AI' })).toBeVisible();
    await saveScreenshot(page, '03_onboarding_wizard.png');
    await page.getByRole('button', { name: 'Skip onboarding' }).click();
    await expect(page.getByRole('heading', { name: 'Welcome to TrustChain AI' })).toBeHidden();

    // Direct navigation & hard reload across required routes
    const routeChecks: { url: string; heading: RegExp | string; shot?: string }[] = [
      { url: '/', heading: 'Audit Operations Overview' },
      {
        url: '/launch-readiness',
        heading: 'Launch Readiness & Verification Center',
        shot: '04_launch_readiness.png',
      },
      { url: '/evaluation-lab', heading: 'Evaluation & Annotation Lab', shot: '05_evaluation_lab.png' },
      { url: '/knowledge-graph', heading: 'Knowledge Graph Explorer', shot: '06_knowledge_graph.png' },
      { url: '/settings', heading: 'Settings', shot: '07_settings.png' },
    ];

    for (const rc of routeChecks) {
      await page.goto(rc.url, { waitUntil: 'networkidle' });
      await expect(page.getByRole('heading', { name: rc.heading })).toBeVisible();
      await expect(page.getByRole('link', { name: 'Dashboard', exact: true })).toBeVisible();
      if (rc.shot) await saveScreenshot(page, rc.shot);

      await page.reload({ waitUntil: 'networkidle' });
      await expect(page.getByRole('heading', { name: rc.heading })).toBeVisible();
      await expect(page.getByRole('link', { name: 'Dashboard', exact: true })).toBeVisible();
    }

    // Chart verification on ModelPerformancePage (/self-audit)
    await page.goto('/self-audit', { waitUntil: 'networkidle' });
    await page.reload({ waitUntil: 'networkidle' });
    await expect(page.locator('aside nav').getByText('Self-Audit')).toBeVisible();

    // Missing Audit ID graceful handling (/audits/AUD-TEST/results) + refresh
    await page.goto('/audits/AUD-TEST/results', { waitUntil: 'networkidle' });
    await expect(page.getByText('Unable to load audit results')).toBeVisible();
    await page.reload({ waitUntil: 'networkidle' });
    await expect(page.getByText('Unable to load audit results')).toBeVisible();

    // Real Seeded Investigation route + refresh
    await page.goto(`/investigations/${seeded.investigationId}`, { waitUntil: 'networkidle' });
    await expect(page.getByText('Phase 9.15 Browser Investigation')).toBeVisible();
    await page.reload({ waitUntil: 'networkidle' });
    await expect(page.getByText('Phase 9.15 Browser Investigation')).toBeVisible();

    // Missing Investigation ID check (/investigations/INV-TEST) + refresh
    await page.goto('/investigations/INV-TEST', { waitUntil: 'networkidle' });
    await expect(page.getByText('Unable to load investigation')).toBeVisible();
    await saveScreenshot(page, '08_inv_test_state.png');
    await page.reload({ waitUntil: 'networkidle' });
    await expect(page.getByText('Unable to load investigation')).toBeVisible();

    // Real Seeded Audit Results Page -> verify PieChart + Lazy-loaded EvidenceGraph & Phase-2 Tabs
    await page.goto(`/audits/${seeded.auditId}/results`, { waitUntil: 'networkidle' });
    await expect(page.getByText('phase915_synthetic_report.txt')).toBeVisible();
    await expect(page.locator('.recharts-surface').first()).toBeVisible();
    await saveScreenshot(page, '09_audit_results_overview.png');

    // EvidenceGraph chunk should not be loaded before clicking Evidence Graph tab
    const beforeGraphTab = diag.loadedChunks.some((c) => c.startsWith('EvidenceGraphView-'));
    expect(beforeGraphTab).toBe(false);

    // Click Evidence Graph tab -> lazy loads @xyflow/react
    await page.getByRole('button', { name: 'Evidence Graph' }).click();
    await expect(page.locator('.react-flow')).toBeVisible();
    const afterGraphTab = diag.loadedChunks.some(
      (c) => c.startsWith('EvidenceGraphView-') && c.endsWith('.js')
    );
    expect(afterGraphTab).toBe(true);
    await saveScreenshot(page, '10_evidence_graph.png');

    // Click Source Provenance, Decision Trace, Feedback, and AI Assistant tabs
    await page.getByRole('button', { name: 'Source Provenance' }).click();
    await page.waitForLoadState('networkidle');
    await saveScreenshot(page, '11_source_provenance.png');

    await page.getByRole('button', { name: 'Decision Trace' }).click();
    await page.waitForLoadState('networkidle');

    await page.getByRole('button', { name: 'Feedback' }).click();
    await page.waitForLoadState('networkidle');

    await page.getByRole('button', { name: 'AI Assistant' }).click();
    await page.waitForLoadState('networkidle');

    // Hard reload on real AuditResultsPage URL
    await page.reload({ waitUntil: 'networkidle' });
    await expect(page.getByText('phase915_synthetic_report.txt')).toBeVisible();

    writeDiagJson('interaction_diagnostics.json', {
      seeded,
      diag,
    });

    // Fail if any asset chunk failed (status >= 400 on /assets/) or uncaught JS error occurred
    const assetFailures = diag.failedNetworkRequests.filter((r) => r.url.includes('/assets/'));
    expect(assetFailures).toEqual([]);
    expect(diag.pageErrors).toEqual([]);
  });
});
