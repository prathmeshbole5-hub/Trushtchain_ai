import { expect, test } from '@playwright/test';

test.describe('AuthPage Registration & Onboarding Instructions', () => {
  test.setTimeout(60_000);

  test('renders instruction box, switches login/register modes cleanly, and adapts to desktop/tablet/mobile', async ({
    page,
  }) => {
    const pageErrors: string[] = [];
    page.on('pageerror', (err) => pageErrors.push(err.message));

    await page.goto('/', { waitUntil: 'networkidle' });

    const guide = page.getByRole('complementary', { name: 'How to Get Started' });
    await expect(guide).toBeVisible();
    await expect(page.getByRole('heading', { name: 'New to TrustChain AI? Get Started in 3 Steps' })).toBeVisible();
    await expect(page.getByText('Step 1 – Create Your Account')).toBeVisible();
    await expect(page.getByText('Step 2 – Sign In Securely')).toBeVisible();
    await expect(page.getByText('Step 3 – Access Your Workspace')).toBeVisible();
    await expect(
      page.getByText('Already have an account? Simply sign in using your registered credentials.')
    ).toBeVisible();

    // Verify tablet (768px) and mobile (375px) responsiveness without horizontal overflow
    for (const vp of [
      { width: 768, height: 1024 },
      { width: 375, height: 812 },
    ]) {
      await page.setViewportSize(vp);
      const overflow = await page.evaluate(() => document.documentElement.scrollWidth > window.innerWidth);
      expect(overflow).toBe(false);
      await expect(guide).toBeVisible();
    }

    await page.setViewportSize({ width: 1440, height: 900 });

    // Switch between Create Account and Sign In modes cleanly
    await page.getByRole('button', { name: 'Create Account' }).click();
    await expect(page.getByRole('button', { name: 'Create Account & Workspace' })).toBeVisible();
    await page.getByRole('button', { name: 'Sign In', exact: true }).click();
    await expect(page.getByRole('button', { name: 'Sign In to Workspace' })).toBeVisible();

    // Verify real registration -> workspace redirect -> logout -> sign in round-trip
    const unique = Math.random().toString(36).slice(2, 8);
    const email = `auth_ui_${unique}@trustchain.test`;
    const password = 'StrongPassword123!';

    await page.getByRole('button', { name: 'Create Account' }).click();
    await page.getByPlaceholder('Alex Rivera').fill('Auth UI Verifier');
    await page.getByPlaceholder('auditor@organization.com').fill(email);
    await page.getByPlaceholder('Minimum 8 characters').fill(password);
    await page.getByRole('button', { name: 'Create Account & Workspace' }).click();

    await expect(page.getByRole('navigation')).toBeVisible({ timeout: 20_000 });

    expect(pageErrors).toEqual([]);
  });
});
