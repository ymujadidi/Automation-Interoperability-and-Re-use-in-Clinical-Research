"""Skip the tests whose inputs are not distributed.

Many tests run the pipeline on a study form, the reference model or the completed
reviews. These inputs are not distributed (see DATA_AVAILABILITY.md), and the tests
that need them are skipped when they are absent. The reason given by `pytest -rs`
names the file required.

A failure is converted to a skip only when the error names one of the files listed in
`RESTRICTED_INPUTS`. Any other failure is reported as a failure.

To run these tests, place the files at the paths given below. Their structure is
described in docs/INPUT_FORMATS.md.
"""

from __future__ import annotations

from pathlib import Path

import pytest

#: Inputs that are not redistributed, and what each is.
RESTRICTED_INPUTS: dict[str, str] = {
    "OVG_CRF_Reference_Model_v1_7_RC1_final_YM.xlsx": (
        "the OVG CRF Reference Model v1.7-RC1 workbook (external input, not distributed)"
    ),
    "instrument.csv": "a REDCap data dictionary (study instrument)",
    "openclinica_crf_b.xls": "an OpenClinica 3 CRF template (study instrument)",
    "openclinica_crf_a.xls": "an OpenClinica 3 CRF template (study instrument)",
    "CONTEXT_FIRST_V1_DEVELOPMENT_GOLD_PROVISIONAL_v1_0.xlsx": "the provisional development gold set",
    "CONTEXT_FIRST_V1_DEVELOPMENT_OCCURRENCE_GOLD_v1_2.csv": "the canonical occurrence gold set",
    "CONTEXT_FIRST_V1_DEVELOPMENT_SEMANTIC_GOLD_v1_2.csv": "the canonical semantic gold set",
    "CONTEXT_FIRST_V1_GOLD_MIGRATION_CHECKSUMS.json": "gold migration checksums",
    "OVG_instrument_occurrence_gold_v0_1.csv": "the occurrence gold reference",
    "OVG_instrument_semantic_pair_gold_v0_1.csv": "the semantic pair gold reference",
    "REVIEWER_A_COMPLETED.xlsx": "a completed reviewer workbook",
    "CONTEXT_FIRST_V1_CASE_ID_LEDGER.csv": "the case identifiers issued to the reviewers",
    "CONTEXT_FIRST_V1_REFERENCE_SET_MANIFEST.json": "the record of the reference set",
    "retrospective_reanalysis.yaml": "the retrospective reanalysis configuration",
}

#: Error types that mean "the input is not here", as opposed to "the code is wrong".
#:
#: ``WorkbookStructureError`` is raised both for a missing workbook and for a malformed
#: one. Only the former is ever converted, because the conversion additionally requires
#: the error text to name a file in ``RESTRICTED_INPUTS``: a malformed-workbook test
#: builds its workbook under a temporary path, which never matches that closed list.
_MISSING_INPUT_ERRORS = (
    "SourceImportError",
    "FileNotFoundError",
    "WorkbookStructureError",
    "UnavailableAdapterError",
)

_SEE = "Not redistributed; see DATA_AVAILABILITY.md."


def _restricted_input_named_in(text: str) -> str | None:
    """Return the restricted input this error is about, or None."""
    if not any(name in text for name in _MISSING_INPUT_ERRORS):
        return None
    for filename in RESTRICTED_INPUTS:
        if filename in text:
            return filename
    return None


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item, call):
    """Report a missing restricted input as a skip rather than a failure."""
    outcome = yield
    report = outcome.get_result()
    if report.outcome != "failed" or call.excinfo is None:
        return

    filename = _restricted_input_named_in(str(call.excinfo.getrepr(style="line")))
    if filename is None:
        return

    report.outcome = "skipped"
    # pytest renders a skip's short summary by unpacking longrepr as
    # (path, lineno, reason), so a converted report must carry that shape or
    # `pytest -rs` raises. A bare string here is not enough.
    report.longrepr = (
        str(item.path),
        (item.location[1] or 0) + 1,
        f"Requires {filename} — {RESTRICTED_INPUTS[filename]}. {_SEE}",
    )


