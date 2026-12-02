# End-to-End Product Demonstration Guide (`DEMO_GUIDE.md`)

**Status**: `Implemented` & `Tested`.

## 1. Synthetic Demonstration Dataset
- Document: `samples/acme_q4_2026_demo_report.txt` (explicitly labeled `[SYNTHETIC DEMONSTRATION DATA]`).
- Ground-Truth Answer Key: `samples/acme_q4_2026_demo_answer_key.json`.
- Planted Issues:
  1. `DEMO-ISSUE-1` (Numerical inconsistency): Page 1 Net Revenue `$14,200,000` / Operating Profit `$4,800,000` vs Page 3 Ledger `$12,600,000` / `$3,900,000`.
  2. `DEMO-ISSUE-2` (Contradictory statement): Page 2 states SOC 2 Type II finalized in Oct 2026 vs Page 4 external audit fieldwork pending Q1 2027.
  3. `DEMO-ISSUE-3` (Unsupported assertion): Page 2 claim of 42% higher cost efficiency with zero benchmark source.
  4. `DEMO-ISSUE-4` (Missing information): Page 3 omits depreciation schedule, useful-life assumptions, and variance methodology.
  5. `DEMO-ISSUE-5` (Ambiguous claim): Page 4 cloud migration claim lacking baseline or timeframe.

## 2. Running the Demonstration
- **Via UI**: Navigate to **Launch Readiness** (`/launch-readiness`) and click **Run Demo**.
- **Via API**: `POST /api/demo/run` (requires `run_audit` permission).
- Executes real upload -> magic-byte validation -> 8-stage pipeline -> domain classification -> multi-document investigation -> domain engines -> risk summary -> 15-section PDF generation.

## 3. Safe Reset
- Click **Reset Demo** in UI or call `POST /api/demo/reset`.
- Deletes only synthetic demo-tagged audits (`SYNTHETIC_DEMO_%`) and investigations (`[SYNTHETIC DEMO]%`) in the active organization. Real user audits and investigations remain untouched.
