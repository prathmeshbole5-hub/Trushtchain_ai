import { expect, test } from '@playwright/test';

const MOCK_USER = {
  id: 'USR-PW-DOM',
  email: 'pw-dom@trustchain.test',
  full_name: 'Domain QA Auditor',
  is_super_admin: false,
  organizations: [
    {
      organization_id: 'ORG-ALPHA',
      name: 'Alpha Procurement Org',
      slug: 'org-alpha',
      role: 'Organization Admin',
      retention_days: 365,
    },
  ],
};

test.describe('Domain Intelligence Workspace End-to-End', () => {
  test('renders Financial findings, Compliance checks (when obligations empty), Research empty state, tab counts, reload persistence, switching, and error handling', async ({
    page,
  }) => {
    let hasRunInv1 = false;
    let shouldFailNextRun = false;

    await page.addInitScript(() => {
      localStorage.setItem('tc_access_token', 'pw-test-token');
      localStorage.setItem('tc_csrf_token', 'pw-csrf-token');
      localStorage.setItem('tc_active_org_id', 'ORG-ALPHA');
    });

    await page.route('**/api/auth/me', async (route) => {
      await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(MOCK_USER) });
    });

    await page.route('**/api/onboarding/status', async (route) => {
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({ should_show: false, onboarding_step: 4 }),
      });
    });

    await page.route('**/api/investigations', async (route) => {
      if (route.request().method() !== 'GET') {
        await route.continue();
        return;
      }
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify([
          {
            id: 'INV-E89A2882',
            name: 'EDMS VENDOR Procurement Review',
            description: 'Procurement review',
            processing_status: 'completed',
            assessment: 'Minor Discrepancy',
            approval_status: 'Pending Review',
            document_count: 3,
            findings_count: 2,
          },
          {
            id: 'INV-EMPTY-2',
            name: 'Unanalyzed Blank Investigation',
            description: 'Empty case',
            processing_status: 'uploaded',
            assessment: 'Pending',
            approval_status: 'Pending Review',
            document_count: 1,
            findings_count: 0,
          },
        ]),
      });
    });

    await page.route('**/api/investigations/*/run-domain-engines', async (route) => {
      const url = route.request().url();
      if (shouldFailNextRun) {
        await route.fulfill({
          status: 500,
          contentType: 'application/json',
          body: JSON.stringify({ detail: 'Simulated domain engine backend failure' }),
        });
        return;
      }
      if (url.includes('INV-E89A2882')) {
        hasRunInv1 = true;
        await route.fulfill({
          status: 200,
          contentType: 'application/json',
          body: JSON.stringify({
            investigation_id: 'INV-E89A2882',
            engines_executed: [
              {
                domain_key: 'financial',
                engine_name: 'FinancialIntelligenceEngine',
                status: 'completed',
                findings_count: 6,
                summary: { items_extracted: 9, warnings: [], precondition_failed: false },
                findings: [],
              },
              {
                domain_key: 'legal_compliance',
                engine_name: 'LegalComplianceEngine',
                status: 'completed',
                findings_count: 10,
                summary: { clauses_count: 10, obligations_count: 0, compliance_checks: [] },
                findings: [],
              },
              {
                domain_key: 'scientific_research',
                engine_name: 'ResearchVerificationEngine',
                status: 'completed',
                findings_count: 0,
                summary: { research_claims_count: 0, citations_checked: 0 },
                findings: [],
              },
            ],
            knowledge_graph: { entities_count: 42, relationships_count: 64 },
          }),
        });
        return;
      }
      await route.fulfill({ status: 403, contentType: 'application/json', body: JSON.stringify({ detail: 'Forbidden' }) });
    });

    await page.route('**/api/investigations/*/financial-analysis', async (route) => {
      const isInv1 = route.request().url().includes('INV-E89A2882');
      if (!isInv1 || !hasRunInv1) {
        await route.fulfill({ status: 200, contentType: 'application/json', body: '[]' });
        return;
      }
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify([
          {
            id: 'fin-1',
            finding_type: 'cross_doc_financial',
            financial_item: 'Cross-Document Professional Fees Variance',
            reported_value: 'INR 2,250,000 (Vendor_Invoice.docx p.1)',
            expected_value: 'INR 2,100,000 (Purchase_Order.docx p.1)',
            difference: 'INR 150,000',
            currency: 'INR',
            calculation_method: '|INR 2,250,000 - INR 2,100,000| = INR 150,000',
            page_number: 1,
            document_filename: 'Purchase_Order.docx vs Vendor_Invoice.docx',
            recommended_review: 'Reconcile scope change or billing variance.',
          },
          {
            id: 'fin-2',
            finding_type: 'cross_doc_capacity',
            financial_item: 'Cross-Document Migration Capacity Variance',
            reported_value: '15,000 active documents (Vendor_Invoice.docx p.1)',
            expected_value: '12,000 active documents (Purchase_Order.docx p.1)',
            difference: '3,000 documents',
            currency: null,
            calculation_method: '|15000 - 12000| = 3000 documents',
            page_number: 1,
            document_filename: 'Purchase_Order.docx vs Vendor_Invoice.docx',
            recommended_review: 'Confirm contractual migration capacity limit.',
          },
        ]),
      });
    });

    await page.route('**/api/investigations/*/contract-analysis', async (route) => {
      const isInv1 = route.request().url().includes('INV-E89A2882');
      if (!isInv1 || !hasRunInv1) {
        await route.fulfill({
          status: 200,
          contentType: 'application/json',
          body: JSON.stringify({
            disclaimer: 'Document analysis only; does not constitute authoritative legal advice.',
            clauses: [],
            obligations: [],
            compliance_checks: [],
            compliance_summary: { total_checks: 0, located_count: 0, not_located_count: 0, needs_review_count: 0 },
          }),
        });
        return;
      }
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({
          disclaimer: 'Document analysis only; does not constitute authoritative legal advice.',
          compliance_summary: { total_checks: 2, located_count: 0, not_located_count: 2, needs_review_count: 0 },
          compliance_checks: [
            {
              document: 'TrustChain_Vendor_Implementation_Proposal _2_.docx',
              rule_id: 'COMP-PRIV-001',
              description: 'Data protection & confidentiality obligations specified',
              severity: 'High',
              jurisdiction_scope: 'General / Cross-Border',
              status: 'Not Located in Document',
            },
            {
              document: 'TrustChain_Purchase_Order_Test _1_.docx',
              rule_id: 'COMP-TERM-002',
              description: 'Termination notice and exit terms documented',
              severity: 'Medium',
              jurisdiction_scope: 'Commercial Contract Standard',
              status: 'Not Located in Document',
            },
          ],
          clauses: [
            {
              id: 'cl-1',
              clause_type: 'Payment & Fees',
              title: 'Payment & Fees Clause (p.1)',
              excerpt: 'Invoices are payable within 15 calendar days of receipt.',
              page_number: 1,
              document_filename: 'TrustChain_Purchase_Order_Test _1_.docx',
            },
          ],
          obligations: [],
        }),
      });
    });

    await page.route('**/api/investigations/*/research-analysis', async (route) => {
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({
          research_claims_count: 0,
          citations_checked: 0,
          note: 'Metadata matching does not prove that a cited source supports the surrounding claim.',
          research_claims: [],
          citations: [],
        }),
      });
    });

    await page.route('**/api/investigations/*/domain-results', async (route) => {
      const isInv1 = route.request().url().includes('INV-E89A2882');
      if (!isInv1 || !hasRunInv1) {
        await route.fulfill({ status: 200, contentType: 'application/json', body: '[]' });
        return;
      }
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify([
          {
            id: 'run-fin',
            engine_name: 'FinancialIntelligenceEngine',
            status: 'completed',
            findings_count: 2,
            summary: {
              items_extracted: 2,
              currencies_detected: ['INR'],
              extracted_items: [
                {
                  label: 'Professional fee ceiling',
                  canonical_key: 'professional_fees',
                  value: 2100000,
                  normalized_value: '2.1E+6',
                  formatted_value: 'INR 2,100,000',
                  currency: 'INR',
                  unit: null,
                  tax_basis: 'exclusive',
                  raw: 'Professional fee ceiling: INR 21,00,000',
                  source_document: 'TrustChain_Purchase_Order_Test _1_.docx',
                  source_page: 1,
                  audit_id: 'AUD-PO',
                  source_excerpt: 'Professional fee ceiling: 21,00,000',
                },
                {
                  label: 'Invoice total including GST',
                  canonical_key: 'grand_total',
                  value: 2655000,
                  normalized_value: '2.655E+6',
                  formatted_value: 'INR 2,655,000',
                  currency: 'INR',
                  unit: null,
                  tax_basis: 'inclusive',
                  raw: 'Invoice total including GST | 26,55,000',
                  source_document: 'TrustChain_Vendor_Invoice_Test.docx',
                  source_page: 1,
                  audit_id: 'AUD-INV',
                  source_excerpt: 'Invoice total including GST | 26,55,000',
                },
              ],
              arithmetic_checks: [
                {
                  check_name: 'Invoice Total Arithmetic Check',
                  status: 'verified',
                  expected_value: 'INR 2,655,000',
                  reported_value: 'INR 2,655,000',
                  difference: '0',
                  currency: 'INR',
                  source_document: 'TrustChain_Vendor_Invoice_Test.docx',
                  source_page: 1,
                },
              ],
              cross_document_comparisons: [
                {
                  category: 'Professional Fees / Contract Ceiling',
                  doc_a: 'Purchase_Order.docx',
                  page_a: 1,
                  label_a: 'Professional fee ceiling',
                  value_a: 'INR 2,100,000',
                  doc_b: 'Vendor_Invoice.docx',
                  page_b: 1,
                  label_b: 'Professional services fee',
                  value_b: 'INR 2,250,000',
                  difference: 'INR 150,000',
                  currency: 'INR',
                  status: 'discrepancy',
                },
              ],
              capacity_items: [],
              warnings: [],
              precondition_failed: false,
            },
          },
          {
            id: 'run-leg',
            engine_name: 'LegalComplianceEngine',
            status: 'completed',
            findings_count: 1,
            summary: { clauses_count: 1, obligations_count: 0, compliance_checks: [] },
          },
          {
            id: 'run-res',
            engine_name: 'ResearchVerificationEngine',
            status: 'completed',
            findings_count: 0,
            summary: { research_claims_count: 0, citations_checked: 0 },
          },
        ]),
      });
    });

    await page.goto('/domain-intelligence', { waitUntil: 'networkidle' });

    // Initial counts before running
    await expect(page.getByRole('button', { name: 'Financial (0)' })).toBeVisible();
    await expect(page.getByRole('button', { name: 'Contract & Compliance (0)' })).toBeVisible();
    await expect(page.getByRole('button', { name: 'Research (0)' })).toBeVisible();

    // Error state & Retry check
    shouldFailNextRun = true;
    await page.getByRole('button', { name: 'Run Selected Engines' }).click();
    await expect(page.getByText('Simulated domain engine backend failure')).toBeVisible();
    await expect(page.getByRole('button', { name: 'Retry' })).toBeVisible();

    // Retry succeeds and immediately updates Financial + Contract + Research tabs without reload
    shouldFailNextRun = false;
    await page.getByRole('button', { name: 'Retry' }).click();

    await expect(page.getByRole('button', { name: 'Financial (2)' })).toBeVisible();
    await expect(page.getByRole('button', { name: 'Contract & Compliance (2)' })).toBeVisible();
    await expect(page.getByRole('button', { name: 'Research (0)' })).toBeVisible();

    await expect(page.getByText('Cross-Document Professional Fees Variance')).toBeVisible();
    await expect(page.getByText('INR 150,000').first()).toBeVisible();
    await expect(page.getByText('3,000 documents').first()).toBeVisible();
    await expect(page.getByText('INR 2,655,000').first()).toBeVisible();

    // Switch to Contract & Compliance tab -> verify checks & clauses even though obligations == []
    await page.getByRole('button', { name: 'Contract & Compliance (2)' }).click();
    await expect(page.getByText('COMP-PRIV-001')).toBeVisible();
    await expect(page.getByText('Data protection & confidentiality obligations specified')).toBeVisible();
    await expect(page.getByText('Document analysis only; does not constitute authoritative legal advice.')).toBeVisible();

    // Switch to Research tab -> verify truthful empty state
    await page.getByRole('button', { name: 'Research (0)' }).click();
    await expect(page.getByText('No Research Claims or Citations Extracted')).toBeVisible();

    // Reload page -> persisted results remain visible
    await page.reload({ waitUntil: 'networkidle' });
    await expect(page.getByRole('button', { name: 'Financial (2)' })).toBeVisible();
    await expect(page.getByRole('button', { name: 'Contract & Compliance (2)' })).toBeVisible();
    await expect(page.getByText('Cross-Document Professional Fees Variance')).toBeVisible();

    // Switch investigation -> stale results clear cleanly
    await page.locator('#target-investigation-select').selectOption('INV-EMPTY-2');
    await expect(page.getByRole('button', { name: 'Financial (0)' })).toBeVisible();
    await expect(page.getByRole('button', { name: 'Contract & Compliance (0)' })).toBeVisible();
  });
});
