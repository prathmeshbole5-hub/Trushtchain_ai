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

const DOC_3_INVOICE = {
  name: 'e2e_invoice.txt',
  mimeType: 'text/plain',
  buffer: Buffer.from(
    '[Page 1]\nTax Invoice INV-E2E-202\n' +
      'Total project cost is $520,000 for the campus solar deployment.\n' +
      'Subtotal is $400,000, Tax is $40,000, Grand Total is $490,000.\n'
  ),
};

async function registerFreshUser(page: import('@playwright/test').Page) {
  const unique = Math.random().toString(36).slice(2, 8);
  const email = `pw_multimode_${unique}@trustchain.test`;
  const regRes = await page.request.post('http://127.0.0.1:8000/api/auth/register', {
    data: {
      email,
      full_name: 'E2E MultiMode Auditor',
      password: 'StrongPassword123!',
      organization_name: `E2E MultiMode Org ${unique}`,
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
  await expect(page.getByRole('heading', { name: /Start a New Audit or Multi-Document Investigation/i })).toBeVisible();
}

test.describe('Real Backend End-to-End Multi-Doc, Multi-Agent & Single Audit Flows', () => {
  test.setTimeout(90_000);

  test('Scenario A, B & C: Assisted Multi-Doc, Multi-Agent Orchestrated, and Standard Live Audit end-to-end', async ({
    page,
  }) => {
    const consoleErrors: string[] = [];
    const pageErrors: string[] = [];
    page.on('console', (msg) => {
      if (msg.type() === 'error') consoleErrors.push(msg.text());
    });
    page.on('pageerror', (err) => pageErrors.push(err.message));

    await registerFreshUser(page);

    // --- SCENARIO A: MULTI-DOC INVESTIGATION (ASSISTED) ---
    const fileInputA = page.locator('input[type="file"]');
    await fileInputA.setInputFiles([DOC_1_PROPOSAL, DOC_2_PO, DOC_3_INVOICE]);
    await expect(page.getByText('Documents Queued (3)')).toBeVisible();

    await page.getByRole('button', { name: /Multi-Doc Investigation \(Assisted\)/i }).click();
    await page.getByPlaceholder('Optional investigation name...').fill('E2E Assisted 3-Doc Financial');
    await page.getByRole('button', { name: /Start Live Investigation/i }).click();

    await expect(page).toHaveURL(/\/investigations\/INV-/);
    await expect(page.getByRole('heading', { name: 'E2E Assisted 3-Doc Financial' })).toBeVisible();
    await expect(page.getByText('Consolidated Investigation Summary')).toBeVisible({ timeout: 45_000 });
    await expect(page.getByText(/Contradictions \(/)).toBeVisible();

    // Open Agents & Plan tab -> verify Assisted Draft Plan is waiting for approval -> Approve & Start Plan
    await page.getByRole('button', { name: /Agents & Plan/i }).click();
    await expect(page.getByRole('button', { name: /Approve & Start Plan/i })).toBeVisible();
    await page.getByRole('button', { name: /Approve & Start Plan/i }).click();
    await expect(page.getByText('Consolidated Agent Consensus')).toBeVisible({ timeout: 45_000 });

    // Page reload persistence check
    await page.reload({ waitUntil: 'networkidle' });
    await expect(page.getByRole('heading', { name: 'E2E Assisted 3-Doc Financial' })).toBeVisible();
    await page.getByRole('button', { name: /Agents & Plan/i }).click();
    await expect(page.getByText('Consolidated Agent Consensus')).toBeVisible();

    // --- SCENARIO B: MULTI-AGENT ORCHESTRATED ---
    await page.goto('/new-audit', { waitUntil: 'networkidle' });
    await page.locator('input[type="file"]').setInputFiles([DOC_1_PROPOSAL, DOC_2_PO, DOC_3_INVOICE]);
    await page.getByRole('button', { name: /Multi-Agent Orchestrated/i }).click();
    await page.getByPlaceholder('Optional investigation name...').fill('E2E Autonomous Orchestrated 3-Doc');
    await page.getByRole('button', { name: /Start Live Investigation/i }).click();

    await expect(page).toHaveURL(/\/investigations\/INV-.*\?tab=orchestrator/);
    await expect(page.getByRole('heading', { name: 'E2E Autonomous Orchestrated 3-Doc' })).toBeVisible();
    await expect(page.getByText('Consolidated Agent Consensus')).toBeVisible({ timeout: 60_000 });
    await expect(page.getByText('Run Financial Intelligence Agent')).toBeVisible();
    await expect(page.getByText('Run Contradiction Detection Agent')).toBeVisible();
    await expect(page.getByText(/Specialist Agent Findings & Adversarial Verification/)).toBeVisible();

    // Reload persistence check for Autonomous Orchestration
    await page.reload({ waitUntil: 'networkidle' });
    await expect(page.getByText('Consolidated Agent Consensus')).toBeVisible();

    // --- SCENARIO C: STANDARD LIVE AUDIT (NO REGRESSION) ---
    await page.goto('/new-audit', { waitUntil: 'networkidle' });
    await page.locator('input[type="file"]').setInputFiles([DOC_1_PROPOSAL]);
    await page.getByRole('button', { name: /Standard Live Audit/i }).click();
    await page.getByRole('button', { name: /Start Live Investigation/i }).click();

    await expect(page).toHaveURL(/\/audits\/AUD-\w+\/investigate/);
    await expect(page.getByRole('button', { name: /View Audit Results/i })).toBeVisible({
      timeout: 45_000,
    });
    await expect(page.getByText('Investigation Complete')).toBeVisible();

    expect(pageErrors).toEqual([]);
    expect(consoleErrors.filter((c) => !c.includes('favicon'))).toEqual([]);
  });
});
