import { expect, test } from '@playwright/test';

const ORG_ID = 'ORG-CLEAN-TEST';

test.describe('Removed Features & Remaining Navigation Verification', () => {
  test.beforeEach(async ({ page }) => {
    const mockUser = {
      id: 'USR-CLEAN-1',
      email: 'clean_tester@trustchain.test',
      full_name: 'Cleanup Verifier',
      is_super_admin: false,
      onboarding_completed: true,
      onboarding_skipped: true,
      onboarding_step: 4,
      organizations: [
        {
          organization_id: ORG_ID,
          name: 'TrustChain Cleanup Org',
          slug: 'trustchain-clean',
          role: 'Organization Admin',
          retention_days: 365,
        },
      ],
    };

    await page.route('**/api/**', async (route) => {
      const pathname = new URL(route.request().url()).pathname;
      if (pathname === '/api/auth/me') {
        return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(mockUser) });
      }
      if (pathname === '/api/onboarding/status') {
        return route.fulfill({
          status: 200,
          contentType: 'application/json',
          body: JSON.stringify({
            user_id: mockUser.id,
            onboarding_completed: true,
            onboarding_skipped: true,
            onboarding_step: 4,
            should_show: false,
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
            reports_requiring_review: 0,
            contradictions_detected: 0,
            total_findings_reviewed: 0,
            confirmed_findings: 0,
            false_positives: 0,
            audits_with_feedback: 0,
            status_breakdown: [{ name: 'Evidence-supported', value: 1 }],
            recent_activity: [],
            recent_reports: [],
          }),
        });
      }
      return route.fulfill({ status: 200, contentType: 'application/json', body: '[]' });
    });

    await page.addInitScript((orgId) => {
      localStorage.setItem('tc_active_org_id', orgId);
      localStorage.setItem('tc_access_token', 'mock-clean-token');
    }, ORG_ID);
  });

  test('hides removed modules from nav, blocks old routes, and keeps Self-Audit & core nav intact', async ({
    page,
  }) => {
    const pageErrors: string[] = [];
    page.on('pageerror', (err) => pageErrors.push(err.message));

    await page.goto('/', { waitUntil: 'domcontentloaded' });
    await expect(page.getByRole('heading', { name: 'Audit Operations Overview' })).toBeVisible();

    const nav = page.locator('aside nav');
    await expect(nav).not.toContainText('AI Cost & Perf');
    await expect(nav).not.toContainText('Executive');
    await expect(nav).not.toContainText('Audit Integrity');
    await expect(nav).not.toContainText('Evaluation Lab');
    await expect(nav).not.toContainText('Benchmark Lab');

    // Old routes fallback safely to Dashboard without rendering removed modules
    for (const removedRoute of [
      '/cost-performance',
      '/executive',
      '/integrity',
      '/evaluation-lab',
      '/benchmarks',
    ]) {
      await page.goto(removedRoute, { waitUntil: 'domcontentloaded' });
      await expect(page).toHaveURL(/\/$/);
      await expect(page.getByRole('heading', { name: 'Audit Operations Overview' })).toBeVisible();
    }

    // Key remaining navigation links stay intact (including Self-Audit)
    for (const label of [
      'Dashboard',
      'New Audit',
      'Investigations',
      'Knowledge Graph',
      'Version Compare',
      'Audit History',
      'Self-Audit',
    ]) {
      await expect(nav.getByRole('link', { name: label, exact: true })).toBeVisible();
    }

    expect(pageErrors).toEqual([]);
  });
});