@pytest.hookimpl(hookwrapper=True)
def pytest_collectreport(report):
    """Same, for modules that load a restricted input while being imported."""
    outcome = yield
    del outcome
    if report.outcome != "failed":
        return

    filename = _restricted_input_named_in(str(report.longrepr))
    if filename is None:
        return

    report.outcome = "skipped"
    report.longrepr = (
        str(getattr(report, "fspath", "") or report.nodeid),
        0,
        f"Requires {filename} — {RESTRICTED_INPUTS[filename]}. {_SEE}",
    )


def pytest_report_header(config) -> list[str]:
    """Report how many of the undistributed inputs are absent."""
    del config
    present = [name for name in RESTRICTED_INPUTS if _exists_somewhere(name)]
    missing = len(RESTRICTED_INPUTS) - len(present)
    if not missing:
        return ["restricted inputs: all present; the full suite will run"]
    return [
        f"restricted inputs: {missing} of {len(RESTRICTED_INPUTS)} absent "
        "(tests needing them are skipped, not failed) — see DATA_AVAILABILITY.md"
    ]


#: Tests whose inputs are not distributed, where the failure would not name the file.
#:
#: The code under test reports that nothing was found and does not raise an error, so the
#: rule above cannot recognise the cause. Each entry gives part of the test identifier,
#: the path that must exist and a description. The test runs if the path exists.
DD = "a REDCap data dictionary (study instrument)"
REV = "a reviewer occurrence record (withheld: it carries instrument wording)"
WB = (
    "the OVG CRF Reference Model v1.7-RC1 workbook, an external input that is not "
    "distributed with this repository"
)

