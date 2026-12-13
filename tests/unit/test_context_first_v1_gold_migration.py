"""The development gold migration changes representation and nothing else (DL-094).

The migration's whole claim is that no human judgement moved. These tests are that claim,
checked by reading the completed human workbooks and the canonical artefacts side by side --
not against fixtures. A migration that is correct in principle and wrong in the file it produced
has still destroyed the data.
"""

from __future__ import annotations

import csv
import hashlib
import json
import warnings
from pathlib import Path

import pytest
from openpyxl import load_workbook

from ovg_crf_mapper.contracts.validation import use_reference_model
from ovg_crf_mapper.experiments.context_first_v1.classification import VocabularyGapDeclaration
from ovg_crf_mapper.experiments.context_first_v1.gold_migration import (
    CanonicalOccurrenceGold,
    GoldMigrationAudit,
    GoldProvenance,
    ReviewerFirstPass,
    migrate_occurrence_gold,
    migrate_semantic_gold,
)
from ovg_crf_mapper.experiments.context_first_v1.terminology import (
    ClassificationAxis,
    ClassificationDecisionBasis,
    SecondaryDomainDecisionBasis,
    VocabularyGapOrigin,
)
from ovg_crf_mapper.reference_model.loader import load_reference_model
from tests.support.workbook import WORKBOOK_PATH

ROOT = Path(__file__).resolve().parents[2]
FIRST_PASS = ROOT / "data" / "gold" / "first_pass_v1_0"
CANONICAL = ROOT / "data" / "gold" / "canonical_v1_2"

GOLD_WORKBOOK = FIRST_PASS / "CONTEXT_FIRST_V1_DEVELOPMENT_GOLD_PROVISIONAL_v1_0.xlsx"
REVIEWER_A = FIRST_PASS / "REVIEWER_A_COMPLETED.xlsx"
REVIEWER_B = FIRST_PASS / "REVIEWER_B_COMPLETED.xlsx"
OCCURRENCE_CANONICAL = CANONICAL / "CONTEXT_FIRST_V1_DEVELOPMENT_OCCURRENCE_GOLD_v1_2.csv"
SEMANTIC_CANONICAL = CANONICAL / "CONTEXT_FIRST_V1_DEVELOPMENT_SEMANTIC_GOLD_v1_2.csv"
CHECKSUMS = CANONICAL / "CONTEXT_FIRST_V1_GOLD_MIGRATION_CHECKSUMS.json"
LEDGER = ROOT / "docs" / "experiments" / "CONTEXT_FIRST_V1_CASE_ID_LEDGER.csv"

#: gold label column, canonical field, gold basis column, gold provenance column
AXES = (
    ("Role", "procedural_role", "Role_Basis", "Role_Provenance"),
    ("Domain_Primary", "standards_domain", "Domain_Basis", "Domain_Provenance"),
    ("Intent", "semantic_intent", "Intent_Basis", "Intent_Provenance"),
)


def sheet_rows(path: Path, sheet: str, header_row: int = 1) -> list[dict[str, str]]:
    with warnings.catch_warnings():
        # The reviewer workbooks carry dropdown data validation, which openpyxl warns it will
        # drop. It drops it from its in-memory copy only -- these files are opened read-only and
        # never written -- so the warning is about something that cannot happen here.
        warnings.filterwarnings(
            "ignore", message=".*extension is not supported.*", category=UserWarning
        )
        book = load_workbook(path, read_only=True, data_only=True)
        raw = list(book[sheet].iter_rows(values_only=True))
        book.close()
    header = [str(c).strip() if c is not None else "" for c in raw[header_row - 1]]
    rows = []
    for line in raw[header_row:]:
        record = {
            key: ("" if value is None else str(value).strip())
            for key, value in zip(header, line, strict=False)
            if key
        }
        if any(record.values()):
            rows.append(record)
    return rows


