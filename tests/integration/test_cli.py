"""The ``ovg-crf`` command surface.

Every command is exercised through :func:`main` with an explicit argv and an output buffer,
so the tests check what a user would see and what exit code they would get.
"""

from __future__ import annotations

import csv
import io
import json
from pathlib import Path

import pytest

from ovg_crf_mapper.cli.main import EXIT_INPUT_ERROR, EXIT_OK, main
from tests.support.workbook import WORKBOOK_PATH

ROOT = Path(__file__).resolve().parents[2]
INSTRUMENT = ROOT / "instrument.csv"
OC_CRF = ROOT / "openclinica_crf_a.xls"
SYNTHETIC_GOLD = ROOT / "tests" / "fixtures" / "evaluation" / "synthetic_gold" / "labels.json"
WORKBOOK = str(WORKBOOK_PATH)


def run_cli(*argv: str) -> tuple[int, str]:
    """Invoke the CLI and capture what it printed."""
    buffer = io.StringIO()
    code = main(list(argv), out=buffer)
    return code, buffer.getvalue()


@pytest.fixture(scope="module")
def imported(tmp_path_factory) -> tuple[Path, str]:
    """One completed import, so the stage commands have a run to continue."""
    work_dir = tmp_path_factory.mktemp("cli")
    code, output = run_cli(
        "import",
        "redcap",
        "--workbook",
        WORKBOOK,
        "--crf",
        str(INSTRUMENT),
        "--study-id",
        "OVG-DEMO",
        "--work-dir",
        str(work_dir),
    )
    assert code == EXIT_OK
    run_id = output.splitlines()[0].removeprefix("run id: ").strip()
    return work_dir, run_id


class TestReferenceValidate:
    def test_it_reports_the_binding(self) -> None:
        code, output = run_cli("reference", "validate", "--workbook", WORKBOOK)
        assert code == EXIT_OK
        assert "1.7-RC1" in output
        assert "a9bab24bb305c127" in output

    def test_it_reports_the_workbook_findings(self) -> None:
        """The two known v1.7-RC1 findings are surfaced, not swallowed."""
        code, output = run_cli("reference", "validate", "--workbook", WORKBOOK)
        assert code == EXIT_OK
        assert "1 info, 1 warning" in output

    def test_a_missing_workbook_is_an_error_not_a_traceback(self, tmp_path) -> None:
        code, _ = run_cli("reference", "validate", "--workbook", str(tmp_path / "absent.xlsx"))
        assert code == EXIT_INPUT_ERROR

    def test_no_workbook_at_all_is_refused(self, monkeypatch) -> None:
        """It never searches the working directory for something that looks like a workbook."""
        monkeypatch.delenv("OVG_SETTINGS_FILE", raising=False)
        code, _ = run_cli("reference", "validate")
        assert code == EXIT_INPUT_ERROR


class TestImport:
    def test_redcap_imports_and_reports_a_run_id(self, imported) -> None:
        _, run_id = imported
        assert run_id.startswith("RUN-")

    def test_the_run_id_is_deterministic(self, tmp_path) -> None:
        argv = (
            "import",
            "redcap",
            "--workbook",
            WORKBOOK,
            "--crf",
            str(INSTRUMENT),
            "--study-id",
            "OVG-DEMO",
            "--work-dir",
            str(tmp_path),
        )
        first = run_cli(*argv)[1].splitlines()[0]
        second = run_cli(*argv)[1].splitlines()[0]
        assert first == second

    def test_import_findings_are_printed(self, imported) -> None:
        work_dir, _ = imported
        code, output = run_cli(
            "import",
            "redcap",
            "--workbook",
            WORKBOOK,
            "--crf",
            str(INSTRUMENT),
            "--study-id",
            "OVG-DEMO",
            "--work-dir",
            str(work_dir),
        )
        assert code == EXIT_OK
        assert "profile_mapping" in output

    def test_redcap_refuses_rule_files(self, tmp_path) -> None:
        """REDCap branching logic lives in the dictionary; there is nothing to attach."""
        with pytest.raises(SystemExit):
            run_cli(
                "import",
                "redcap",
                "--workbook",
                WORKBOOK,
                "--crf",
                str(INSTRUMENT),
                "--rules",
                "x.xml",
                "--work-dir",
                str(tmp_path),
            )

    def test_openclinica_imports_without_rules(self, tmp_path) -> None:
        code, output = run_cli(
            "import",
            "openclinica",
            "--workbook",
            WORKBOOK,
            "--crf",
            str(OC_CRF),
            "--work-dir",
            str(tmp_path),
        )
        assert code == EXIT_OK
        assert "import" in output

    def test_a_missing_crf_is_an_error(self, tmp_path) -> None:
        code, _ = run_cli(
            "import",
            "redcap",
            "--workbook",
            WORKBOOK,
            "--crf",
            str(tmp_path / "absent.csv"),
            "--work-dir",
            str(tmp_path),
        )
        assert code == EXIT_INPUT_ERROR


