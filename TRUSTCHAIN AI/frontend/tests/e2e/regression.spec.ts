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
  if (await skipBtn.isVisible({ timeout: 2500 }).catch(() => false)) {
    await skipBtn.click();
    await expect(skipBtn).toBeHidden();
  }
}

async function setupMockedUiRoutes(page: Page, orgId: string) {
  let onboardingSkipped = false;
  const mockUser = {
    id: 'USR-MOCK-915',
    email: 'mock_ui_915@trustchain.test',
    full_name: 'Mocked UI Admin',
    is_super_admin: false,
    onboarding_completed: false,
    onboarding_skipped: false,
    onboarding_step: 0,
    organizations: [
      {
        organization_id: orgId,
        name: 'Phase 9.15 Mocked Org',
        slug: 'mock-org-915',
        role: 'Organization Admin',
        retention_days: 365,
      },
    ],
  };

  const mockAuditDetail = {
    id: 'AUD-MOCK-915',
    document_filename: 'phase915_synthetic_report.txt',
    file_type: 'txt',
    file_size: 420,
    page_count: 1,
    upload_timestamp: '2026-12-05T10:00:00Z',
    started_at: '2026-12-05T10:00:01Z',
    completed_at: '2026-12-05T10:00:04Z',
    processing_status: 'completed',
    assessment: 'Review required',
    analysis_mode: 'deterministic',
    error_message: null,
    claims_count: 2,
    evidence_count: 2,
    issues_count: 1,
    missing_count: 1,
    summary_data: {
      supported_claims: 1,
      partially_supported_claims: 0,
      contradicted_claims: 1,
      needs_review_claims: 0,
      unverified_claims: 0,
      evidence_coverage_pct: 100,
    },
    document_metadata: { title: 'Phase 9.15 Synthetic Report' },
    recommendations: [
      {
        priority: 'high',
        category: 'Financial Reconciliation',
        title: 'Reconcile FY2026 Revenue Total',
        action: 'Cross-check Section 1 ($42.5M) against Section 2 ($40.0M).',
        page_references: [1],
      },
    ],
    stages: [],
  };

  await page.route('**/api/**', async (route) => {
    const req = route.request();
    const url = new URL(req.url());
    const pathname = url.pathname;
    const method = req.method();

    if (pathname === '/api/auth/me') {
      return route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({ ...mockUser, onboarding_skipped: onboardingSkipped }),
      });
    }
    if (pathname === '/api/onboarding/status') {
      return route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({
          user_id: mockUser.id,
          onboarding_completed: false,
          onboarding_skipped: onboardingSkipped,
          onboarding_step: 0,
          should_show: !onboardingSkipped,
        }),
      });
    }
    if (pathname === '/api/onboarding/progress' && method === 'POST') {
      const body = req.postDataJSON() || {};
      if (body.skipped === true) onboardingSkipped = true;
      return route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({
          onboarding_completed: Boolean(body.completed),
          onboarding_skipped: onboardingSkipped,
          onboarding_step: Number(body.step || 0),
          should_show: !onboardingSkipped && !body.completed,
        }),
      });
    }
    if (pathname === '/api/dashboard') {
      return route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({
          total_reports_audited: 1,
          claims_analyzed: 2,
          reports_requiring_review: 1,
          contradictions_detected: 1,
          total_findings_reviewed: 1,
          confirmed_findings: 1,
          false_positives: 0,
          audits_with_feedback: 1,
          status_breakdown: [
            { name: 'Evidence-supported', value: 1 },
            { name: 'Review required', value: 1 },
          ],
          recent_activity: [
            {
              audit_id: 'AUD-MOCK-915',
              filename: 'phase915_synthetic_report.txt',
              status: 'completed',
              assessment: 'Review required',
              timestamp: '2026-12-05T10:00:04Z',
            },
          ],
          recent_reports: [mockAuditDetail],
        }),
      });
    }
    if (pathname === '/api/audits/AUD-TEST/results') {
      return route.fulfill({
        status: 404,
        contentType: 'application/json',
        body: JSON.stringify({ detail: 'Audit AUD-TEST not found' }),
      });
    }
    if (pathname === '/api/investigations/INV-TEST/results') {
      return route.fulfill({
        status: 404,
        contentType: 'application/json',
        body: JSON.stringify({ detail: 'Investigation INV-TEST not found' }),
      });
    }
    if (pathname === '/api/investigations/INV-MOCK-915/results') {
      return route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({
          investigation: {
            id: 'INV-MOCK-915',
            name: 'Phase 9.15 Browser Investigation',
            description: 'Fast mocked regression verification workspace.',
            processing_status: 'completed',
            assessment: 'Review required',
            approval_status: 'In review',
            created_at: '2026-12-05T10:00:00Z',
            started_at: '2026-12-05T10:00:01Z',
            completed_at: '2026-12-05T10:00:04Z',
            summary_data: {},
            recommendations: [],
            error_message: null,
            documents: [
              {
                id: 'INVDOC-1',
                investigation_id: 'INV-MOCK-915',
                audit_id: 'AUD-MOCK-915',
                document_role: 'primary_report',
                added_at: '2026-12-05T10:00:00Z',
                document_filename: 'phase915_synthetic_report.txt',
                file_type: 'txt',
                page_count: 1,
                processing_status: 'completed',
                assessment: 'Review required',
                claims_count: 2,
              },
            ],
            findings_count: 0,
          },
          findings: [],
          claims: [],
          approvals: [],
        }),
      });
    }
    if (pathname === '/api/audits/AUD-MOCK-915/results') {
      return route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({
          audit: mockAuditDetail,
          claims: [
            {
              id: 'CLM-M1',
              audit_id: 'AUD-MOCK-915',
              claim_code: 'CLM-01',
              text: 'Revenue reached USD 42.5 million in FY2026.',
              category: 'Financial Metric',
              page_number: 1,
              original_context: 'Section 1: Revenue reached USD 42.5 million in FY2026.',
              numerical_values: [{ raw: '42.5 million', value: 42500000, currency: 'USD', unit: 'million' }],
              entities: ['FY2026'],
              dates: ['2026'],
              priority: 'high',
              status: 'Contradicted by available evidence',
              explanation: 'Conflicts with Section 2 figure of USD 40.0 million.',
              extraction_metadata: {},
              evidence_count: 1,
            },
            {
              id: 'CLM-M2',
              audit_id: 'AUD-MOCK-915',
              claim_code: 'CLM-02',
              text: 'SOC 2 Type II certification remains valid through December 2026.',
              category: 'Compliance',
              page_number: 1,
              original_context: 'Section 3: SOC 2 Type II valid through December 2026.',
              numerical_values: [],
              entities: ['SOC 2 Type II'],
              dates: ['December 2026'],
              priority: 'medium',
              status: 'Supported by available evidence',
              explanation: 'Supported by internal control reference.',
              extraction_metadata: {},
              evidence_count: 1,
            },
          ],
          evidence: [
            {
              id: 'EVD-M1',
              audit_id: 'AUD-MOCK-915',
              claim_id: 'CLM-M1',
              claim_code: 'CLM-01',
              claim_text: 'Revenue reached USD 42.5 million in FY2026.',
              evidence_code: 'EVD-01',
              evidence_text: 'Section 2 states USD 40.0 million total net revenue.',
              source_document: 'phase915_synthetic_report.txt',
              page_number: 1,
              relationship_type: 'Contradicting',
              similarity_score: 0.91,
              verification_status: 'Contradicted',
              rationale: 'Numerical mismatch ($42.5M vs $40.0M)',
              source_metadata: {},
            },
          ],
          issues: [
            {
              id: 'ISS-M1',
              audit_id: 'AUD-MOCK-915',
              issue_code: 'ISS-01',
              issue_type: 'Contradiction',
              title: 'FY2026 Revenue Discrepancy',
              description: '$42.5M vs $40.0M across sections',
              explanation: 'Section 1 and Section 2 disagree on net FY2026 revenue.',
              related_claims: ['CLM-01'],
              page_references: [1],
              conflicting_values: [],
              priority: 'high',
              review_status: 'Needs review',
              what_to_review: 'Verify audited GL.',
            },
          ],
          missing_information: [
            {
              id: 'MIS-M1',
              audit_id: 'AUD-MOCK-915',
              gap_code: 'GAP-01',
              title: 'Audited Cash Flow Tie-Out',
              description: 'No audited tie-out schedule attached.',
              why_it_matters: 'Required to reconcile Section 1 and Section 2 totals.',
              category: 'Supporting Schedule',
              priority: 'high',
              related_claims: ['CLM-01'],
              page_context: 'Page 1',
              availability_note: 'Missing from uploaded file',
            },
          ],
        }),
      });
    }
    if (pathname === '/api/audits/AUD-MOCK-915/graph') {
      return route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({
          audit_id: 'AUD-MOCK-915',
          nodes: [
            { id: 'RPT-1', node_type: 'report', label: 'phase915_synthetic_report.txt', subtitle: 'Report', data: {} },
            { id: 'CLM-M1', node_type: 'claim', label: 'CLM-01', subtitle: 'Revenue $42.5M', data: {} },
            { id: 'EVD-M1', node_type: 'evidence', label: 'EVD-01', subtitle: 'Contradicting ($40.0M)', data: { relationship_type: 'Contradicting' } },
          ],
          edges: [
            { id: 'E1', source: 'RPT-1', target: 'CLM-M1', relationship: 'contains', label: 'contains', edge_type: 'contains' },
            { id: 'E2', source: 'EVD-M1', target: 'CLM-M1', relationship: 'contradicts', label: 'contradicts', edge_type: 'contradicts' },
          ],
          stats: { nodes: 3, edges: 2 },
        }),
      });
    }
    if (pathname === '/api/audits/AUD-MOCK-915/provenance') {
      return route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({
          audit_id: 'AUD-MOCK-915',
          document_filename: 'phase915_synthetic_report.txt',
          sources: [],
          claim_provenance: [],
          evidence_provenance: [],
          verification_limitation_note: 'Mocked UI provenance bundle.',
        }),
      });
    }
    if (pathname === '/api/audits/AUD-MOCK-915/trace') {
      return route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({
          audit_id: 'AUD-MOCK-915',
          document_id: 'DOC-MOCK-915',
          document: 'phase915_synthetic_report.txt',
          document_hash: 'sha256-mock-915',
          document_metadata: {},
          assessment: 'Review required',
          claims_analyzed: 2,
          evidence_matched: 1,
          contradictions_detected: 1,
          missing_information: 1,
          analysis_mode: 'deterministic',
          model_provider: 'deterministic',
          model_name: 'deterministic',
          model_version: '1.0',
          prompt_version: 'v1',
          audit_timestamp: '2026-12-05T10:00:00Z',
          completed_at: '2026-12-05T10:00:04Z',
          processing_duration_seconds: 3.0,
          audit_status: 'completed',
          stages: [],
          events: [],
          structured_record: {},
        }),
      });
    }
    if (pathname === '/api/audits/AUD-MOCK-915/feedback') {
      return route.fulfill({ status: 200, contentType: 'application/json', body: '[]' });
    }
    if (pathname === '/api/audits/AUD-MOCK-915/quality-summary') {
      return route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({
          audit_id: 'AUD-MOCK-915',
          processing_duration_seconds: 3.0,
          estimated_cost_usd: 0.0012,
          finding_provenance: {
            ai_generated: 2,
            evidence_supported: 1,
            independently_verified: 0,
            human_confirmed: 0,
            unresolved: 1,
            rejected: 0,
          },
          supported_claims: 1,
          partially_supported_claims: 0,
          contradicted_claims: 1,
          unverified_claims: 0,
          needs_review_claims: 0,
          human_reviewed_count: 1,
        }),
      });
    }
    if (pathname === '/api/readiness/summary') {
      return route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({
          overall_state: 'Launch Ready',
          passed_percentage: 100,
          blockers: [],
          items: [],
        }),
      });
    }
    if (pathname === '/api/evaluation/datasets' || pathname === '/api/evaluation/runs' || pathname === '/api/knowledge-graph/entities' || pathname === '/api/knowledge-graph/relationships' || pathname === '/api/models/evaluations') {
      return route.fulfill({ status: 200, contentType: 'application/json', body: '[]' });
    }
    if (pathname === '/api/evaluation/compare') {
      return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ baseline: null, latest: null, comparison: {} }) });
    }
    if (pathname === '/api/feedback/analytics') {
      return route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({
          total_findings_reviewed: 1,
          verified_sample_size: 1,
          confirmed_findings: 1,
          unconfirmed_findings: 0,
          false_positives: 0,
          missed_issues: 0,
          audits_with_feedback: 1,
          metrics_available: true,
          metrics_note: 'Mocked UI metrics.',
          precision: 1.0,
          recall: 1.0,
          f1_score: 1.0,
          false_positive_rate: 0.0,
          false_negative_rate: 0.0,
          claim_extraction_accuracy: 1.0,
          evidence_classification_accuracy: 1.0,
          feedback_distribution: [{ name: 'Confirmed', value: 1 }],
          error_categories: [],
          performance_over_time: [],
          recent_feedback: [],
        }),
      });
    }
    if (pathname === '/api/models') {
      return route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({
          active_llm_provider: 'auto',
          active_llm_model: null,
          model_version: '1.0',
          prompt_version: 'v1',
          embedding_model: 'local',
          embedding_backend: 'tfidf',
          nli_model: 'local',
          nli_backend: 'heuristic',
          ocr_backend: 'none',
          retrieval_config: {},
        }),
      });
    }
    if (pathname === '/api/models/calibration') {
      return route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({
          sample_size: 1,
          brier_score: null,
          expected_calibration_error: null,
          reliability_bins: [],
          confusion_matrix: { tp: 1, fp: 0, fn: 0 },
          note: 'Mocked UI calibration',
        }),
      });
    }
    if (pathname === '/api/models/compare') {
      return route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({
          comparable: false,
          note: 'Mocked UI comparison',
          evaluations: [],
        }),
      });
    }
    if (pathname === '/api/connectors') {
      return route.fulfill({ status: 200, contentType: 'application/json', body: '[]' });
    }
    if (pathname.endsWith('/chat')) {
      return route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({ id: 'CHAT-MOCK-1', scope_type: 'audit', scope_id: 'AUD-MOCK-915', messages: [] }),
      });
    }
    if (pathname.startsWith('/api/settings/provider')) {
      return route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({ configured_provider: 'auto', active_provider: 'auto', configured_providers: [], status: 'ok' }),
      });
    }
    return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({}) });
  });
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
    await page.goto('/launch-readiness', { waitUntil: 'domcontentloaded' });
    await expect(page.getByRole('button', { name: 'Sign In to Workspace' })).toBeVisible();
    await page.goto('/settings', { waitUntil: 'domcontentloaded' });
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
    await page.goto('/', { waitUntil: 'domcontentloaded' });
    await expect(page.getByRole('heading', { name: 'Audit Operations Overview' })).toBeVisible();
    await expect(page.getByRole('button', { name: 'Skip onboarding' })).toBeHidden();

    // 2d. Session persistence & onboarding dismissal across hard page refresh
    await page.reload({ waitUntil: 'domcontentloaded' });
    await expect(page.getByRole('heading', { name: 'Audit Operations Overview' })).toBeVisible();
    await expect(page.getByRole('button', { name: 'Skip onboarding' })).toBeHidden();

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
    await viewerPage.goto('/monitoring', { waitUntil: 'domcontentloaded' });
    await viewerPage.locator('input[type="email"]').fill(viewerEmail);
    await viewerPage.locator('input[type="password"]').fill('ViewerPassword123!');
    await viewerPage.getByRole('button', { name: 'Sign In to Workspace' }).click();
    await expect(
      viewerPage.getByText('System monitoring requires Organization Admin or Super Admin role.')
    ).toBeVisible();
    await dismissOnboardingIfOpen(viewerPage);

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
    await page.goto('/launch-readiness', { waitUntil: 'domcontentloaded' });
    await expect(page.getByRole('button', { name: 'Sign In to Workspace' })).toBeVisible();
  });

  test('3. Fast mocked UI integration: navigation, refresh, missing IDs, onboarding wizard, charts & lazy tabs', async ({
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

    const orgId = 'ORG-MOCK-915';
    const auditId = 'AUD-MOCK-915';
    const investigationId = 'INV-MOCK-915';
    await setupMockedUiRoutes(page, orgId);

    await page.addInitScript(
      ({ oid }) => {
        localStorage.setItem('tc_access_token', 'mock-jwt-915');
        localStorage.setItem('tc_csrf_token', 'mock-csrf-915');
        localStorage.setItem('tc_active_org_id', oid);
      },
      { oid: orgId }
    );

    await page.goto('/', { waitUntil: 'networkidle' });
    await expect(page.getByRole('heading', { name: 'Audit Operations Overview' })).toBeVisible();
    await dismissOnboardingIfOpen(page);

    // Reload preserves onboarding dismissal even without remote DB
    await page.reload({ waitUntil: 'networkidle' });
    await expect(page.getByRole('button', { name: 'Skip onboarding' })).toBeHidden();

    // Dashboard Chart rendering (Recharts)
    await expect(page.locator('.recharts-surface').first()).toBeVisible();
    await saveScreenshot(page, '02_dashboard.png');

    // Onboarding Wizard manual reopen & skip persistence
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

    // Mocked Seeded Investigation route + refresh
    await page.goto(`/investigations/${investigationId}`, { waitUntil: 'networkidle' });
    await expect(page.getByText('Phase 9.15 Browser Investigation')).toBeVisible();
    await page.reload({ waitUntil: 'networkidle' });
    await expect(page.getByText('Phase 9.15 Browser Investigation')).toBeVisible();

    // Missing Investigation ID check (/investigations/INV-TEST) + refresh
    await page.goto('/investigations/INV-TEST', { waitUntil: 'networkidle' });
    await expect(page.getByText('Unable to load investigation')).toBeVisible();
    await saveScreenshot(page, '08_inv_test_state.png');
    await page.reload({ waitUntil: 'networkidle' });
    await expect(page.getByText('Unable to load investigation')).toBeVisible();

    // Mocked Seeded Audit Results Page -> verify PieChart + Lazy-loaded EvidenceGraph & Tabs
    await page.goto(`/audits/${auditId}/results`, { waitUntil: 'networkidle' });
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
    await expect(page.getByText('What are the biggest issues in this report?')).toBeVisible();
    await page.waitForLoadState('networkidle');

    // Hard reload on real AuditResultsPage URL
    await page.reload({ waitUntil: 'networkidle' });
    await expect(page.getByText('phase915_synthetic_report.txt')).toBeVisible();

    writeDiagJson('interaction_diagnostics.json', {
      seeded: { orgId, auditId, investigationId },
      diag,
    });

    // Fail if any asset chunk failed or unexpected >=400 (other than intentional AUD-TEST / INV-TEST 404 checks) occurred
    const unexpectedFailures = diag.failedNetworkRequests.filter(
      (r) =>
        !r.url.includes('/api/audits/AUD-TEST/results') &&
        !r.url.includes('/api/investigations/INV-TEST/results')
    );
    expect(unexpectedFailures).toEqual([]);
    expect(diag.pageErrors).toEqual([]);
  });
});
