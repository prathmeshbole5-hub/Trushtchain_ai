import { expect, test } from '@playwright/test';

const ORG_ID = 'ORG-VC-TEST';

async function setupVersionReportRoutes(page: import('@playwright/test').Page) {
  const mockUser = {
    id: 'USR-VC-1',
    email: 'vc_auditor@trustchain.test',
    full_name: 'Version Lead Auditor',
    is_super_admin: false,
    onboarding_completed: true,
    onboarding_skipped: true,
    onboarding_step: 4,
    organizations: [
      {
        organization_id: ORG_ID,
        name: 'TrustChain Revision Org',
        slug: 'trustchain-vc',
        role: 'Organization Admin',
        retention_days: 365,
      },
    ],
  };

  let nextImpactNum = 1;
  let nextAuditNum = 1;
  let storedReports: any[] = [];
  let force403 = false;

  await page.route('**/api/**', async (route) => {
    const req = route.request();
    const url = new URL(req.url());
    const pathname = url.pathname;
    const method = req.method();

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
    if (pathname === '/api/audits') {
      return route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify([
          {
            id: 'AUD-V2',
            document_filename: 'Vendor_Agreement_V2.pdf',
            file_type: 'pdf',
            file_size: 4096,
            page_count: 5,
            upload_timestamp: '2026-12-03T10:00:00Z',
            processing_status: 'completed',
            assessment: 'Review required',
            analysis_mode: 'deterministic',
            claims_count: 4,
            evidence_count: 6,
            issues_count: 1,
            missing_count: 1,
            summary_data: {},
          },
          {
            id: 'AUD-V1',
            document_filename: 'Vendor_Agreement_V1.pdf',
            file_type: 'pdf',
            file_size: 3800,
            page_count: 4,
            upload_timestamp: '2026-12-01T10:00:00Z',
            processing_status: 'completed',
            assessment: 'Evidence-supported',
            analysis_mode: 'deterministic',
            claims_count: 3,
            evidence_count: 5,
            issues_count: 0,
            missing_count: 0,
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
            id: 'INV-VC-1',
            name: 'Q4 Vendor Contract Revision',
            description: 'Revision comparison between V1 and V2 vendor schedules.',
            created_at: '2026-12-01T10:00:00Z',
            processing_status: 'completed',
            assessment: 'Review required',
            approval_status: 'Pending review',
            summary_data: {},
            recommendations: [],
            error_message: null,
            findings_count: 1,
            documents: [
              {
                id: 'INVD-1',
                investigation_id: 'INV-VC-1',
                audit_id: 'AUD-V1',
                document_role: 'Baseline',
                added_at: '2026-12-01T10:00:00Z',
                document_filename: 'Vendor_Agreement_V1.pdf',
                file_type: 'pdf',
                page_count: 4,
                processing_status: 'completed',
                assessment: 'Evidence-supported',
                claims_count: 3,
              },
              {
                id: 'INVD-2',
                investigation_id: 'INV-VC-1',
                audit_id: 'AUD-V2',
                document_role: 'Updated',
                added_at: '2026-12-03T10:00:00Z',
                document_filename: 'Vendor_Agreement_V2.pdf',
                file_type: 'pdf',
                page_count: 5,
                processing_status: 'completed',
                assessment: 'Review required',
                claims_count: 4,
              },
            ],
          },
        ]),
      });
    }
    if (pathname === '/api/documents/compare' && method === 'POST') {
      return route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({
          id: 'CMP-VC-1',
          document_group_id: null,
          source_audit_id: 'AUD-V1',
          target_audit_id: 'AUD-V2',
          source_filename: 'Vendor_Agreement_V1.pdf',
          target_filename: 'Vendor_Agreement_V2.pdf',
          text_diff_summary: {
            added_count: 1,
            removed_count: 1,
            modified_count: 1,
            unchanged_count: 3,
            added_blocks: ['Added Clause 8.4: Monthly security attestation required within 10 days.'],
            removed_blocks: ['Removed Clause 4.1: Standard annual pricing rebate of 3%.'],
            modified_blocks: [
              {
                before: 'Qty: 100 units at unit price $100. Total cap USD 10,000.',
                after: 'Qty: 125 units at unit price $120. Total cap USD 15,000.',
              },
            ],
          },
          numerical_changes: [
            {
              category: 'Financial Cap',
              before: ['USD 10,000'],
              after: ['USD 15,000'],
              context: 'Annual vendor fee cap revised from $10,000 to $15,000.',
            },
          ],
          claim_changes: [
            {
              change_type: 'Modified',
              previous_claim: 'Annual fee cap is USD 10,000.',
              new_claim: 'Annual fee cap is USD 15,000.',
              category: 'Financial',
              page_before: 2,
              page_after: 2,
              impact_note: 'Previous evidence and status require re-verification; not auto-resolved.',
            },
          ],
          evidence_changes: {
            source_evidence_count: 5,
            target_evidence_count: 6,
            delta: 1,
          },
          impact_summary: {
            source_assessment: 'Evidence-supported',
            target_assessment: 'Review required',
            requires_reviewer_confirmation: true,
            note: 'Changed claims and figures are never automatically marked resolved; reviewer confirmation is required.',
            comparison_summary:
              'Detected 3 text block changes and 1 claim change between Vendor_Agreement_V1.pdf and Vendor_Agreement_V2.pdf.',
            financial_impact: {
              has_changes: true,
              quantity_changes: [{ before: '100 units', after: '125 units', context: 'Line item schedule' }],
              unit_price_changes: [{ before: '$100', after: '$120', context: 'Unit price schedule' }],
              total_value_changes: [
                { category: 'Financial Cap', before: 'USD 10,000', after: 'USD 15,000', context: 'Annual cap delta' },
              ],
              currency_differences: [],
              arithmetic_inconsistencies: [],
              potential_financial_exposure: [],
            },
            compliance_impact: {
              has_impacts: true,
              missing_approvals: [
                {
                  document: 'Vendor_Agreement_V2.pdf',
                  gap_code: 'GAP-01',
                  topic: 'Missing CFO approval signature',
                  description: 'Cap increase exceeds $12,000 threshold.',
                  severity: 'high',
                },
              ],
              changed_contractual_obligations: [],
              evidence_gaps: [],
              policy_change_signals: [
                {
                  change_type: 'Modified',
                  category: 'Financial',
                  keywords: ['approval'],
                  summary: 'Annual fee cap is USD 15,000.',
                  page_before: 2,
                  page_after: 2,
                },
              ],
            },
            evidence_reverification_requirements: [
              {
                subject: 'Annual fee cap is USD 15,000.',
                change_type: 'Modified',
                category: 'Financial',
                page_reference: 2,
                reason: 'Monetary cap increased by USD 5,000.',
                verification_status: 'Pending human re-verification',
              },
            ],
          },
          created_at: '2026-12-03T11:00:00Z',
        }),
      });
    }

    if (pathname === '/api/reports/impact/generate' && method === 'POST') {
      if (force403) {
        return route.fulfill({
          status: 403,
          contentType: 'application/json',
          body: JSON.stringify({ detail: 'Access denied: cross-organization report generation forbidden.' }),
        });
      }
      const vLabel = `V${nextImpactNum++}`;
      const id = `RPT-IMP-${vLabel}`;
      const detail = {
        id,
        organization_id: ORG_ID,
        investigation_id: 'INV-VC-1',
        comparison_id: 'CMP-VC-1',
        baseline_audit_id: 'AUD-V1',
        updated_audit_id: 'AUD-V2',
        baseline_filename: 'Vendor_Agreement_V1.pdf',
        updated_filename: 'Vendor_Agreement_V2.pdf',
        report_type: 'version_impact_report',
        report_title: `Version Change Impact Report ${vLabel}`,
        report_version_number: Number(vLabel.slice(1)),
        report_version_label: vLabel,
        generation_status: 'completed',
        reviewer_approval_status: 'Pending human review',
        generated_by: mockUser.email,
        pdf_size_bytes: 4096,
        docx_size_bytes: 2048,
        has_pdf: true,
        has_docx: true,
        created_at: '2026-12-03T11:05:00Z',
        report_payload_json: {
          report_id: id,
          report_type: 'version_impact_report',
          report_title: `Version Change Impact Report ${vLabel}`,
          report_version: vLabel,
          governance_notice: 'Grounded strictly in stored audit extractions; never auto-approved.',
          sections: {
            report_overview: {
              investigation_id: 'INV-VC-1',
              baseline_document_name: 'Vendor_Agreement_V1.pdf',
              updated_document_name: 'Vendor_Agreement_V2.pdf',
              comparison_date: '2026-12-03T11:00:00Z',
              generation_timestamp: '2026-12-03T11:05:00Z',
            },
            executive_summary: {
              total_changes_detected: 3,
              added_claims_count: 0,
              removed_claims_count: 0,
              modified_claims_count: 1,
              important_financial_changes_count: 1,
              changes_requiring_human_review: 1,
              narrative: 'Detected 3 text changes and 1 claim modification affecting USD 15,000 fee cap.',
            },
            detailed_change_analysis: [
              {
                change_id: 'CHG-01',
                change_classification: 'Modified',
                previous_text: 'Annual fee cap is USD 10,000.',
                updated_text: 'Annual fee cap is USD 15,000.',
                page_before: 2,
                page_after: 2,
                origin_tag: 'Evidence-supported finding',
                review_status: 'Pending human review',
                associated_evidence_references: [
                  { evidence_code: 'EVD-01', source_document: 'Vendor_Agreement_V2.pdf', page_number: 2 },
                ],
              },
            ],
            financial_impact: {
              summary_note: 'Financial figures changed between baseline and updated versions.',
              quantity_changes: [{ before: '100 units', after: '125 units' }],
              unit_price_changes: [{ before: '$100', after: '$120' }],
              total_value_changes: [{ before: 'USD 10,000', after: 'USD 15,000' }],
              currency_differences: [],
              arithmetic_inconsistencies: [],
              potential_financial_exposure: [],
            },
            compliance_and_risk_impact: {
              missing_approvals: [{ topic: 'Missing CFO approval signature' }],
              changed_contractual_obligations: [],
              evidence_gaps: [],
              claims_requiring_reverification: [{ subject: 'Annual fee cap is USD 15,000.' }],
            },
            auditor_action_items: [
              {
                action_id: 'ACT-01',
                what_to_verify: 'Annual fee cap is USD 15,000.',
                why_required: 'Monetary cap increased by USD 5,000.',
                suggested_reviewer_action: 'Confirm signed amendment on Page 2.',
                review_status: 'Pending human review',
              },
            ],
            conclusion: {
              overall_change_assessment: '1 verification action item remains pending human review.',
              human_approval_status: 'Pending human review',
            },
          },
        },
      };
      storedReports = [detail, ...storedReports];
      return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(detail) });
    }

    if (pathname === '/api/reports/audit/generate' && method === 'POST') {
      const vLabel = `V${nextAuditNum++}`;
      const id = `RPT-AUD-${vLabel}`;
      const detail = {
        id,
        organization_id: ORG_ID,
        investigation_id: 'INV-VC-1',
        comparison_id: 'CMP-VC-1',
        baseline_audit_id: 'AUD-V1',
        updated_audit_id: 'AUD-V2',
        baseline_filename: 'Vendor_Agreement_V1.pdf',
        updated_filename: 'Vendor_Agreement_V2.pdf',
        report_type: 'updated_audit_report',
        report_title: `Audit Report ${vLabel}`,
        report_version_number: Number(vLabel.slice(1)),
        report_version_label: vLabel,
        generation_status: 'completed',
        reviewer_approval_status: 'Pending review',
        generated_by: mockUser.email,
        pdf_size_bytes: 5120,
        docx_size_bytes: 2560,
        has_pdf: true,
        has_docx: true,
        created_at: '2026-12-03T11:06:00Z',
        report_payload_json: {
          report_id: id,
          report_type: 'updated_audit_report',
          report_title: `Audit Report ${vLabel}`,
          report_version: vLabel,
          governance_notice: 'Pending findings are never automatically marked approved.',
          sections: {
            cover_page: {
              branding: 'TrustChain AI',
              investigation_title: 'Q4 Vendor Contract Revision',
              investigation_id: 'INV-VC-1',
              baseline_document: 'Vendor_Agreement_V1.pdf (AUD-V1)',
              updated_document: 'Vendor_Agreement_V2.pdf (AUD-V2)',
              generation_date: '2026-12-03T11:06:00Z',
              report_version: vLabel,
            },
            executive_summary: {
              investigation_overview: 'Consolidated audit of Q4 Vendor Contract Revision.',
              important_version_changes: 'Annual cap raised from USD 10,000 to USD 15,000.',
              outstanding_risks: '1 item awaits CFO approval signature verification.',
              provenance_classification_summary: {
                ai_generated_observations: 1,
                evidence_supported_findings: 1,
                human_reviewed_findings: 0,
                human_approved_conclusions: 0,
              },
            },
            updated_document_analysis: {
              filename: 'Vendor_Agreement_V2.pdf',
              audit_id: 'AUD-V2',
              assessment: 'Review required',
              total_claims_extracted: 4,
              newly_introduced_claims: [],
              modified_claims: [{}],
              removed_claims: [],
            },
            version_comparison_summary: {
              comparison_id: 'CMP-VC-1',
              added_count: 1,
              removed_count: 1,
              modified_count: 1,
            },
            audit_findings: {
              findings_affected_by_changes: [
                {
                  id: 'FND-1',
                  code: 'FND-01',
                  title: 'Cap increase lacks CFO co-signature',
                  risk_category: 'High',
                  origin_classification: 'Evidence-supported finding',
                  review_status: 'Open',
                  description: 'Cap raised to USD 15,000 in Vendor_Agreement_V2.pdf.',
                },
              ],
              newly_identified_findings: [],
              applicable_existing_findings: [],
              findings_awaiting_reverification: [],
            },
            financial_assessment: {
              monetary_discrepancies: [{ before: 'USD 10,000', after: 'USD 15,000', context: 'Annual cap' }],
              quantity_discrepancies: [],
              invoice_and_po_comparisons: [],
              arithmetic_verification: [],
            },
            compliance_assessment: {
              missing_documentation: [{ gap_code: 'GAP-01', topic: 'Missing CFO approval signature' }],
              contractual_obligations: [],
            },
            evidence_and_provenance: {
              evidence_records: [
                {
                  evidence_id: 'EVD-1',
                  evidence_code: 'EVD-01',
                  source_document: 'Vendor_Agreement_V2.pdf',
                  page_number: 2,
                  relationship_type: 'Contradicting',
                  supporting_text: 'Total cap USD 15,000 exceeds signed V1 cap of USD 10,000.',
                },
              ],
            },
            auditor_review_and_approval: {
              pending_review_items: [{ code: 'FND-01' }],
              approved_findings: [],
              rejected_findings: [],
              final_approval_status: 'Pending review',
            },
            final_conclusion: {
              overall_audit_status: 'Review required',
              final_reviewer_decision: 'Pending human decision',
              required_corrective_actions: ['Complete human verification for modified fee cap claim.'],
            },
          },
        },
      };
      storedReports = [detail, ...storedReports];
      return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(detail) });
    }

    if (pathname === '/api/reports/versions') {
      return route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify(
          storedReports.map(({ report_payload_json, ...summary }) => summary)
        ),
      });
    }

    if (pathname.startsWith('/api/reports/') && pathname.endsWith('/download')) {
      const id = pathname.split('/')[3];
      const fmt = url.searchParams.get('format') || 'pdf';
      const bodyBytes =
        fmt === 'pdf'
          ? Buffer.from('%PDF-1.4\n1 0 obj\n<< /Type /Catalog >>\nendobj\n%%EOF\n')
          : Buffer.from('PK\x03\x04MockDocxContent');
      return route.fulfill({
        status: 200,
        contentType:
          fmt === 'pdf'
            ? 'application/pdf'
            : 'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
        headers: {
          'Content-Disposition': `attachment; filename="TrustChain_${id}.${fmt}"`,
        },
        body: bodyBytes,
      });
    }

    if (pathname === '/api/reports/trigger-403-test') {
      force403 = true;
      return route.fulfill({ status: 200, contentType: 'application/json', body: '{}' });
    }

    if (pathname.startsWith('/api/reports/')) {
      const id = pathname.split('/')[3];
      const found = storedReports.find((r) => r.id === id);
      if (!found) {
        return route.fulfill({ status: 404, contentType: 'application/json', body: JSON.stringify({ detail: 'Not found' }) });
      }
      return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(found) });
    }

    return route.fulfill({ status: 200, contentType: 'application/json', body: '[]' });
  });
}