class TestStageCommands:
    def test_classify_continues_the_run(self, imported) -> None:
        work_dir, run_id = imported
        code, output = run_cli(
            "classify", "--workbook", WORKBOOK, "--run-id", run_id, "--work-dir", str(work_dir)
        )
        assert code == EXIT_OK
        assert "import     reused" in output
        assert "classify" in output

    def test_a_stage_command_does_not_run_past_its_stage(self, imported) -> None:
        work_dir, run_id = imported
        code, output = run_cli(
            "type", "--workbook", WORKBOOK, "--run-id", run_id, "--work-dir", str(work_dir)
        )
        assert code == EXIT_OK
        assert "classify" not in output

    def test_an_unknown_run_id_is_an_error(self, tmp_path) -> None:
        code, _ = run_cli(
            "classify",
            "--workbook",
            WORKBOOK,
            "--run-id",
            "RUN-nope",
            "--work-dir",
            str(tmp_path),
        )
        assert code == EXIT_INPUT_ERROR


@pytest.fixture(scope="module")
def completed(tmp_path_factory):
    """One full ``ovg-crf run``, reused across the assertions about its output."""
    work_dir = tmp_path_factory.mktemp("run")
    database = work_dir / "assertions.db"
    code, output = run_cli(
        "run",
        "--workbook",
        WORKBOOK,
        "--platform",
        "redcap",
        "--crf",
        str(INSTRUMENT),
        "--work-dir",
        str(work_dir),
        "--database",
        str(database),
    )
    assert code == EXIT_OK
    return work_dir, database, output


class TestRun:
    def test_it_reports_the_totals(self, completed) -> None:
        _, _, output = completed
        assert "total assertions: 198" in output
        assert "awaiting review:  154" in output

    def test_it_breaks_the_queue_down_by_reason(self, completed) -> None:
        _, _, output = completed
        # 98, not 74: DL-053 suppresses a current-administration domain reading where
        # the occurrence records a prior vaccination, and suppression routes to review.
        assert "classification_review: 98" in output
        assert "coverage_review: 35" in output
        # 151, not 154: three data-management controls on this form leave clinical
        # retrieval before a pair is ever formed (DL-083), so they raise no dimension
        # question. They remain in the queue under coverage_review.
        assert "semantic_dimension_review: 151" in output

    def test_it_writes_a_machine_readable_manifest(self, completed) -> None:
        work_dir, _, output = completed
        run_id = output.splitlines()[0].removeprefix("run ").strip()
        manifest = json.loads((work_dir / "runs" / run_id / "manifest.json").read_text("utf-8"))
        assert manifest["assertion_count"] == 198
        assert len(manifest["stages"]) == 10
        assert manifest["reference_model_checksum"].startswith("a9bab24b")

    def test_it_persists_to_the_named_store(self, completed) -> None:
        _, database, _ = completed
        assert database.is_file()

    def test_a_manifest_run_matches_a_flag_run(self, tmp_path) -> None:
        manifest = tmp_path / "run.yaml"
        manifest.write_text(
            f"source_platform: redcap\ncrf_file: {INSTRUMENT.as_posix()}\n", encoding="utf-8"
        )
        code, output = run_cli(
            "run", "--workbook", WORKBOOK, "--manifest", str(manifest), "--work-dir", str(tmp_path)
        )
        assert code == EXIT_OK
        assert "total assertions: 198" in output

    def test_a_failed_package_exits_non_zero(self, tmp_path) -> None:
        manifest = tmp_path / "run.yaml"
        manifest.write_text(
            f"source_platform: redcap\ncrf_file: {(tmp_path / 'absent.csv').as_posix()}\n",
            encoding="utf-8",
        )
        code, output = run_cli(
            "run", "--workbook", WORKBOOK, "--manifest", str(manifest), "--work-dir", str(tmp_path)
        )
        assert code == EXIT_INPUT_ERROR
        assert "failed" in output


