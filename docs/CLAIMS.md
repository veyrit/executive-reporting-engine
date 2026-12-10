# Engineering evidence

Each section corresponds to one linked claim in the case study. Paths below are relative to the repository root. The documentation tests resolve the named functions and test methods using Python's AST. [Case study](../README.md#evidence-for-the-result)

## Input admission

`exec_report/policy.py::load_policy` checks the policy schema. `exec_report/ledger.py::load_ledger` and `exec_report/ledger.py::load_budget` admit typed rows within that policy. Boundary cases include `tests/test_ledger.py::LedgerTests.test_quarter_boundary`, `tests/test_ledger.py::LedgerTests.test_quote_in_unquoted_cell` and `tests/test_ledger.py::LedgerTests.test_memo_formula_after_whitespace`.

## Financial reconciliation

`exec_report/reconcile.py::reconcile` builds the reports and calls `exec_report/reconcile.py::_verify_cross_foot`. The checks cover the signed waterfall, half-even basis points and inclusive materiality. See `tests/test_reconcile.py::ReconcileTests.test_signed_cost_reversal`, `tests/test_reconcile.py::ReconcileTests.test_basis_points_half_even`, `tests/test_reconcile.py::ReconcileTests.test_absolute_alert_boundary` and `tests/test_reconcile.py::ReconcileTests.test_cross_foot_accounts_all_columns`.

## Visible reports

`exec_report/xlsx_pack.py::verify_xlsx_bytes` reconstructs typed cells. `exec_report/pdf_pack.py::verify_pdf_bytes` resolves object offsets and decodes page content, including visible amount, percentage and label strings. `tests/test_xlsx_pack.py::ReadBackTests.test_cross_foot_from_account_cells`, `tests/test_pdf_pack.py::PdfReaderTests.test_kpi` and `tests/test_pdf_pack.py::PdfReaderTests.test_chart_geometry` exercise divergent values or marks.

## Publication and verification

`exec_report/publish.py::publish_directory` rechecks the inputs and stages the receipt with its artifacts. `exec_report/verify_pack.py::verify_pack_directory` compares the reconstructed reports, re-reads the four files, and verifies the directory inventory again. File identity, mode, ownership, link count, size and timestamps are checked across reads. Frozen-clock regressions include `tests/test_verify_pack.py::PackVerifyTests.test_same_size_overwrite_same_tick` and `tests/test_publish.py::PublishTests.test_staging_late_entry_same_tick`. See `tests/test_publish.py::PublishTests.test_concurrent_empty_destination`, `tests/test_verify_pack.py::PackVerifyTests.test_extra_entries` and `tests/test_verify_pack.py::PackVerifyTests.test_rebound_thresholds`.

## Scale and order

`scripts/stress_data.py::reference_summary` uses signed category coefficients and exact rational rounding. `scripts/verify_stress.py::exercise` checks the original and shuffled 50,000-row packs and ten rejection cases. `tests/test_properties.py::PropertyTests.test_seeded_pack_histories` runs 220 monthly and quarterly histories and verifies each published directory twice.

## Release evidence

`scripts/release_candidate.py::verify_tree` checks the nested inventory, file metadata and digests against the pinned manifest. It then re-reads the files and checks each directory’s entries through a fresh descriptor. `tests/test_release_candidate.py::ReleaseCandidateTests.test_same_size_overwrite_same_ctime_tick` and `tests/test_release_candidate.py::ReleaseCandidateTests.test_late_entry_same_ctime_tick` check the release results with frozen timestamps. `scripts/architecture.py::render` generates the checked diagram and `scripts/evidence_png.py::verify_layout` checks the positions used for the cards. The dedicated geometry and release controls include `tests/test_architecture.py::ArchitectureTests.test_generated_geometry`, `tests/test_evidence_png.py::EvidenceTests.test_text_border_padding` and `tests/test_release_candidate.py::ReleaseCandidateTests.test_closed_inventory`. `tests/test_pdf_layout.py::PdfLayoutTests.test_step3_fixture_pages` and `tests/test_pdf_layout.py::PdfLayoutTests.test_quarterly_demo_pages` inspect the existing PDF drawing instructions.

## Benchmark method

`scripts/benchmark.py::benchmark` runs four commands per trial. `scripts/benchmark.py::_measure` uses a monotonic clock and the individual child's resource accounting. The deterministic digest binds the four CLI receipts. `tests/test_benchmark.py::BenchmarkTests.test_two_trials` exercises this with a small journal. `tests/test_benchmark.py::BenchmarkTests.test_odd_median_and_peak` checks the reported statistics.