def rows_of(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8-sig", newline="") as handle:
        return [dict(row) for row in csv.DictReader(handle)]


@pytest.fixture(scope="module")
def model():
    return load_reference_model(WORKBOOK_PATH)


@pytest.fixture(autouse=True)
def _bound(model):
    with use_reference_model(model):
        yield


@pytest.fixture(scope="module")
def gold_occurrences():
    return sheet_rows(GOLD_WORKBOOK, "Occurrence_Gold")


@pytest.fixture(scope="module")
def gold_pairs():
    return sheet_rows(GOLD_WORKBOOK, "Semantic_Gold")


@pytest.fixture(scope="module")
def canonical_occurrences():
    return rows_of(OCCURRENCE_CANONICAL)


@pytest.fixture(scope="module")
def canonical_pairs():
    return rows_of(SEMANTIC_CANONICAL)


@pytest.fixture(scope="module")
def first_passes():
    """Both completed first passes, joined to a case number through the frozen ledger."""
    with LEDGER.open(encoding="utf-8-sig", newline="") as handle:
        ledger = {
            int(r["case_number"]): (r["reviewer_a_case_id"], r["reviewer_b_case_id"])
            for r in csv.DictReader(handle)
            if r["case_kind"] == "occurrence"
        }
    a = {r["Case_ID"]: r for r in sheet_rows(REVIEWER_A, "Occurrence_Review", 2)}
    b = {r["Case_ID"]: r for r in sheet_rows(REVIEWER_B, "Occurrence_Review", 2)}
    return {n: (a.get(ai), b.get(bi)) for n, (ai, bi) in ledger.items()}


def gold_row(**overrides):
    base = {
        "Case_Number": "1",
        "Field_Name": "sc_temp",
        "Role": "screening",
        "Role_Basis": "assigned",
        "Role_Provenance": "agreement",
        "Role_Rationale": "the form names it",
        "Domain_Primary": "VS",
        "Domain_Basis": "assigned",
        "Domain_Provenance": "agreement",
        "Domain_Rationale": "",
        "Domain_Secondary": "none",
        "Domain_Secondary_Provenance": "agreement",
        "Intent": "safety_monitoring",
        "Intent_Basis": "assigned",
        "Intent_Provenance": "agreement",
        "Intent_Rationale": "",
        "Reference_Decision": "out_of_scope",
        "Reference_Item_ID": "",
        "Reference_Provenance": "agreement",
    }
    return {**base, **overrides}


#: axis -> (label column, basis column, ambiguity column) as named in a reviewer workbook.
REVIEWER_COLUMNS = {
    "procedural_role": ("Role", "Role_Decision_Basis", "Role_Ambiguous_Between"),
    "standards_domain": ("Domain_Primary", "Domain_Decision_Basis", "Domain_Ambiguous_Between"),
    "semantic_intent": ("Intent", "Intent_Decision_Basis", "Intent_Ambiguous_Between"),
}


def _split(raw):
    return [
        p.strip() for p in (raw or "").replace("|", ";").replace(",", ";").split(";") if p.strip()
    ]


def reviewer(name, **values):
    """A constructed first pass carrying every column a real one would."""
    base = {
        "Role": "",
        "Role_Decision_Basis": "",
        "Role_Ambiguous_Between": "",
        "Role_Evidence_Source": "form_name",
        "Domain_Primary": "VS",
        "Domain_Decision_Basis": "assigned",
        "Domain_Ambiguous_Between": "",
        "Domain_Evidence_Source": "question_label",
        "Intent": "safety_monitoring",
        "Intent_Decision_Basis": "assigned",
        "Intent_Ambiguous_Between": "",
        "Intent_Evidence_Source": "form_name",
    }
    return ReviewerFirstPass(reviewer_id=name, case_id=f"{name}-1", values={**base, **values})


def migrate_one(row, model, first_passes=None):
    records, _ = migrate_occurrence_gold(
        [row], model=model, source_path="test", source_sha256="0" * 64, first_passes=first_passes
    )
    return records[0]


# ======================================================================================
# No human judgement changed
# ======================================================================================


class TestNoHumanJudgementChanged:
    def test_every_governed_label_survives_verbatim_row_for_row(
        self, gold_occurrences, canonical_occurrences
    ) -> None:
        """`unknown` is the only value that moves, and it moves to null, not to a label."""
        assert len(canonical_occurrences) == len(gold_occurrences) == 140
        for before, after in zip(gold_occurrences, canonical_occurrences, strict=True):
            for gold_column, canonical_field, _, _ in AXES:
                recorded = (before[gold_column] or "").strip()
                written = (after[canonical_field] or "").strip()
                expected = "" if recorded.casefold() in {"", "unknown"} else recorded
                assert written == expected, (
                    f"case {before['Case_Number']}: {gold_column}={recorded!r} became "
                    f"{canonical_field}={written!r}"
                )

    def test_no_label_was_invented_or_lost(self, gold_occurrences, canonical_occurrences) -> None:
        for gold_column, canonical_field, _, _ in AXES:
            before = sorted(
                r[gold_column].strip()
                for r in gold_occurrences
                if r[gold_column].strip() and r[gold_column].strip().casefold() != "unknown"
            )
            after = sorted(
                r[canonical_field].strip() for r in canonical_occurrences if r[canonical_field]
            )
            assert before == after, f"{gold_column} -> {canonical_field}"

    def test_every_decision_basis_survives_verbatim(
        self, gold_occurrences, canonical_occurrences
    ) -> None:
        for before, after in zip(gold_occurrences, canonical_occurrences, strict=True):
            for _, canonical_field, basis_column, _ in AXES:
                assert after[f"{canonical_field}_decision_basis"] == before[basis_column].strip()

    def test_every_provenance_survives_verbatim(
        self, gold_occurrences, canonical_occurrences
    ) -> None:
        words = {"agreement": "reviewer_agreement", "adjudicated": "adjudication"}
        for before, after in zip(gold_occurrences, canonical_occurrences, strict=True):
            for _, canonical_field, _, provenance_column in AXES:
                assert after[f"{canonical_field}_provenance"] == words[before[provenance_column]]

    def test_every_adjudicated_dimension_state_survives_verbatim(
        self, gold_pairs, canonical_pairs
    ) -> None:
        columns = (
            ("D1_State", "d1_concept"),
            ("D2_State", "d2_subject"),
            ("D3_State", "d3_observation_mode"),
            ("D4_State", "d4_value_domain"),
            ("D4q_State", "d4q_decisive_mismatch"),
            ("D5_State", "d5_temporal"),
            ("D6_State", "d6_applicability"),
            ("D7_State", "d7_usage_context"),
        )
        for before, after in zip(gold_pairs, canonical_pairs, strict=True):
            for gold_column, canonical_field in columns:
                assert (before[gold_column] or "").strip() == (after[canonical_field] or "").strip()

    def test_the_dimension_state_unknown_is_retained_as_a_state(
        self, gold_pairs, canonical_pairs
    ) -> None:
        """`unknown` left the classification vocabulary; it never left the D1-D7 vocabulary."""
        recorded = sum(1 for r in gold_pairs if r["D2_State"] == "unknown")
        written = sum(1 for r in canonical_pairs if r["d2_subject"] == "unknown")
        assert recorded >= 1
        assert written == recorded

    def test_every_row_survives(self, gold_occurrences, gold_pairs) -> None:
        assert len(rows_of(OCCURRENCE_CANONICAL)) == len(gold_occurrences) == 140
        assert len(rows_of(SEMANTIC_CANONICAL)) == len(gold_pairs) == 50

    def test_the_audit_refuses_a_row_count_mismatch(self) -> None:
        with pytest.raises(ValueError, match="a judgement was lost"):
            GoldMigrationAudit(
                artefact="x",
                source_path="x",
                source_sha256="0" * 64,
                source_rows=10,
                canonical_rows=9,
            )

    def test_the_completed_human_workbooks_are_unmodified(self) -> None:
        """The strongest form of the claim: the inputs are byte-identical to what was read."""
        recorded = json.loads(CHECKSUMS.read_text(encoding="utf-8"))["sources"]
        assert len(recorded) == 3
        for path, digest in recorded.items():
            actual = hashlib.sha256((ROOT / path).read_bytes()).hexdigest()
            assert actual == digest, f"{path} has changed since the migration ran"

    def test_the_published_outputs_match_their_checksums(self) -> None:
        recorded = json.loads(CHECKSUMS.read_text(encoding="utf-8"))["outputs"]
        for name, digest in recorded.items():
            path = CANONICAL / name
            if not path.exists():
                path = ROOT / "docs" / "experiments" / name
            assert hashlib.sha256(path.read_bytes()).hexdigest() == digest, name

    def test_a_contradictory_record_is_refused_rather_than_resolved(self, model) -> None:
        """A label beside a non-assigned basis: only the human can say which they meant."""
        with pytest.raises(ValueError, match="contradicts itself"):
            migrate_one(gold_row(Role="screening", Role_Basis="vocabulary_gap"), model)


# ======================================================================================
# Provenance is checked against the first passes, never corrected from them
# ======================================================================================


class TestProvenanceComparesTheCompleteJudgement:
    """Agreement is equality of the whole judgement, not of the displayed value (DL-095).

    The pre-v1.2 instrument writes `unknown` for *every* non-assigned basis, so two reviewers
    who reached different findings render identically. A comparison that stops at the displayed
    value reports that disagreement as agreement.
    """

    def test_the_audit_reports_every_check_consistent(self) -> None:
        recorded = json.loads(CHECKSUMS.read_text(encoding="utf-8"))["audits"][0]
        assert recorded["provenance_checks_run"] == 420
        assert recorded["provenance_inconsistencies"] == []

    def test_every_agreement_row_matches_on_label_basis_and_ambiguity(
        self, gold_occurrences, first_passes
    ) -> None:
        """The claim `reviewer_agreement` makes, checked against the workbooks behind it."""
        checked = 0
        for row in gold_occurrences:
            a, b = first_passes[int(row["Case_Number"])]
            assert a is not None
            assert b is not None
            for canonical, provenance_column in (
                ("procedural_role", "Role_Provenance"),
                ("standards_domain", "Domain_Provenance"),
                ("semantic_intent", "Intent_Provenance"),
            ):
                if row[provenance_column] != "agreement":
                    continue
                label, basis, ambiguity = REVIEWER_COLUMNS[canonical]
                assert a[label].strip() == b[label].strip(), f"{row['Case_Number']} {canonical}"
                assert a[basis].strip() == b[basis].strip(), (
                    f"case {row['Case_Number']} {canonical}: recorded as agreement but the "
                    f"decision bases differ ({a[basis]!r} vs {b[basis]!r})"
                )
                if "ambiguous_between" in {a[basis].strip(), b[basis].strip()}:
                    assert set(_split(a[ambiguity])) == set(_split(b[ambiguity]))
                checked += 1
        assert checked == 365

    def test_every_adjudicated_row_really_has_two_differing_judgements(
        self, gold_occurrences, first_passes
    ) -> None:
        """The other half of the claim: adjudication means there was something to adjudicate."""
        checked = 0
        for row in gold_occurrences:
            a, b = first_passes[int(row["Case_Number"])]
            for canonical, provenance_column in (
                ("procedural_role", "Role_Provenance"),
                ("standards_domain", "Domain_Provenance"),
                ("semantic_intent", "Intent_Provenance"),
            ):
                if row[provenance_column] != "adjudicated":
                    continue
                label, basis, _ = REVIEWER_COLUMNS[canonical]
                differs = (
                    a[label].strip() != b[label].strip() or a[basis].strip() != b[basis].strip()
                )
                assert differs, f"case {row['Case_Number']} {canonical}"
                checked += 1
        assert checked == 55

    def test_case_105_is_a_basis_disagreement_not_an_inconsistency(
        self, first_passes, canonical_occurrences
    ) -> None:
        """Both reviewers displayed `unknown`; they meant different things by it."""
        a, b = first_passes[105]
        assert a["Role"].strip() == b["Role"].strip() == "unknown"
        assert a["Role_Decision_Basis"].strip() == "ambiguous_between"
        assert b["Role_Decision_Basis"].strip() == "vocabulary_gap"

        row = next(r for r in canonical_occurrences if r["case_number"] == "105")
        assert row["procedural_role"] == ""
        assert row["procedural_role_decision_basis"] == "ambiguous_between"
        assert row["procedural_role_provenance"] == "adjudication"

        recorded = json.loads(CHECKSUMS.read_text(encoding="utf-8"))["audits"][0]
        assert not any("105" in line for line in recorded["provenance_inconsistencies"])

    # -- the comparison itself, on constructed pairs ------------------------------------

    def test_the_same_display_value_with_different_bases_is_not_agreement(self, model) -> None:
        record = migrate_one(
            gold_row(Role="unknown", Role_Basis="ambiguous_between", Role_Provenance="agreement"),
            model,
            first_passes={
                1: (
                    reviewer("A", Role="unknown", Role_Decision_Basis="ambiguous_between"),
                    reviewer("B", Role="unknown", Role_Decision_Basis="vocabulary_gap"),
                )
            },
        )
        check = next(c for c in record.provenance_checks if c.axis == "procedural_role")
        assert check.reviewers_agreed_on_label is True
        assert check.reviewers_agreed_on_basis is False
        assert check.judgements_identical is False
        assert check.consistent is False  # recorded as agreement, but it was not

    def test_the_same_basis_with_different_ambiguity_sets_is_not_agreement(self, model) -> None:
        """Two reviewers stuck between different pairs of values have not agreed."""
        record = migrate_one(
            gold_row(Role="unknown", Role_Basis="ambiguous_between", Role_Provenance="agreement"),
            model,
            first_passes={
                1: (
                    reviewer(
                        "A",
                        Role="unknown",
                        Role_Decision_Basis="ambiguous_between",
                        Role_Ambiguous_Between="screening | enrolment",
                    ),
                    reviewer(
                        "B",
                        Role="unknown",
                        Role_Decision_Basis="ambiguous_between",
                        Role_Ambiguous_Between="screening | follow_up",
                    ),
                )
            },
        )
        check = next(c for c in record.provenance_checks if c.axis == "procedural_role")
        assert check.reviewers_agreed_on_basis is True
        assert check.reviewers_agreed_on_ambiguity_set is False
        assert check.consistent is False

    def test_a_complete_match_is_agreement(self, model) -> None:
        record = migrate_one(
            gold_row(),
            model,
            first_passes={
                1: (
                    reviewer("A", Role="screening", Role_Decision_Basis="assigned"),
                    reviewer("B", Role="screening", Role_Decision_Basis="assigned"),
                )
            },
        )
        check = next(c for c in record.provenance_checks if c.axis == "procedural_role")
        assert check.judgements_identical is True
        assert check.consistent is True

    def test_the_ambiguity_set_is_ignored_where_nobody_claimed_an_ambiguity(self, model) -> None:
        """A stray candidate list beside an `assigned` basis is not part of the judgement."""
        record = migrate_one(
            gold_row(),
            model,
            first_passes={
                1: (
                    reviewer(
                        "A",
                        Role="screening",
                        Role_Decision_Basis="assigned",
                        Role_Ambiguous_Between="left over",
                    ),
                    reviewer("B", Role="screening", Role_Decision_Basis="assigned"),
                )
            },
        )
        check = next(c for c in record.provenance_checks if c.axis == "procedural_role")
        assert check.reviewers_agreed_on_ambiguity_set is True
        assert check.consistent is True

    def test_a_reviewer_row_without_the_basis_column_is_refused(self, model) -> None:
        """Blank against blank would read as agreement; a reading error must not do that."""
        first = ReviewerFirstPass(reviewer_id="A", case_id="A-1", values={"Role": "screening"})
        second = ReviewerFirstPass(reviewer_id="B", case_id="B-1", values={"Role": "screening"})
        with pytest.raises(ValueError, match="no 'Role_Decision_Basis' column"):
            migrate_one(gold_row(), model, first_passes={1: (first, second)})

    # -- provenance is still never corrected from the first passes ----------------------

    def test_the_gold_value_matches_the_agreed_first_pass_value(
        self, gold_occurrences, first_passes
    ) -> None:
        """Agreement means the gold carries what both reviewers wrote, not a third value."""
        for row in gold_occurrences:
            a, _ = first_passes[int(row["Case_Number"])]
            for gold_column, _, _, provenance_column in AXES:
                if row[provenance_column] == "agreement":
                    assert row[gold_column].strip() == a[gold_column].strip()

    def test_both_reviewers_are_named_on_every_row(self, canonical_occurrences) -> None:
        for row in canonical_occurrences:
            assert row["reviewer_ids"].count(";") == 1, row["reviewer_ids"]

    def test_the_worked_example_rows_were_excluded_and_reported(self) -> None:
        recorded = json.loads(CHECKSUMS.read_text(encoding="utf-8"))["audits"][0]
        assert recorded["excluded_example_rows"] == 2


# ======================================================================================
# Per-axis counts
# ======================================================================================


class TestPerAxisSummary:
    """Reported per axis, because the three axes behaved nothing like each other."""

    def test_the_summary_matches_the_artefact(self, canonical_occurrences) -> None:
        summaries = {
            s["axis"]: s
            for s in json.loads(CHECKSUMS.read_text(encoding="utf-8"))["audits"][0][
                "axis_summaries"
            ]
        }
        for axis in ClassificationAxis:
            summary = summaries[axis.value]
            nulls = sum(1 for r in canonical_occurrences if not r[axis.value])
            assigned = sum(1 for r in canonical_occurrences if r[axis.value])
            assert summary["null_label"] == nulls
            assert summary["assigned"] == assigned
            assert summary["assigned"] + summary["null_label"] == 140

    def test_the_recorded_per_axis_counts(self) -> None:
        summaries = {
            s["axis"]: s
            for s in json.loads(CHECKSUMS.read_text(encoding="utf-8"))["audits"][0][
                "axis_summaries"
            ]
        }
        bases = {
            axis: dict(tuple(pair) for pair in summary["by_decision_basis"])
            for axis, summary in summaries.items()
        }

        assert summaries["procedural_role"]["null_label"] == 46
        assert bases["procedural_role"]["vocabulary_gap"] == 45
        assert bases["procedural_role"]["ambiguous_between"] == 1

        assert summaries["standards_domain"]["null_label"] == 2
        assert bases["standards_domain"]["vocabulary_gap"] == 1
        assert bases["standards_domain"]["insufficient_evidence"] == 1

        assert summaries["semantic_intent"]["null_label"] == 0

    def test_the_total_gap_declarations_across_axes(self, canonical_occurrences) -> None:
        summaries = json.loads(CHECKSUMS.read_text(encoding="utf-8"))["audits"][0]["axis_summaries"]
        total = sum(s["vocabulary_gap_declarations"] for s in summaries)
        assert total == 46
        assert total == sum(
            1
            for row in canonical_occurrences
            for axis in ClassificationAxis
            if row[f"{axis.value}_vocabulary_gap"]
        )


# ======================================================================================
# `unknown` becomes a null label with the recorded basis; gaps become declarations
# ======================================================================================


class TestUnknownAndVocabularyGaps:
    def test_unknown_becomes_a_null_label_keeping_its_basis(
        self, gold_occurrences, canonical_occurrences
    ) -> None:
        for before, after in zip(gold_occurrences, canonical_occurrences, strict=True):
            if before["Role"].strip().casefold() != "unknown":
                continue
            assert after["procedural_role"] == ""
            assert after["procedural_role_decision_basis"] == before["Role_Basis"].strip()
            assert after["procedural_role_decision_basis"] != "assigned"

    def test_no_axis_carries_a_decision_state_as_a_label(self, canonical_occurrences) -> None:
        for row in canonical_occurrences:
            for axis in ClassificationAxis:
                assert (row[axis.value] or "").strip().casefold() not in {
                    "unknown",
                    "needs_review",
                    "unclassified",
                }

    def test_every_recorded_vocabulary_gap_became_an_auditable_declaration(
        self, gold_occurrences, canonical_occurrences
    ) -> None:
        expected = sum(
            1
            for row in gold_occurrences
            for _, _, basis_column, _ in AXES
            if row[basis_column] == "vocabulary_gap"
        )
        found = 0
        for row in canonical_occurrences:
            for axis in ClassificationAxis:
                raw = row[f"{axis.value}_vocabulary_gap"]
                if not raw:
                    continue
                found += 1
                declaration = VocabularyGapDeclaration.model_validate_json(raw)
                assert declaration.origin is VocabularyGapOrigin.HUMAN_REVIEWER
                assert declaration.axis is axis
                assert declaration.declared_by
                assert declaration.evidence_fields
                assert declaration.rationale
        assert expected == 46
        assert found == expected

    def test_a_declaration_exists_for_exactly_the_gap_bases(self, canonical_occurrences) -> None:
        for row in canonical_occurrences:
            for axis in ClassificationAxis:
                has_gap = bool(row[f"{axis.value}_vocabulary_gap"])
                is_gap = row[f"{axis.value}_decision_basis"] == "vocabulary_gap"
                assert has_gap == is_gap

    def test_an_imported_human_gap_needs_no_rejected_values(self, canonical_occurrences) -> None:
        """DL-093: a reviewer establishes that nothing fits by reading the vocabulary."""
        raw = next(
            row["procedural_role_vocabulary_gap"]
            for row in canonical_occurrences
            if row["procedural_role_vocabulary_gap"]
        )
        assert VocabularyGapDeclaration.model_validate_json(raw).nearest_rejected_values == ()

    def test_a_gap_carries_the_reviewers_and_the_provenance_that_produced_it(
        self, canonical_occurrences
    ) -> None:
        raw = next(
            row["procedural_role_vocabulary_gap"]
            for row in canonical_occurrences
            if row["procedural_role_vocabulary_gap"]
        )
        declaration = VocabularyGapDeclaration.model_validate_json(raw)
        assert declaration.declared_by.startswith(("reviewer_agreement:", "adjudication:"))

    def test_the_contract_refuses_a_gap_basis_with_no_declaration(self) -> None:
        with pytest.raises(ValueError, match="requires a"):
            CanonicalOccurrenceGold(
                case_number=1,
                field_name="f",
                procedural_role=None,
                procedural_role_decision_basis=ClassificationDecisionBasis.VOCABULARY_GAP,
                procedural_role_provenance=GoldProvenance.REVIEWER_AGREEMENT,
                procedural_role_vocabulary_gap=None,
                standards_domain="VS",
                standards_domain_decision_basis=ClassificationDecisionBasis.ASSIGNED,
                standards_domain_provenance=GoldProvenance.REVIEWER_AGREEMENT,
                standards_domain_secondary=None,
                standards_domain_secondary_basis=SecondaryDomainDecisionBasis.NONE,
                standards_domain_secondary_provenance=GoldProvenance.REVIEWER_AGREEMENT,
                semantic_intent="safety_monitoring",
                semantic_intent_decision_basis=ClassificationDecisionBasis.ASSIGNED,
                semantic_intent_provenance=GoldProvenance.REVIEWER_AGREEMENT,
                reference_provenance=GoldProvenance.REVIEWER_AGREEMENT,
            )

    def test_ambiguous_between_carries_no_label(self, canonical_occurrences) -> None:
        rows = [
            r
            for r in canonical_occurrences
            if r["procedural_role_decision_basis"] == "ambiguous_between"
        ]
        assert rows
        for row in rows:
            assert row["procedural_role"] == ""


# ======================================================================================
# The secondary standards domain
# ======================================================================================


class TestSecondaryStandardsDomain:
    def test_an_explicit_none_becomes_null_with_basis_none(
        self, gold_occurrences, canonical_occurrences
    ) -> None:
        """The instrument writes the literal `none` to assert absence, so `none` it is."""
        pairs = list(zip(gold_occurrences, canonical_occurrences, strict=True))
        explicit = [(b, a) for b, a in pairs if b["Domain_Secondary"].casefold() == "none"]
        assert len(explicit) == 72
        for _, after in explicit:
            assert after["standards_domain_secondary"] == ""
            assert after["standards_domain_secondary_basis"] == "none"

    def test_a_recorded_second_domain_is_carried_and_assigned(
        self, gold_occurrences, canonical_occurrences
    ) -> None:
        pairs = list(zip(gold_occurrences, canonical_occurrences, strict=True))
        valued = [
            (b, a)
            for b, a in pairs
            if b["Domain_Secondary"] and b["Domain_Secondary"].casefold() != "none"
        ]
        assert len(valued) == 68
        for before, after in valued:
            assert after["standards_domain_secondary"] == before["Domain_Secondary"].strip()
            assert after["standards_domain_secondary_basis"] == "assigned"

    def test_an_empty_cell_asserts_nothing(self, model) -> None:
        record = migrate_one(gold_row(Domain_Secondary=""), model)
        assert record.standards_domain_secondary is None
        assert (
            record.standards_domain_secondary_basis
            is SecondaryDomainDecisionBasis.INSUFFICIENT_EVIDENCE
        )


# ======================================================================================
# ovg_module stays separate and comes only from a selected governed item
# ======================================================================================


class TestOvgModuleIsDerivedAndSeparate:
    def test_the_module_comes_from_the_selected_reference_item(
        self, canonical_occurrences, model
    ) -> None:
        checked = 0
        for row in canonical_occurrences:
            if not row["reference_item_id"]:
                assert row["ovg_module"] == ""
                continue
            item = model.item(row["reference_item_id"])
            assert item is not None
            assert row["ovg_module"] == item.module
            checked += 1
        assert checked == 82

    def test_the_module_is_never_the_standards_domain(self, canonical_occurrences) -> None:
        both = [r for r in canonical_occurrences if r["ovg_module"] and r["standards_domain"]]
        assert both
        assert all(r["ovg_module"] != r["standards_domain"] for r in both)

    def test_the_contract_refuses_a_module_with_no_item_to_read_it_from(self) -> None:
        with pytest.raises(ValueError, match="nothing to read it from"):
            CanonicalOccurrenceGold(
                case_number=1,
                field_name="f",
                procedural_role="screening",
                procedural_role_decision_basis=ClassificationDecisionBasis.ASSIGNED,
                procedural_role_provenance=GoldProvenance.REVIEWER_AGREEMENT,
                standards_domain="VS",
                standards_domain_decision_basis=ClassificationDecisionBasis.ASSIGNED,
                standards_domain_provenance=GoldProvenance.REVIEWER_AGREEMENT,
                standards_domain_secondary=None,
                standards_domain_secondary_basis=SecondaryDomainDecisionBasis.NONE,
                standards_domain_secondary_provenance=GoldProvenance.REVIEWER_AGREEMENT,
                semantic_intent="safety_monitoring",
                semantic_intent_decision_basis=ClassificationDecisionBasis.ASSIGNED,
                semantic_intent_provenance=GoldProvenance.REVIEWER_AGREEMENT,
                reference_item_id=None,
                ovg_module="ELG",
                reference_provenance=GoldProvenance.REVIEWER_AGREEMENT,
            )


# ======================================================================================
# The relation is derived, never copied
# ======================================================================================


class TestTheRelationIsDerived:
    def test_the_rederivation_reproduced_every_recorded_relation(self, canonical_pairs) -> None:
        assert len(canonical_pairs) == 50
        assert all(row["derivation_matches_recorded"] == "True" for row in canonical_pairs)

    def test_an_abstained_derivation_carries_no_relation(self, canonical_pairs) -> None:
        abstained = [r for r in canonical_pairs if r["derivation_status"] == "abstained"]
        assert len(abstained) == 6
        for row in abstained:
            assert row["derived_relation"] == ""
            assert row["derivation_decision_outcome"] == "abstain"
            assert row["recorded_relation"] == "abstain"

    def test_the_recorded_relation_is_not_an_input(self, model, gold_pairs) -> None:
        """The proof it is derived: corrupt the recorded value and watch it not matter."""

        def run(row):
            records, audit = migrate_semantic_gold(
                [row],
                model=model,
                source_path="test",
                source_sha256="0" * 64,
                state_policy_version=model.binding.framework_version,
            )
            return records[0], audit

        truthful, _ = run(dict(gold_pairs[0]))
        corrupted, audit = run({**gold_pairs[0], "Derived_Relation": "conformsTo"})
        assert corrupted.derived_relation == truthful.derived_relation
        assert corrupted.recorded_relation == "conformsTo"
        assert corrupted.derivation_matches_recorded is False
        assert any("disagreement" in note for note in audit.notes)

    def test_the_derivation_records_the_frozen_predicate_version(self, canonical_pairs) -> None:
        versions = {row["derivation_rule_version"] for row in canonical_pairs}
        assert len(versions) == 1
        assert versions != {""}


# ======================================================================================
# Canonical shape
# ======================================================================================


class TestCanonicalShape:
    def test_the_required_canonical_fields_are_all_present(self) -> None:
        required = {
            "procedural_role",
            "procedural_role_decision_basis",
            "standards_domain",
            "standards_domain_decision_basis",
            "standards_domain_secondary",
            "standards_domain_secondary_basis",
            "semantic_intent",
            "semantic_intent_decision_basis",
            "reference_decision",
            "reference_item_id",
            "ovg_module",
        }
        assert required <= set(rows_of(OCCURRENCE_CANONICAL)[0])
        assert required <= set(CanonicalOccurrenceGold.model_fields)

    def test_no_pre_v1_2_field_name_survives(self) -> None:
        columns = set(rows_of(OCCURRENCE_CANONICAL)[0])
        assert not columns & {"role", "domain", "domain_secondary", "intent", "module_code"}

    def test_a_reviewer_first_pass_is_carried_as_read_only_data(self) -> None:
        record = ReviewerFirstPass(reviewer_id="X", case_id="A-1", values={"Role": "screening"})
        assert record.get("Role") == "screening"
        assert record.get("Absent") == ""
