import { expect, test } from '@playwright/test';

const ORG_ID = 'ORG-KG-TEST';

async function setupKnowledgeGraphRoutes(page: import('@playwright/test').Page) {
  const mockUser = {
    id: 'USR-KG-1',
    email: 'kg_tester@trustchain.test',
    full_name: 'KG Explorer Tester',
    is_super_admin: false,
    onboarding_completed: true,
    onboarding_skipped: true,
    onboarding_step: 4,
    organizations: [
      {
        organization_id: ORG_ID,
        name: 'TrustChain Verification Org',
        slug: 'trustchain-kg',
        role: 'Organization Admin',
        retention_days: 365,
      },
    ],
  };

  const orgEntities = [
    {
      id: 'ENT-DOC-1',
      investigation_id: 'INV-KG-1',
      entity_type: 'Document',
      name: 'Vendor_Contract_2026.pdf',
      source_documents: ['Vendor_Contract_2026.pdf'],
    },
    {
      id: 'ENT-ORG-1',
      investigation_id: 'INV-KG-1',
      entity_type: 'Vendor',
      name: 'Acme Logistics Pvt Ltd',
      source_documents: ['Vendor_Contract_2026.pdf', 'Q4_Audit_Ledger.xlsx'],
    },
    {
      id: 'ENT-FIN-1',
      investigation_id: 'INV-KG-1',
      entity_type: 'FinancialValue',
      name: 'USD 1,250,000 Annual Cap',
      source_documents: ['Vendor_Contract_2026.pdf'],
    },
    {
      id: 'ENT-CLM-1',
      investigation_id: 'INV-KG-1',
      entity_type: 'Claim',
      name: 'Supplier annual billing must not exceed USD 1,250,000.',
      source_documents: ['Q4_Audit_Ledger.xlsx'],
    },
  ];

  const orgRelationships = [
    {
      id: 'REL-1',
      investigation_id: 'INV-KG-1',
      source_entity_id: 'ENT-ORG-1',
      target_entity_id: 'ENT-DOC-1',
      relationship_type: 'Mentioned in',
      confidence: 0.94,
      is_possible_match: false,
      evidence_reference: 'Vendor_Contract_2026.pdf · Section 2.1 Counterparty Schedule',
    },
    {
      id: 'REL-2',
      investigation_id: 'INV-KG-1',
      source_entity_id: 'ENT-FIN-1',
      target_entity_id: 'ENT-ORG-1',
      relationship_type: 'Obligated to',
      confidence: 0.82,
      is_possible_match: false,
      evidence_reference: 'Vendor_Contract_2026.pdf · Clause 4.2 Fee Cap',
    },
    {
      id: 'REL-3',
      investigation_id: 'INV-KG-1',
      source_entity_id: 'ENT-CLM-1',
      target_entity_id: 'ENT-FIN-1',
      relationship_type: 'Possible match',
      confidence: 0.58,
      is_possible_match: true,
      evidence_reference: 'Q4_Audit_Ledger.xlsx · Page 4 Summary Table',
    },
  ];

  const scopedEntities = orgEntities.slice(0, 3);
  const scopedRelationships = orgRelationships.slice(0, 2);

  await page.route('**/api/**', async (route) => {
    const req = route.request();
    const pathname = new URL(req.url()).pathname;

    if (pathname === '/api/auth/me') {
      return route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify(mockUser),
      });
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
    if (pathname === '/api/audits') {
      return route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify([
          {
            id: 'AUD-KG-1',
            document_filename: 'Vendor_Contract_2026.pdf',
            file_type: 'pdf',
            file_size: 4096,
            page_count: 12,
            upload_timestamp: '2026-12-01T10:00:00Z',
            started_at: '2026-12-01T10:00:01Z',
            completed_at: '2026-12-01T10:00:10Z',
            processing_status: 'completed',
            assessment: 'Review required',
            analysis_mode: 'deterministic',
            error_message: null,
            claims_count: 5,
            evidence_count: 8,
            issues_count: 1,
            missing_count: 0,
            summary_data: {},
          },
          {
            id: 'AUD-KG-2',
            document_filename: 'Q4_Audit_Ledger.xlsx',
            file_type: 'xlsx',
            file_size: 2048,
            page_count: 4,
            upload_timestamp: '2026-12-02T10:00:00Z',
            started_at: '2026-12-02T10:00:01Z',
            completed_at: '2026-12-02T10:00:08Z',
            processing_status: 'processing',
            assessment: null,
            analysis_mode: 'deterministic',
            error_message: null,
            claims_count: 2,
            evidence_count: 3,
            issues_count: 0,
            missing_count: 1,
            summary_data: {},
          },
        ]),
      });
    }
    if (pathname === '/api/investigations') {
      return route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify([
          {
            id: 'INV-KG-1',
            name: 'FY2026 Supplier Billing Audit',
            description: 'Cross-document verification of Acme Logistics billing caps.',
            created_at: '2026-12-01T10:00:00Z',
            started_at: '2026-12-01T10:01:00Z',
            completed_at: '2026-12-01T10:02:00Z',
            processing_status: 'completed',
            assessment: 'Review required',
            approval_status: 'In review',
            summary_data: {},
            recommendations: [],
            error_message: null,
            findings_count: 1,
            documents: [
              {
                id: 'INVDOC-1',
                investigation_id: 'INV-KG-1',
                audit_id: 'AUD-KG-1',
                document_role: 'primary_contract',
                added_at: '2026-12-01T10:00:00Z',
                document_filename: 'Vendor_Contract_2026.pdf',
                file_type: 'pdf',
                page_count: 12,
                processing_status: 'completed',
                assessment: 'Review required',
                claims_count: 5,
              },
              {
                id: 'INVDOC-2',
                investigation_id: 'INV-KG-1',
                audit_id: 'AUD-KG-2',
                document_role: 'supporting_ledger',
                added_at: '2026-12-02T10:00:00Z',
                document_filename: 'Q4_Audit_Ledger.xlsx',
                file_type: 'xlsx',
                page_count: 4,
                processing_status: 'processing',
                assessment: null,
                claims_count: 2,
              },
            ],
          },
        ]),
      });
    }
    if (pathname === '/api/knowledge-graph/entities') {
      return route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify(orgEntities),
      });
    }
    if (pathname === '/api/knowledge-graph/relationships') {
      return route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify(orgRelationships),
      });
    }
    if (pathname === '/api/knowledge-graph/investigations/INV-KG-1') {
      return route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({
          investigation_id: 'INV-KG-1',
          entities: scopedEntities,
          relationships: scopedRelationships,
        }),
      });
    }
    if (pathname === '/api/investigations/INV-KG-1/results') {
      return route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({
          investigation: {
            id: 'INV-KG-1',
            name: 'FY2026 Supplier Billing Audit',
            documents: [
              {
                id: 'INVDOC-1',
                investigation_id: 'INV-KG-1',
                audit_id: 'AUD-KG-1',
                document_role: 'primary_contract',
                added_at: '2026-12-01T10:00:00Z',
                document_filename: 'Vendor_Contract_2026.pdf',
                file_type: 'pdf',
                page_count: 12,
                processing_status: 'completed',
                assessment: 'Review required',
                claims_count: 5,
              },
            ],
          },
          findings: [],
          claims: [
            {
              id: 'CLM-KG-1',
              audit_id: 'AUD-KG-2',
              document_filename: 'Q4_Audit_Ledger.xlsx',
              claim_code: 'CLM-04',
              text: 'Supplier annual billing must not exceed USD 1,250,000.',
              category: 'Financial Cap',
              page_number: 4,
              status: 'Needs review',
            },
          ],
          approvals: [],
        }),
      });
    }
    return route.fulfill({ status: 200, contentType: 'application/json', body: '[]' });
  });
}

