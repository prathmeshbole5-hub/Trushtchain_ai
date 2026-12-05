import { expect, test } from '@playwright/test';

test.describe('TrustChain AI Live Remote Audit E2E', () => {
  test('live remote audit upload, SSE progress tracking, persisted DB completion, results & error handling', async ({
    page,
  }) => {
    // Explicit timeout scoped ONLY to this live remote Supabase + LLM + S3 end-to-end test
    test.setTimeout(120_000);

    const pageErrors: string[] = [];
    const sseRequests: string[] = [];
    page.on('pageerror', (err) => pageErrors.push(`${err.name}: ${err.message}`));
    page.on('request', (req) => {
      if (req.url().includes('/stream')) {
        sseRequests.push(req.url());
      }
    });

    const unique = `${Date.now()}_${Math.floor(Math.random() * 1000)}`;
    const email = `live_audit_e2e_${unique}@trustchain.test`;

    // 1. Register isolated ephemeral organization so production demo org/records remain untouched
    await page.goto('/', { waitUntil: 'networkidle' });
    await page.getByRole('button', { name: 'Create Account' }).click();
    await page.getByPlaceholder('Alex Rivera').fill('Live E2E Auditor');
    await page
      .getByPlaceholder('Leave blank to join Default Organization')
      .fill(`Isolated E2E Org ${unique}`);
    await page.locator('input[type="email"]').fill(email);
    await page.locator('input[type="password"]').fill('LiveE2EPassword123!');
    await page.getByRole('button', { name: 'Create Account & Workspace' }).click();

    await expect(page.getByRole('heading', { name: 'Audit Operations Overview' })).toBeVisible({
      timeout: 25_000,
    });

    // 2. Onboarding persistence across reload in live DB session
    const skipBtn = page.getByRole('button', { name: 'Skip onboarding' });
    if (await skipBtn.isVisible({ timeout: 2500 }).catch(() => false)) {
      await skipBtn.click();
      await expect(skipBtn).toBeHidden();
    }
    await page.reload({ waitUntil: 'networkidle' });
    await expect(page.getByRole('button', { name: 'Skip onboarding' })).toBeHidden();

    // 3. Upload synthetic financial report in New Audit UI and trigger live 8-stage pipeline
    await page.getByRole('navigation').getByRole('link', { name: 'New Audit' }).click();
    await expect(page.getByRole('button', { name: 'Start Live Investigation' })).toBeVisible();

    const sampleReport = [
      'ACME Live E2E Synthetic Verification Document',
      'Section 1: Total Revenue for FY2026 reported at USD 42,500,000.',
      'Section 2: Trial balance states Net Revenue for FY2026 equals USD 40,000,000.',
      'Section 3: SOC 2 Type II certification covers core platform controls.',
      'Section 4: Vendor disaster recovery RTO target is 30 minutes.',
    ].join('\n');

    await page.locator('input[type="file"]').setInputFiles({
      name: `live_e2e_report_${unique}.txt`,
      mimeType: 'text/plain',
      buffer: Buffer.from(sampleReport, 'utf-8'),
    });

    await page.getByRole('button', { name: 'Start Live Investigation' }).click();
    await page.waitForURL(/\/audits\/AUD-[A-Z0-9]+\/investigate/, { timeout: 25_000 });

    const match = page.url().match(/\/audits\/(AUD-[A-Z0-9]+)\/investigate/);
    expect(match).toBeTruthy();
    const auditId = match![1];

    // 4. Verify live SSE stream initiated & wait for SSE-driven completion ('View Audit Results')
    await expect
      .poll(() => sseRequests.some((u) => u.includes(`/api/audits/${auditId}/stream`)), {
        timeout: 15_000,
      })
      .toBeTruthy();

    await expect(page.getByRole('button', { name: 'View Audit Results' })).toBeVisible({
      timeout: 90_000,
    });
    await expect(page.getByText('All 8 investigation stages completed and persisted.')).toBeVisible();

    // 5. Verify actual persisted DB state & results via authenticated API
    const token = await page.evaluate(() => localStorage.getItem('tc_access_token') || '');
    const orgId = await page.evaluate(() => localStorage.getItem('tc_active_org_id') || '');
    const auditRes = await page.request.get(`/api/audits/${auditId}/results`, {
      headers: {
        Authorization: `Bearer ${token}`,
        'X-Organization-Id': orgId,
      },
    });
    expect(auditRes.ok(), await auditRes.text()).toBeTruthy();
    const persisted = await auditRes.json();
    expect(persisted.audit.processing_status).toBe('completed');
    expect(persisted.claims.length).toBeGreaterThanOrEqual(2);

    // 6. Navigate to Audit Results UI and verify persisted UI + Evidence Graph + reload
    await page.getByRole('button', { name: 'View Audit Results' }).click();
    await page.waitForURL(new RegExp(`/audits/${auditId}/results`));
    await expect(page.getByText(`live_e2e_report_${unique}.txt`)).toBeVisible({ timeout: 20_000 });
    await page.getByRole('button', { name: 'Evidence Graph' }).click();
    await expect(page.locator('.react-flow')).toBeVisible({ timeout: 20_000 });
    await page.reload({ waitUntil: 'networkidle' });
    await expect(page.getByText(`live_e2e_report_${unique}.txt`)).toBeVisible({ timeout: 20_000 });

    // 7. Verify SSE / invalid audit stream error handling gracefully without crash
    await page.goto('/audits/AUD-DOES-NOT-EXIST/investigate', { waitUntil: 'networkidle' });
    await expect(page.getByText('Audit Pipeline Error')).toBeVisible({ timeout: 15_000 });

    expect(pageErrors).toEqual([]);
  });
});
