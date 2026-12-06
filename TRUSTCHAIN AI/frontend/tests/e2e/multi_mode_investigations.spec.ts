import { expect, test } from '@playwright/test';

const DOC_1_PROPOSAL = {
  name: 'e2e_proposal.txt',
  mimeType: 'text/plain',
  buffer: Buffer.from(
    '[Page 1]\nSolar Enterprise Proposal\n' +
      'Subtotal is $400,000, Tax is $40,000, Grand Total is $440,000.\n' +
      'Budget is $440,000, Actual is $440,000.\n' +
      'Total project cost is $440,000 for the campus solar deployment.\n'
  ),
};

const DOC_2_PO = {
  name: 'e2e_purchase_order.txt',
  mimeType: 'text/plain',
  buffer: Buffer.from(
    '[Page 1]\nPurchase Order PO-E2E-101\n' +
      'Total project cost is $490,000 for the campus solar deployment.\n' +
      'The Vendor shall deliver monthly SLA reports within 5 business days.\n'
  ),
};

async function registerFreshUser(page: import('@playwright/test').Page) {
  const unique = Math.random().toString(36).slice(2, 8);
  const email = `pw_newaudit_${unique}@trustchain.test`;
  const regRes = await page.request.post('http://127.0.0.1:8000/api/auth/register', {
    data: {
      email,
      full_name: 'E2E Audit Reviewer',
      password: 'StrongPassword123!',
      organization_name: `E2E Audit Org ${unique}`,
    },
  });
  expect(regRes.ok()).toBeTruthy();
  const authData = await regRes.json();
  const orgId = authData.user.organizations[0].organization_id;

  await page.goto('/');
  await page.evaluate(
    ({ token, org, csrf, userId }) => {
      window.localStorage.setItem('tc_access_token', token);
      window.localStorage.setItem('tc_active_org_id', org);
      if (csrf) window.localStorage.setItem('tc_csrf_token', csrf);
      window.localStorage.setItem(`tc_onboarding_done:${userId}`, '1');
    },
    {
      token: authData.access_token,
      org: orgId,
      csrf: authData.csrf_token || '',
      userId: authData.user.id,
    }
  );
  await page.goto('/new-audit', { waitUntil: 'networkidle' });
  const skipBtn = page.getByRole('button', { name: /Skip onboarding/i });
  if (await skipBtn.isVisible({ timeout: 2500 }).catch(() => false)) {
    await skipBtn.click();
    await expect(skipBtn).toBeHidden();
  }
  await expect(page.getByRole('heading', { name: /Start a New Live Audit/i })).toBeVisible();
  return { token: authData.access_token as string, orgId: orgId as string };
}

test.describe('New Audit Simplified Mode & Preserved Investigations E2E', () => {
  test.setTimeout(90_000);

  test('New Audit displays only Standard Live Audit, completes single-doc audit, and preserves investigation routes', async ({
    page,
  }) => {
    const consoleErrors: string[] = [];
    const pageErrors: string[] = [];
    page.on('console', (msg) => {
      if (msg.type() === 'error') consoleErrors.push(msg.text());
    });
    page.on('pageerror', (err) => pageErrors.push(err.message));

    const { token, orgId } = await registerFreshUser(page);

    // 1. Verify only Standard Live Audit mode is shown on New Audit page
    await expect(page.getByText('Standard Live Audit')).toBeVisible();
    await expect(
      page.getByText('8-stage real-time SSE audit pipeline for single-document verification.')
    ).toBeVisible();
    await expect(page.getByText('Multi-Doc Investigation (Assisted)')).toHaveCount(0);
    await expect(page.getByText('Multi-Agent Orchestrated')).toHaveCount(0);
    await expect(page.getByText(/Workspace Title/i)).toHaveCount(0);

    // 2. Upload single document & execute Standard Live Audit
    await page.locator('input[type="file"]').setInputFiles([DOC_1_PROPOSAL]);
    await expect(page.getByText('Document Queued')).toBeVisible();
    await expect(page.getByText('e2e_proposal.txt')).toBeVisible();

    await page.getByRole('button', { name: /Start Live Investigation/i }).click();
    await expect(page).toHaveURL(/\/audits\/AUD-\w+\/investigate/);
    await expect(page.getByRole('button', { name: /View Audit Results/i })).toBeVisible({
      timeout: 45_000,
    });
    await expect(page.getByText('Investigation Complete')).toBeVisible();

    // 3. Create a preserved historical multi-doc investigation via backend API & verify workspace & Investigations list stay accessible
    const invRes = await page.request.post('http://127.0.0.1:8000/api/investigations', {
      headers: {
        Authorization: `Bearer ${token}`,
        'X-Organization-Id': orgId,
      },
      data: {
        name: 'Preserved Historical Investigation',
        description: 'Domain: financial | Mode: assisted',
      },
    });
    expect(invRes.ok()).toBeTruthy();
    const inv = await invRes.json();

    const upDoc = await page.request.post(`http://127.0.0.1:8000/api/investigations/${inv.id}/documents`, {
      headers: {
        Authorization: `Bearer ${token}`,
        'X-Organization-Id': orgId,
      },
      multipart: {
        file: {
          name: DOC_2_PO.name,
          mimeType: DOC_2_PO.mimeType,
          buffer: DOC_2_PO.buffer,
        },
        document_role: 'Primary Report',
      },
    });
    expect(upDoc.ok()).toBeTruthy();

    await page.goto('/investigations', { waitUntil: 'networkidle' });
    await expect(page.getByText('Preserved Historical Investigation')).toBeVisible();

    await page.goto(`/investigations/${inv.id}`, { waitUntil: 'networkidle' });
    await expect(page.getByRole('heading', { name: 'Preserved Historical Investigation' })).toBeVisible();

    await page.goto(`/investigation-orchestrator?investigationId=${inv.id}`, { waitUntil: 'networkidle' });
    await expect(page.getByRole('heading', { name: 'Investigation Control Center' })).toBeVisible();

    expect(pageErrors).toEqual([]);
    expect(consoleErrors.filter((c) => !c.includes('favicon'))).toEqual([]);
  });
});