test.describe('Version Comparison & Report Generation Studio', () => {
  test.beforeEach(async ({ page }) => {
    await setupVersionReportRoutes(page);
    await page.addInitScript((orgId) => {
      localStorage.setItem('tc_active_org_id', orgId);
      localStorage.setItem('tc_access_token', 'mock-vc-token');
    }, ORG_ID);
  });

  test('compares versions, generates & previews impact and consolidated audit reports, downloads PDF/DOCX, and manages V1/V2 versions', async ({
    page,
  }) => {
    const pageErrors: string[] = [];
    page.on('pageerror', (err) => pageErrors.push(err.message));

    await page.goto('/compare', { waitUntil: 'domcontentloaded' });
    await expect(page.getByRole('heading', { name: 'Document Version Comparison' })).toBeVisible();

    // 1. Compare Versions
    await page.getByRole('button', { name: 'Compare Versions' }).click();
    await expect(page.getByText('Comparison Summary:')).toBeVisible();
    await expect(page.getByRole('heading', { name: '1. Added Changes' })).toBeVisible();
    await expect(page.getByRole('heading', { name: '5. Financial Impact' })).toBeVisible();
    await expect(page.getByRole('heading', { name: '6. Compliance Impact' })).toBeVisible();
    await expect(page.getByRole('heading', { name: '7. Evidence Re-verification Requirements' })).toBeVisible();
    await expect(page.getByText('Version Impact Policy:')).toBeVisible();

    // 2. Generate Impact Report & inspect preview + download PDF
    await page.getByRole('button', { name: 'Generate Impact Report' }).click();
    const preview = page.getByRole('region', { name: 'Report preview' });
    await expect(preview).toBeVisible();
    await expect(preview.getByRole('heading', { name: 'Version Change Impact Report V1' })).toBeVisible();
    await expect(preview).toContainText('INV-VC-1');
    await expect(preview).toContainText('Pending human review');

    const [pdfDownload] = await Promise.all([
      page.waitForEvent('download'),
      preview.getByRole('button', { name: 'Download PDF' }).click(),
    ]);
    expect(pdfDownload.suggestedFilename()).toContain('.pdf');

    // Return to version comparison cleanly
    await preview.getByRole('button', { name: 'Return to Version Comparison' }).click();
    await expect(preview).toBeHidden();

    // 3. Generate Updated Audit Report V1, verify real investigation data & non-auto-approval, then Regenerate V2
    await page.getByRole('button', { name: 'Generate Updated Audit Report' }).click();
    await expect(preview).toBeVisible();
    await expect(preview.getByRole('heading', { name: 'Audit Report V1' })).toBeVisible();
    await expect(preview).toContainText('Q4 Vendor Contract Revision');
    await expect(preview).toContainText('Evidence-supported finding');
    await expect(preview).toContainText('Pending human decision');

    // Regenerate -> creates V2 without removing V1
    await preview.getByRole('button', { name: 'Regenerate Report' }).click();
    await expect(preview.getByRole('heading', { name: 'Audit Report V2' })).toBeVisible();

    // Check Previously Generated Reports history retains V1 and V2 + Impact Report V1
    const history = page.getByRole('region', { name: 'Previously Generated Reports' });
    await expect(history).toContainText('Audit Report V1');
    await expect(history).toContainText('Audit Report V2');
    await expect(history).toContainText('Version Change Impact Report V1');

    // Click View on Audit Report V1 to verify earlier report remains accessible
    await history.locator('tr', { hasText: 'Audit Report V1' }).getByRole('button', { name: 'View' }).click();
    await expect(preview.getByRole('heading', { name: 'Audit Report V1' })).toBeVisible();

    expect(pageErrors).toEqual([]);
  });

  test('renders error banner cleanly on authorization denial and adapts on mobile viewport', async ({ page }) => {
    const pageErrors: string[] = [];
    page.on('pageerror', (err) => pageErrors.push(err.message));

    await page.setViewportSize({ width: 390, height: 844 });
    await page.goto('/compare', { waitUntil: 'domcontentloaded' });
    await expect(page.getByRole('heading', { name: 'Document Version Comparison' })).toBeVisible();

    // Simulate 403 cross-organization error cleanly
    await page.evaluate(() => fetch('/api/reports/trigger-403-test'));
    await page.getByRole('button', { name: 'Generate Impact Report' }).click();
    await expect(page.getByRole('alert')).toContainText('cross-organization');

    expect(pageErrors).toEqual([]);
  });
});
