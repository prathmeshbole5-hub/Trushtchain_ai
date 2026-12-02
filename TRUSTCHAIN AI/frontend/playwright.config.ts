import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { defineConfig, devices } from '@playwright/test';

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);
const repoRoot = path.resolve(__dirname, '..');
const backendDir = path.resolve(repoRoot, 'backend');
const venvSitePackages = path.resolve(backendDir, '.venv', 'Lib', 'site-packages');
const pythonExe =
  process.env.TRUSTCHAIN_PYTHON ||
  (fs.existsSync('D:\\python.exe') ? 'D:\\python.exe' : 'python');

const existingPythonPath = process.env.PYTHONPATH ? `${path.delimiter}${process.env.PYTHONPATH}` : '';
const backendPythonPath = `${backendDir}${path.delimiter}${venvSitePackages}${existingPythonPath}`;

export default defineConfig({
  testDir: './tests/e2e',
  fullyParallel: false,
  workers: 1,
  retries: process.env.CI ? 1 : 0,
  timeout: 45_000,
  expect: {
    timeout: 10_000,
  },
  reporter: [['list'], ['html', { open: 'never', outputFolder: 'playwright-report' }]],
  use: {
    baseURL: 'http://127.0.0.1:4173',
    trace: 'retain-on-failure',
    screenshot: 'only-on-failure',
    viewport: { width: 1440, height: 900 },
  },
  projects: [
    {
      name: 'chromium',
      use: { ...devices['Desktop Chrome'] },
    },
  ],
  webServer: [
    {
      command: `"${pythonExe}" -m uvicorn app.main:app --host 127.0.0.1 --port 8000`,
      cwd: backendDir,
      env: {
        ...process.env,
        PYTHONPATH: backendPythonPath,
      },
      url: 'http://127.0.0.1:8000/health',
      reuseExistingServer: !process.env.CI,
      timeout: 30_000,
    },
    {
      command: 'npx vite preview --host 127.0.0.1 --port 4173',
      cwd: __dirname,
      url: 'http://127.0.0.1:4173/',
      reuseExistingServer: !process.env.CI,
      timeout: 30_000,
    },
  ],
});