DECLARED_INPUT_DEPENDENCIES: tuple[tuple[str, str, str], ...] = (
    # tests/integration/test_cli.py — end-to-end CLI over a real data dictionary
    ("test_cli.py::TestImport::test_the_run_id_is_deterministic", "instrument.csv", DD),
    ("test_cli.py::TestImport::test_openclinica_imports_without_rules", "instrument.csv", DD),
    ("test_cli.py::TestImport::test_redcap_imports_and_reports_a_run_id", "instrument.csv", DD),
    ("test_cli.py::TestImport::test_import_findings_are_printed", "instrument.csv", DD),
    ("test_cli.py::TestStageCommands::test_classify_continues_the_run", "instrument.csv", DD),
    ("test_cli.py::TestStageCommands::test_a_stage_command_does_not_run_past_its_stage", "instrument.csv", DD),
    ("test_cli.py::TestRun::test_a_manifest_run_matches_a_flag_run", "instrument.csv", DD),
    ("test_cli.py::TestRun::test_it_reports_the_totals", "instrument.csv", DD),
    ("test_cli.py::TestRun::test_it_breaks_the_queue_down_by_reason", "instrument.csv", DD),
    ("test_cli.py::TestRun::test_it_writes_a_machine_readable_manifest", "instrument.csv", DD),
    ("test_cli.py::TestRun::test_it_persists_to_the_named_store", "instrument.csv", DD),
    ("test_cli.py::TestQueue::test_the_queue_needs_the_workbook_it_was_built_against", "instrument.csv", DD),
    ("test_cli.py::TestQueue::test_json_output_is_machine_readable", "instrument.csv", DD),
    ("test_cli.py::TestEvaluate::test_it_reports_per_stage_without_gold_data", "instrument.csv", DD),
    ("test_cli.py::TestEvaluate::test_it_computes_no_accuracy_without_gold_data", "instrument.csv", DD),
    ("test_cli.py::TestEvaluate::test_json_output_is_written_when_asked", "instrument.csv", DD),
    ("test_cli.py::TestEvaluate::test_rq1_reports_sensitivity_not_performance", "instrument.csv", DD),
    ("test_cli.py::TestEvaluate::test_a_gold_file_is_read_and_partitioned", "instrument.csv", DD),
    ("test_cli.py::TestReviewRoundTrip::test_the_export_has_one_row_per_assertion", "instrument.csv", DD),
    ("test_cli.py::TestReviewRoundTrip::test_xlsx_is_the_default_format", "instrument.csv", DD),
    ("test_cli.py::TestReviewRoundTrip::test_decisions_apply_and_the_queue_shrinks", "instrument.csv", DD),
    ("test_cli.py::TestReviewRoundTrip::test_a_reviewer_is_required", "instrument.csv", DD),
    ("test_cli.py::TestReviewRoundTrip::test_refused_rows_are_reported_and_exit_non_zero", "instrument.csv", DD),
    # tests/integration/test_pipeline_orchestration.py — orchestration over real packages
    ("test_pipeline_orchestration.py::TestResume::test_resuming_after_a_failed_stage_keeps_the_completed_prefix", "instrument.csv", DD),
    ("test_pipeline_orchestration.py::TestResume::test_the_failed_stage_is_recorded_before_it_is_raised", "instrument.csv", DD),
    ("test_pipeline_orchestration.py::TestBatch::test_a_failing_package_does_not_stop_the_others", "instrument.csv", DD),
    ("test_pipeline_orchestration.py::TestBatch::test_assertions_are_persisted_once", "instrument.csv", DD),
    # the remainder depend on withheld datasets or on generated run artefacts
    ("test_provider_benchmark_cases.py::TestNoHeldOutMaterialIsUsed", "data/held_out",
     "the held-out benchmark material"),
    ("test_context_first_v1_stage_b2.py::TestTheLabelledDataAudit", "data/gold",
     "the adjudicated gold datasets"),
    ("test_context_first_v1_stage_d.py::TestTheFrozenRun::test_the_archived_packets_were_not_used",
     "data/packets", "the archived reviewer packets"),
    ("test_context_first_v1_terminology_v1_2.py::TestCheck8HistoricalArtefactsGoThroughTheMigrationLayer::test_the_audit_records_that_it_migrated",
     "docs/experiments/CONTEXT_FIRST_V1_REVIEWER_A_OCCURRENCES.csv", REV),
    ("test_context_first_v1_terminology_v1_2.py::TestIssuedCaseIdentifiersAreFrozen::test_the_packets_carry_exactly_the_ledger_identifiers",
     "docs/experiments/CONTEXT_FIRST_V1_REVIEWER_A_OCCURRENCES.csv", REV),
    ("test_final_diagnostic_wfs_gold_isolation.py",
     "experiments/final_diagnostic_wfs_cross_model/frozen/final_diagnostic_wfs_classification_inputs.jsonl",
     "the frozen model-visible inputs (withheld: they carry instrument wording)"),
    ("test_ch5_llm_semantics_retrospective.py::TestRunGuardEnvironment::test_diagnose_run_guard_reports_research_schedule",
     "experiments/ch5_llm_semantics/work/inference_bundles.json",
     "a generated inference bundle from a live run"),

    # These exercise a command-line entry point against the reference model workbook.
    # Without it the command exits non-zero and prints "reference workbook not found"
    # or "is unavailable", so the test fails on an exit code or on absent output rather
    # than by raising. Each was run and its output read before being declared here.
    ("test_cli.py::TestReferenceValidate::test_it_reports_the_binding",
     "OVG_CRF_Reference_Model_v1_7_RC1_final_YM.xlsx", WB),
    ("test_cli.py::TestReferenceValidate::test_it_reports_the_workbook_findings",
     "OVG_CRF_Reference_Model_v1_7_RC1_final_YM.xlsx", WB),
    ("test_cli.py::TestRun::test_a_failed_package_exits_non_zero",
     "OVG_CRF_Reference_Model_v1_7_RC1_final_YM.xlsx", WB),
    ("test_reference_model_summary.py::TestEntryPoint::test_a_valid_workbook_exits_zero",
     "OVG_CRF_Reference_Model_v1_7_RC1_final_YM.xlsx", WB),
    ("test_ch5_llm_semantics_retrospective.py::TestProviderProbe::"
     "test_cli_metadata_only_is_not_verified",
     "OVG_CRF_Reference_Model_v1_7_RC1_final_YM.xlsx", WB),
)


def pytest_collection_modifyitems(config, items) -> None:
    """Skip tests whose declared input is absent, naming the input in the reason."""
    del config
    root = Path(__file__).parent
    for item in items:
        for fragment, relative_path, description in DECLARED_INPUT_DEPENDENCIES:
            if fragment not in item.nodeid:
                continue
            if (root / relative_path).exists():
                continue
            item.add_marker(
                pytest.mark.skip(
                    reason=f"Requires {relative_path} — {description}. {_SEE}"
                )
            )
            break


def _exists_somewhere(filename: str) -> bool:
    root = Path(__file__).parent
    if (root / filename).is_file():
        return True
    return any(root.rglob(filename))
