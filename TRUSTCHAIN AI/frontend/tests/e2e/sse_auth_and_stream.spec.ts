import { expect, test } from '@playwright/test';

test.describe('Authenticated ReadableStream SSE, Org Context, Replay & Fallback', () => {
  test('sends Bearer + X-Organization-Id + Last-Event-ID across SSE keep-alives and reconnects via Vite proxy', async ({
    page,
  }) => {
    const pageErrors: string[] = [];
    page.on('pageerror', (err) => pageErrors.push(`${err.name}: ${err.message}`));

    await page.addInitScript(() => {
      localStorage.setItem('tc_access_token', 'sse-jwt-token');
      localStorage.setItem('tc_csrf_token', 'sse-csrf-token');
      localStorage.setItem('tc_active_org_id', 'ORG-SECOND');
    });

    await page.route('**/api/auth/me', async (route) => {
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({
          id: 'USR-SSE',
          email: 'sse@trustchain.test',
          full_name: 'SSE Tester',
          is_super_admin: false,
          onboarding_completed: true,
          onboarding_skipped: true,
          onboarding_step: 6,
          organizations: [
            { organization_id: 'ORG-FIRST', name: 'First Org', slug: 'org-1', role: 'Auditor', retention_days: 365 },
            { organization_id: 'ORG-SECOND', name: 'Second Org', slug: 'org-2', role: 'Organization Admin', retention_days: 365 },
          ],
        }),
      });
    });

    await page.route('**/api/onboarding/status', async (route) => {
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({ should_show: false, onboarding_step: 6 }),
      });
    });

    const capturedStreamHeaders: Array<Record<string, string>> = [];
    let streamAttempt = 0;

    await page.route('**/api/audits/AUD-SSE-1', async (route) => {
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({
          id: 'AUD-SSE-1',
          document_filename: 'sse_proxy_test.pdf',
          file_type: 'pdf',
          file_size: 1024,
          page_count: 1,
          upload_timestamp: '2026-12-05T12:00:00Z',
          started_at: '2026-12-05T12:00:01Z',
          completed_at: streamAttempt >= 2 ? '2026-12-05T12:00:03Z' : null,
          processing_status: streamAttempt >= 2 ? 'completed' : 'processing',
          assessment: streamAttempt >= 2 ? 'Evidence-supported' : null,
          analysis_mode: 'deterministic',
          error_message: null,
          claims_count: 2,
          evidence_count: 2,
          issues_count: 0,
          missing_count: 0,
          summary_data: {},
          document_metadata: {},
          recommendations: [],
          stages: [
            {
              id: 'STG-1',
              stage_order: 1,
              stage_key: 'document_received',
              stage_name: 'Document Received',
              status: 'completed',
              started_at: '2026-12-05T12:00:01Z',
              completed_at: '2026-12-05T12:00:01Z',
              message: 'Ingested',
              metrics: {},
            },
            {
              id: 'STG-2',
              stage_order: 2,
              stage_key: 'extracting_content',
              stage_name: 'Extracting Content',
              status: 'pending',
              started_at: null,
              completed_at: null,
              message: null,
              metrics: {},
            },
          ],
        }),
      });
    });

    await page.route('**/api/audits/AUD-SSE-1/stream', async (route) => {
      streamAttempt += 1;
      capturedStreamHeaders.push(route.request().headers());

      if (streamAttempt === 1) {
        // First connection sends keep-alive + event id 1, then closes before terminal event
        const body1 = [
          ': keep-alive\n\n',
          'id: 1\n',
          'event: stage_started\n',
          `data: ${JSON.stringify({ data: { stage_key: 'extracting_content', message: 'Extracting text chunks' } })}\n\n`,
        ].join('');
        await route.fulfill({
          status: 200,
          contentType: 'text/event-stream',
          body: body1,
        });
        return;
      }

      // Second connection expects Last-Event-ID: 1 and completes stream cleanly
      const body2 = [
        'id: 2\n',
        'event: audit_completed\n',
        `data: ${JSON.stringify({ data: { assessment: 'Evidence-supported' } })}\n\n`,
      ].join('');
      await route.fulfill({
        status: 200,
        contentType: 'text/event-stream',
        body: body2,
      });
    });

    await page.goto('/audits/AUD-SSE-1/investigate', { waitUntil: 'domcontentloaded' });
    await expect(page.getByText('sse_proxy_test.pdf')).toBeVisible();
    await expect(page.getByRole('button', { name: 'View Audit Results' })).toBeVisible({ timeout: 15_000 });

    expect(capturedStreamHeaders.length).toBeGreaterThanOrEqual(2);
    expect(capturedStreamHeaders[0]['authorization']).toBe('Bearer sse-jwt-token');
    expect(capturedStreamHeaders[0]['x-organization-id']).toBe('ORG-SECOND');
    expect(capturedStreamHeaders[0]['x-csrf-token']).toBe('sse-csrf-token');
    expect(capturedStreamHeaders[1]['last-event-id']).toBe('1');
    expect(pageErrors).toEqual([]);
  });

  test('falls back safely to status polling when SSE proxy stream drops with 502', async ({ page }) => {
    const pageErrors: string[] = [];
    page.on('pageerror', (err) => pageErrors.push(`${err.name}: ${err.message}`));

    await page.addInitScript(() => {
      localStorage.setItem('tc_access_token', 'sse-poll-jwt');
      localStorage.setItem('tc_csrf_token', 'sse-poll-csrf');
      localStorage.setItem('tc_active_org_id', 'ORG-FIRST');
    });

    await page.route('**/api/auth/me', async (route) => {
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({
          id: 'USR-SSE-2',
          email: 'sse2@trustchain.test',
          full_name: 'SSE Poll User',
          is_super_admin: false,
          onboarding_completed: true,
          onboarding_skipped: true,
          onboarding_step: 6,
          organizations: [
            { organization_id: 'ORG-FIRST', name: 'First Org', slug: 'org-1', role: 'Organization Admin', retention_days: 365 },
          ],
        }),
      });
    });

    await page.route('**/api/onboarding/status', async (route) => {
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({ should_show: false, onboarding_step: 6 }),
      });
    });

    let pollCount = 0;
    await page.route('**/api/audits/AUD-SSE-FALLBACK', async (route) => {
      pollCount += 1;
      const done = pollCount >= 2;
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({
          id: 'AUD-SSE-FALLBACK',
          document_filename: 'poll_fallback_report.pdf',
          file_type: 'pdf',
          file_size: 2048,
          page_count: 1,
          upload_timestamp: '2026-12-05T12:00:00Z',
          started_at: '2026-12-05T12:00:01Z',
          completed_at: done ? '2026-12-05T12:00:04Z' : null,
          processing_status: done ? 'completed' : 'processing',
          assessment: done ? 'Review required' : null,
          analysis_mode: 'deterministic',
          error_message: null,
          claims_count: done ? 3 : 0,
          evidence_count: 0,
          issues_count: 0,
          missing_count: 0,
          summary_data: {},
          document_metadata: {},
          recommendations: [],
          stages: [],
        }),
      });
    });

    await page.route('**/api/audits/AUD-SSE-FALLBACK/stream', async (route) => {
      await route.fulfill({
        status: 502,
        contentType: 'application/json',
        body: JSON.stringify({ detail: 'Simulated intermediate proxy SSE disconnect' }),
      });
    });

    await page.goto('/audits/AUD-SSE-FALLBACK/investigate', { waitUntil: 'domcontentloaded' });
    await expect(page.getByText('poll_fallback_report.pdf')).toBeVisible();
    await expect(page.getByRole('button', { name: 'View Audit Results' })).toBeVisible({ timeout: 15_000 });
    expect(pollCount).toBeGreaterThanOrEqual(2);
    expect(pageErrors).toEqual([]);
  });
});