test.describe('Knowledge Graph Explorer Redesign', () => {
  test.beforeEach(async ({ page }) => {
    await setupKnowledgeGraphRoutes(page);
    await page.addInitScript((orgId) => {
      localStorage.setItem('tc_active_org_id', orgId);
      localStorage.setItem('tc_access_token', 'mock-kg-token');
    }, ORG_ID);
  });

  test('renders dynamic KPI cards, strict 3-tab separation, search/filters, details panels, and interactive graph', async ({
    page,
  }) => {
    const pageErrors: string[] = [];
    page.on('pageerror', (err) => pageErrors.push(err.message));

    await page.goto('/knowledge-graph', { waitUntil: 'domcontentloaded' });

    // 1. Header & exact subtitle
    await expect(page.getByRole('heading', { name: 'Knowledge Graph Explorer', exact: true })).toBeVisible();
    await expect(
      page.getByText(
        'Explore connected documents, extracted entities, and evidence relationships across your investigations.'
      )
    ).toBeVisible();

    // 2. Top 3 dynamic summary cards
    const summaryCards = page.locator('button:not([role="tab"])').filter({
      hasText: /Source files|Extracted concepts|Cross-entity links/,
    });
    await expect(summaryCards.filter({ hasText: 'Documents' }).getByText('2', { exact: true })).toBeVisible();
    await expect(summaryCards.filter({ hasText: 'Entities' }).getByText('4', { exact: true })).toBeVisible();
    await expect(summaryCards.filter({ hasText: 'Relationships' }).getByText('3', { exact: true })).toBeVisible();

    // 3. Documents tab is active initially & only its tabpanel is rendered
    const docsTab = page.getByRole('tab', { name: /Documents/ });
    const entitiesTab = page.getByRole('tab', { name: /Entities/ });
    const relsTab = page.getByRole('tab', { name: /Relationships/ });

    await expect(docsTab).toHaveAttribute('aria-selected', 'true');
    await expect(page.getByRole('tabpanel')).toContainText('Vendor_Contract_2026.pdf');
    await expect(page.getByRole('tabpanel')).not.toContainText('Interactive Knowledge Graph');

    // Documents search & filters
    await page.getByLabel('Document type').selectOption('xlsx');
    await expect(page.getByRole('tabpanel')).toContainText('Q4_Audit_Ledger.xlsx');
    await expect(page.getByRole('tabpanel')).not.toContainText('Vendor_Contract_2026.pdf');
    await page.getByRole('button', { name: 'Clear filters' }).click();
    await expect(page.getByRole('tabpanel')).toContainText('Vendor_Contract_2026.pdf');

    // Click Document row -> opens Document details panel
    await page.getByRole('button', { name: 'Vendor_Contract_2026.pdf' }).click();
    const inspector = page.getByRole('complementary', { name: 'Details inspector' });
    await expect(inspector).toBeVisible();
    await expect(inspector).toContainText('Document Metadata & Graph Coverage');
    await expect(inspector).toContainText('Acme Logistics Pvt Ltd');
    await expect(inspector.getByRole('link', { name: 'Open Audit Results' })).toHaveAttribute(
      'href',
      '/audits/AUD-KG-1'
    );
    await inspector.getByRole('button', { name: 'Close details panel' }).click();
    await expect(inspector).toBeHidden();

    // 4. Entities tab
    await entitiesTab.click();
    await expect(entitiesTab).toHaveAttribute('aria-selected', 'true');
    await expect(page.getByRole('tabpanel')).toContainText('Acme Logistics Pvt Ltd');
    await expect(page.getByRole('tabpanel')).toContainText('Not scored');

    // Filter Entities by type
    await page.getByLabel('Entity type').selectOption('FinancialValue');
    await expect(page.getByRole('tabpanel')).toContainText('USD 1,250,000 Annual Cap');
    await expect(page.getByRole('tabpanel')).not.toContainText('Acme Logistics Pvt Ltd');
    await page.getByRole('button', { name: 'Clear filters' }).click();

    // Click Entity -> opens Entity details panel with connected entities & provenance
    await page.getByRole('button', { name: 'Acme Logistics Pvt Ltd' }).click();
    await expect(inspector).toContainText('Entity Details · Vendor');
    await expect(inspector).toContainText('Not scored at the entity level by the extractor');
    await expect(inspector).toContainText('Connected Entities');
    await expect(inspector).toContainText('Section 2.1 Counterparty Schedule');

    // Navigate from connected entity directly inside inspector
    await inspector.getByRole('button', { name: /^USD 1,250,000 Annual Cap/ }).click();
    await expect(inspector).toContainText('Entity Details · FinancialValue');

    // 5. Relationships tab + Interactive Visual Knowledge Graph
    await relsTab.click();
    await expect(relsTab).toHaveAttribute('aria-selected', 'true');
    await expect(
      page.getByText('Confidence scores reflect automated extraction strength only', { exact: false })
    ).toBeVisible();
    await expect(page.getByRole('tabpanel')).toContainText('94%');
    await expect(page.getByRole('tabpanel')).toContainText('Possible match');

    // Verify 94% high confidence row is NEVER labeled "Verified"
    const row94 = page.locator('tbody tr', { hasText: '94%' });
    await expect(row94).not.toContainText(/\bVerified\b/);

    // Click Relationship row -> opens Relationship details panel with explicit non-verification notice
    await row94.click();
    await expect(inspector).toContainText('Relationship & Evidence Inspector');
    await expect(inspector).toContainText('does not represent independent verification');
    await expect(inspector).toContainText('Vendor_Contract_2026.pdf · Section 2.1 Counterparty Schedule');

    // Verify interactive @xyflow/react Knowledge Graph canvas renders nodes & supports toggle
    await expect(page.getByRole('heading', { name: 'Interactive Knowledge Graph' })).toBeVisible();
    await expect(page.locator('.react-flow__node')).toHaveCount(4);
    await expect(page.locator('.react-flow__edge')).toHaveCount(3);

    // Click a ReactFlow node -> selects entity details
    await page.locator('.react-flow__node', { hasText: 'Acme Logistics Pvt Ltd' }).click({ force: true });
    await expect(inspector).toContainText('Entity Details · Vendor');

    // Collapse & re-expand visual graph cleanly
    await page.getByRole('button', { name: 'Hide graph view' }).click();
    await expect(page.locator('.react-flow__node')).toHaveCount(0);
    await page.getByRole('button', { name: 'Show graph view' }).click();
    await expect(page.locator('.react-flow__node')).toHaveCount(4);

    // 6. Switch Investigation Scope selector -> reloads scoped endpoints
    await page.getByLabel('Scope').selectOption('INV-KG-1');
    await expect(summaryCards.filter({ hasText: 'Entities' }).getByText('3', { exact: true })).toBeVisible();
    await expect(summaryCards.filter({ hasText: 'Relationships' }).getByText('2', { exact: true })).toBeVisible();

    expect(pageErrors).toEqual([]);
  });

  test('adapts cleanly on mobile viewport without uncaught errors', async ({ page }) => {
    const pageErrors: string[] = [];
    page.on('pageerror', (err) => pageErrors.push(err.message));

    await page.setViewportSize({ width: 390, height: 844 });
    await page.goto('/knowledge-graph', { waitUntil: 'domcontentloaded' });

    await expect(page.getByRole('heading', { name: 'Knowledge Graph Explorer', exact: true })).toBeVisible();
    await page.getByRole('button', { name: 'Vendor_Contract_2026.pdf' }).click();

    const inspector = page.getByRole('complementary', { name: 'Details inspector' });
    await expect(inspector).toBeVisible();
    await page.keyboard.press('Escape');
    await expect(inspector).toBeHidden();

    expect(pageErrors).toEqual([]);
  });
});