@pytest.fixture(scope="module")
def exported(tmp_path_factory):
    """A completed run plus its exported review package."""
    work_dir = tmp_path_factory.mktemp("review-cli")
    database = work_dir / "assertions.db"
    code, output = run_cli(
        "run",
        "--workbook",
        WORKBOOK,
        "--platform",
        "redcap",
        "--crf",
        str(INSTRUMENT),
        "--work-dir",
        str(work_dir),
        "--database",
        str(database),
    )
    assert code == EXIT_OK
    run_id = output.splitlines()[0].removeprefix("run ").strip()
    target = work_dir / "review.csv"
    code, _ = run_cli(
        "export-review",
        "--workbook",
        WORKBOOK,
        "--run-id",
        run_id,
        "--work-dir",
        str(work_dir),
        "--format",
        "csv",
        "--output",
        str(target),
    )
    assert code == EXIT_OK
    return work_dir, database, run_id, target


class TestReviewRoundTrip:
    def test_the_export_has_one_row_per_assertion(self, exported) -> None:
        _, _, _, target = exported
        with target.open(encoding="utf-8", newline="") as handle:
            assert len(list(csv.DictReader(handle))) == 198

    def test_xlsx_is_the_default_format(self, exported) -> None:
        work_dir, _, run_id, _ = exported
        code, output = run_cli(
            "export-review",
            "--workbook",
            WORKBOOK,
            "--run-id",
            run_id,
            "--work-dir",
            str(work_dir),
            "--output",
            str(work_dir / "review.xlsx"),
        )
        assert code == EXIT_OK
        assert "198 assertions" in output
        assert (work_dir / "review.xlsx").is_file()

    def test_decisions_apply_and_the_queue_shrinks(self, exported) -> None:
        work_dir, database, run_id, target = exported
        before = _queue_total(database)

        with target.open(encoding="utf-8", newline="") as handle:
            rows = list(csv.DictReader(handle))
        queued = [row for row in rows if row["review_reasons"]][:3]
        for row in queued:
            row["review_action"] = "accept"
            row["review_status"] = "approved"
            row["review_rationale"] = "checked against the source"
        filled = work_dir / "filled.csv"
        with filled.open("w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
            writer.writeheader()
            writer.writerows(rows)

        code, output = run_cli(
            "import-review",
            "--workbook",
            WORKBOOK,
            "--run-id",
            run_id,
            "--work-dir",
            str(work_dir),
            "--file",
            str(filled),
            "--reviewer",
            "curator@ovg",
            "--database",
            str(database),
        )
        assert code == EXIT_OK
        assert "3 applied" in output
        assert _queue_total(database) == before - 3

    def test_a_reviewer_is_required(self, exported) -> None:
        work_dir, _, run_id, target = exported
        with pytest.raises(SystemExit):
            run_cli(
                "import-review",
                "--workbook",
                WORKBOOK,
                "--run-id",
                run_id,
                "--work-dir",
                str(work_dir),
                "--file",
                str(target),
            )

    def test_refused_rows_are_reported_and_exit_non_zero(self, exported) -> None:
        work_dir, database, run_id, target = exported
        with target.open(encoding="utf-8", newline="") as handle:
            rows = list(csv.DictReader(handle))
        rows[0].update(review_action="accept", review_status="approved", review_rationale="")
        bad = work_dir / "bad.csv"
        with bad.open("w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
            writer.writeheader()
            writer.writerows(rows)

        code, output = run_cli(
            "import-review",
            "--workbook",
            WORKBOOK,
            "--run-id",
            run_id,
            "--work-dir",
            str(work_dir),
            "--file",
            str(bad),
            "--reviewer",
            "curator@ovg",
            "--database",
            str(database),
        )
        assert code == EXIT_INPUT_ERROR
        assert "rationale is empty" in output


class TestQueue:
    def test_the_queue_needs_the_workbook_it_was_built_against(self, tmp_path) -> None:
        """Reading a stored assertion validates its vocabulary; that cannot be done unbound."""
        database = tmp_path / "assertions.db"
        run_cli(
            "run",
            "--workbook",
            WORKBOOK,
            "--platform",
            "redcap",
            "--crf",
            str(INSTRUMENT),
            "--work-dir",
            str(tmp_path),
            "--database",
            str(database),
        )
        code, output = run_cli("queue", "--workbook", WORKBOOK, "--database", str(database))
        assert code == EXIT_OK
        assert "awaiting review: 154" in output

    def test_json_output_is_machine_readable(self, tmp_path) -> None:
        database = tmp_path / "assertions.db"
        run_cli(
            "run",
            "--workbook",
            WORKBOOK,
            "--platform",
            "redcap",
            "--crf",
            str(INSTRUMENT),
            "--work-dir",
            str(tmp_path),
            "--database",
            str(database),
        )
        code, output = run_cli(
            "queue", "--workbook", WORKBOOK, "--database", str(database), "--json"
        )
        assert code == EXIT_OK
        payload = json.loads(output)
        assert payload["queue"]["total"] == 154
        assert payload["needs_rereview"] == []


class TestEvaluate:
    def test_it_reports_per_stage_without_gold_data(self, tmp_path) -> None:
        code, output = run_cli(
            "evaluate",
            "--workbook",
            WORKBOOK,
            "--platform",
            "redcap",
            "--crf",
            str(INSTRUMENT),
            "--work-dir",
            str(tmp_path),
        )
        assert code == EXIT_OK
        assert "GOLD DATA: NONE" in output
        assert "[import]" in output
        assert "[semantic_dimensions]" in output

    def test_it_computes_no_accuracy_without_gold_data(self, tmp_path) -> None:
        """The standing rule: where gold data are not available, generate no results."""
        code, output = run_cli(
            "evaluate",
            "--workbook",
            WORKBOOK,
            "--platform",
            "redcap",
            "--crf",
            str(INSTRUMENT),
            "--work-dir",
            str(tmp_path),
        )
        assert code == EXIT_OK
        correctness = [line for line in output.splitlines() if "    " in line and "/" in line]
        scored = [
            line
            for line in correctness
            if any(k in line for k in ("accuracy:", "macro_f1:", "recall_at", "agreement:"))
            and "not evaluable" not in line
        ]
        assert scored == []

    def test_json_output_is_written_when_asked(self, tmp_path) -> None:
        target = tmp_path / "report.json"
        code, _ = run_cli(
            "evaluate",
            "--workbook",
            WORKBOOK,
            "--platform",
            "redcap",
            "--crf",
            str(INSTRUMENT),
            "--work-dir",
            str(tmp_path),
            "--output",
            str(target),
        )
        assert code == EXIT_OK
        payload = json.loads(target.read_text(encoding="utf-8"))
        assert payload["gold_availability"] == "absent"
        assert len(payload["stages"]) == 9

    def test_rq1_reports_sensitivity_not_performance(self, tmp_path) -> None:
        code, output = run_cli(
            "evaluate",
            "--workbook",
            WORKBOOK,
            "--platform",
            "redcap",
            "--crf",
            str(INSTRUMENT),
            "--work-dir",
            str(tmp_path),
            "--rq1",
        )
        assert code == EXIT_OK
        assert "[RQ1: input-representation modes]" in output
        assert "not an improvement" in output
        assert "rq1/recall_at_5: not evaluable" in output

    def test_a_gold_file_is_read_and_partitioned(self, tmp_path) -> None:
        code, output = run_cli(
            "evaluate",
            "--workbook",
            WORKBOOK,
            "--platform",
            "redcap",
            "--crf",
            str(INSTRUMENT),
            "--work-dir",
            str(tmp_path),
            "--gold",
            str(SYNTHETIC_GOLD),
        )
        assert code == EXIT_OK
        assert "GOLD DATA:" in output
        assert "GOLD DATA: NONE" not in output
        assert "[partitions]" in output


def _queue_total(database: Path) -> int:
    _, output = run_cli("queue", "--workbook", WORKBOOK, "--database", str(database), "--json")
    total: int = json.loads(output)["queue"]["total"]
    return total
