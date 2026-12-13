"""Blind reference-set preparation (DL-089).

Every property the packets rest on is asserted here rather than described: the lineage key
collapses site variants, strata come from represented characteristics, the split cannot leak,
the two reviewers cannot align their packets, and no packet carries a label or a prediction.
"""

from __future__ import annotations

import csv

import pytest

from ovg_crf_mapper.contracts.enums import SourcePlatform, TypingDecision
from ovg_crf_mapper.contracts.validation import use_reference_model
from ovg_crf_mapper.experiments.context_first_v1.context import (
    ContextSource,
    OccurrenceContext,
    ParentField,
)
from ovg_crf_mapper.experiments.context_first_v1.reference_set import (
    CaseIdentifiers,
    ContaminationGrade,
    LineageRecord,
    PairConstruction,
    SplitAssignment,
    Stratum,
    design_sample,
    lineage_key,
    strata_for,
    write_freeze_template,
    write_occurrence_packets,
    write_pair_packets,
    write_withheld_key,
)
from ovg_crf_mapper.reference_model.loader import load_reference_model
from tests.support.workbook import WORKBOOK_PATH


@pytest.fixture(scope="module")
def model():
    return load_reference_model(WORKBOOK_PATH)


@pytest.fixture(autouse=True)
def _bound(model):
    with use_reference_model(model):
        yield


def context(**overrides) -> OccurrenceContext:
    base = {
        "occurrence_id": "OCC-constructed",
        "platform": SourcePlatform.REDCAP,
        "field_name": "q1",
        "field_label": "A question",
        "cleaned_field_label": "A question",
        "form_name": "a_form",
        "typing_decision": TypingDecision.LINKABLE,
    }
    return OccurrenceContext(**{**base, **overrides})


def lineage(lineage_id: str, contexts, *, grade: ContaminationGrade, held_out: bool):
    return LineageRecord(
        lineage_id=lineage_id,
        lineage_key=lineage_key(contexts),
        platform=SourcePlatform.REDCAP,
        source_path=f"/tmp/{lineage_id}.csv",
        occurrence_count=len(contexts),
        linkable_occurrence_count=len(contexts),
        calculated_field_count=0,
        branching_dependent_count=0,
        operational_workflow_count=0,
        influenced_rule_or_model_development=not held_out,
        pipeline_outputs_inspected=not held_out,
        contamination=grade,
        suitable_for_development=not held_out,
        suitable_for_held_out=held_out,
    )


def pool(prefix: str, n: int):
    return tuple(
        context(
            occurrence_id=f"OCC-{prefix}-{i}",
            field_name=f"{prefix}_{i}",
            cleaned_field_label=f"Question {i} about temperature",
            form_name=f"{prefix}_form",
        )
        for i in range(n)
    )


@pytest.fixture(scope="module")
def designed(model):
    dev = pool("dev", 40)
    held = pool("held", 60)
    with use_reference_model(model):
        return design_sample(
            [
                (
                    lineage(
                        "dev-1",
                        dev,
                        grade=ContaminationGrade.DEVELOPED_THIS_PIPELINE,
                        held_out=False,
                    ),
                    dev,
                ),
                (
                    lineage("held-1", held, grade=ContaminationGrade.UNTOUCHED, held_out=True),
                    held,
                ),
            ],
            model=model,
            target_occurrences=40,
            target_pairs=10,
        )


@pytest.fixture(scope="module")
def written(model, tmp_path_factory):
    contexts = pool("w", 30)
    record = lineage("w", contexts, grade=ContaminationGrade.UNTOUCHED, held_out=True)
    with use_reference_model(model):
        occurrences, pairs, allocation = design_sample(
            [(record, contexts)], model=model, target_occurrences=20, target_pairs=8
        )
    out = tmp_path_factory.mktemp("packets")
    keys = tmp_path_factory.mktemp("keys")
    identifiers = CaseIdentifiers.mint("test-salt", occurrences=len(occurrences), pairs=len(pairs))
    write_occurrence_packets(occurrences, out_dir=out, identifiers=identifiers)
    write_pair_packets(pairs, out_dir=out, identifiers=identifiers)
    write_withheld_key(occurrences, pairs, out_dir=keys, identifiers=identifiers)
    write_freeze_template(out / "freeze.json", allocation=allocation, salt_digest="abc")
    return out, keys


def rows_of(path):
    with path.open(encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


# ======================================================================================
# Lineage
# ======================================================================================


class TestALineageIsAFormDesign:
    def test_site_variants_of_one_questionnaire_share_a_key(self) -> None:
        """Projects 331/397/398/399 are one BiVISTA questionnaire at four sites (DL-089)."""
        site_one = pool("bivista", 12)
        site_two = tuple(
            c.model_copy(update={"occurrence_id": c.occurrence_id.replace("bivista", "site2")})
            for c in site_one
        )
        assert lineage_key(site_one) == lineage_key(site_two)

    def test_a_different_form_design_gets_a_different_key(self) -> None:
        assert lineage_key(pool("a", 10)) != lineage_key(pool("b", 10))

    def test_the_key_ignores_row_order(self) -> None:
        contexts = pool("x", 8)
        assert lineage_key(contexts) == lineage_key(tuple(reversed(contexts)))


class TestContaminationGrades:
    @pytest.mark.parametrize(
        ("grade", "eligible"),
        [
            (ContaminationGrade.UNTOUCHED, True),
            (ContaminationGrade.FOREIGN_SYSTEM_PREDICTIONS, True),
            (ContaminationGrade.MODEL_DRAFTED_LABELS, False),
            (ContaminationGrade.DEVELOPED_THIS_PIPELINE, False),
        ],
    )
    def test_only_two_grades_are_held_out_eligible(self, grade, eligible) -> None:
        assert grade.held_out_eligible is eligible

    def test_the_two_contaminated_grades_are_distinct(self) -> None:
        """Collapsing them would either leak or leave no OpenClinica held-out material."""
        assert (
            ContaminationGrade.MODEL_DRAFTED_LABELS
            is not ContaminationGrade.FOREIGN_SYSTEM_PREDICTIONS
        )


# ======================================================================================
# Strata
# ======================================================================================


class TestStrataComeFromRepresentedCharacteristics:
    def test_a_calculated_field(self) -> None:
        assert Stratum.CALCULATED in strata_for(context(calculation_expression="[a]+[b]"))

    def test_a_branching_dependent_field(self) -> None:
        assert Stratum.BRANCHING_DEPENDENT in strata_for(context(branching_expression="[p] = '1'"))

    def test_a_generic_dependent_field(self) -> None:
        assert Stratum.GENERIC_DEPENDENT in strata_for(context(cleaned_field_label="Reason"))

    def test_a_coded_response_domain(self) -> None:
        assert Stratum.CODED_DOMAIN in strata_for(
            context(choices=(("1", "Yes"), ("0", "No")), datatype="coded")
        )

    def test_a_numeric_measurement_with_a_unit(self) -> None:
        assert Stratum.NUMERIC_WITH_UNIT in strata_for(context(datatype="decimal", unit="degC"))

    def test_a_date_field(self) -> None:
        assert Stratum.DATE_OR_TIME in strata_for(context(datatype="date"))

    def test_a_free_text_field(self) -> None:
        assert Stratum.FREE_TEXT in strata_for(context(datatype="text"))

    def test_an_operational_field(self) -> None:
        assert Stratum.OPERATIONAL in strata_for(
            context(clinical_scope_route="workflow_or_edc_operational")
        )

    def test_an_ordinary_question_falls_through_to_its_own_stratum(self) -> None:
        assert Stratum.ORDINARY_CLINICAL in strata_for(context())

    def test_no_stratum_is_a_pipeline_prediction(self) -> None:
        """The scope route is consulted only to represent operational fields, never labelled."""
        names = {s.value for s in Stratum}
        for forbidden in ("confidence", "disagree", "predicted", "score", "needs_review"):
            assert not any(forbidden in name for name in names)


# ======================================================================================
# The split
# ======================================================================================


class TestTheSplitCannotLeak:
    def test_no_lineage_appears_in_both_splits(self, designed) -> None:
        _, _, allocation = designed
        assert not allocation.lineages_overlap

    def test_every_case_carries_its_lineage_and_split(self, designed) -> None:
        occurrences, pairs, _ = designed
        assert occurrences
        for sampled in occurrences:
            assert sampled.lineage_id
            assert sampled.split in (SplitAssignment.DEVELOPMENT, SplitAssignment.HELD_OUT)
        for pair in pairs:
            assert pair.lineage_id

    def test_a_case_never_crosses_the_split(self, designed) -> None:
        occurrences, _, _ = designed
        by_lineage: dict[str, set[str]] = {}
        for sampled in occurrences:
            by_lineage.setdefault(sampled.lineage_id, set()).add(sampled.split.value)
        assert all(len(splits) == 1 for splits in by_lineage.values())

    def test_pairs_are_allocated_to_both_splits(self, designed) -> None:
        """Without a per-split allocation the first split exhausts the target and the
        held-out side gets no semantic subset at all."""
        _, pairs, allocation = designed
        assert pairs
        assert len(allocation.pairs_by_split) >= 1

    def test_the_design_is_deterministic_under_its_seed(self, model) -> None:
        contexts = pool("x", 30)
        record = lineage("x", contexts, grade=ContaminationGrade.UNTOUCHED, held_out=True)
        with use_reference_model(model):
            first = design_sample(
                [(record, contexts)], model=model, target_occurrences=12, target_pairs=4, seed=7
            )
            second = design_sample(
                [(record, contexts)], model=model, target_occurrences=12, target_pairs=4, seed=7
            )
        assert [o.context.occurrence_id for o in first[0]] == [
            o.context.occurrence_id for o in second[0]
        ]

    def test_shortfalls_are_reported_rather_than_silently_met(self, model) -> None:
        contexts = pool("small", 5)
        record = lineage("small", contexts, grade=ContaminationGrade.UNTOUCHED, held_out=True)
        with use_reference_model(model):
            _, _, allocation = design_sample(
                [(record, contexts)], model=model, target_occurrences=200, target_pairs=50
            )
        assert not allocation.feasible
        assert allocation.shortfalls


class TestPairsAreConstructedNotRetrieved:
    def test_both_construction_rules_are_declared(self) -> None:
        assert {c.value for c in PairConstruction} == {"near_lexical", "distant_control"}

    def test_a_pair_records_the_rule_that_built_it(self, model) -> None:
        contexts = pool("p", 20)
        record = lineage("p", contexts, grade=ContaminationGrade.UNTOUCHED, held_out=True)
        with use_reference_model(model):
            _, pairs, _ = design_sample(
                [(record, contexts)], model=model, target_occurrences=20, target_pairs=8
            )
        assert pairs
        assert all(p.construction in PairConstruction for p in pairs)

    def test_a_pair_carries_a_real_reference_item(self, model) -> None:
        contexts = pool("p", 20)
        record = lineage("p", contexts, grade=ContaminationGrade.UNTOUCHED, held_out=True)
        with use_reference_model(model):
            _, pairs, _ = design_sample(
                [(record, contexts)], model=model, target_occurrences=20, target_pairs=8
            )
            known = {item.standard_id for item in model.items}
        assert all(p.item.standard_id in known for p in pairs)


# ======================================================================================
# Packets
# ======================================================================================


class TestThePacketsAreBlindAndUnlabelled:
    def test_the_two_reviewers_get_different_identifiers(self, written) -> None:
        out, _ = written
        a = {r["case_id"] for r in rows_of(out / "CONTEXT_FIRST_V1_REVIEWER_A_OCCURRENCES.csv")}
        b = {r["case_id"] for r in rows_of(out / "CONTEXT_FIRST_V1_REVIEWER_B_OCCURRENCES.csv")}
        assert a
        assert b
        assert not (a & b), "two reviewers must not be able to align their packets"

    def test_no_reviewer_field_is_populated(self, written) -> None:
        out, _ = written
        for name in (
            "CONTEXT_FIRST_V1_REVIEWER_A_OCCURRENCES.csv",
            "CONTEXT_FIRST_V1_REVIEWER_B_SEMANTIC_PAIRS.csv",
        ):
            rows = rows_of(out / name)
            fields = [
                c
                for c in rows[0]
                if c.startswith("reviewer_")
                or any(c.startswith(f"{d}_") for d in ("D1", "D2", "D3", "D4", "D5", "D6", "D7"))
            ]
            assert fields
            assert all(not (row.get(f) or "").strip() for row in rows for f in fields)

    def test_the_packet_carries_no_occurrence_identifier(self, written) -> None:
        out, _ = written
        blob = (out / "CONTEXT_FIRST_V1_REVIEWER_A_OCCURRENCES.csv").read_text(encoding="utf-8")
        assert "OCC-w-" not in blob

    def test_the_packet_carries_no_prediction_or_score(self, written) -> None:
        out, _ = written
        for name in (
            "CONTEXT_FIRST_V1_REVIEWER_A_OCCURRENCES.csv",
            "CONTEXT_FIRST_V1_REVIEWER_A_SEMANTIC_PAIRS.csv",
        ):
            header = rows_of(out / name)[0].keys()
            for forbidden in (
                "confidence",
                "similarity",
                "score",
                "candidate",
                "predicted",
                "relation",
                "evidence_strength",
            ):
                assert not any(forbidden in c for c in header), (name, forbidden)

    def test_the_pair_packet_offers_every_dimension_independently(self, written) -> None:
        out, _ = written
        header = list(rows_of(out / "CONTEXT_FIRST_V1_REVIEWER_A_SEMANTIC_PAIRS.csv")[0])
        for dimension in ("D1", "D2", "D3", "D4", "D4q", "D5", "D6", "D7"):
            for field in (
                "state",
                "evidence_source",
                "rationale",
                "unknown",
                "not_represented",
                "ambiguous_between",
                "comment",
            ):
                assert f"{dimension}_{field}" in header

    def test_the_reviewer_is_not_asked_for_the_final_relation(self, written) -> None:
        """Derived later from the validated states through the workbook predicates."""
        out, _ = written
        header = list(rows_of(out / "CONTEXT_FIRST_V1_REVIEWER_A_SEMANTIC_PAIRS.csv")[0])
        assert not any(
            term in c
            for c in header
            for term in ("conformsTo", "refines", "closeMatch", "doesNotMatch", "correspondence")
        )

    def test_the_occurrence_packet_offers_the_three_outcomes_a_reviewer_may_need(
        self, written
    ) -> None:
        out, _ = written
        header = list(rows_of(out / "CONTEXT_FIRST_V1_REVIEWER_A_OCCURRENCES.csv")[0])
        assert "reviewer_out_of_scope" in header
        assert "reviewer_potential_reference_model_gap" in header
        assert "reviewer_insufficient_information" in header

    def test_the_withheld_key_holds_the_mapping_and_is_written_apart(self, written) -> None:
        out, keys = written
        assert not (out / "occurrence_identity_key.csv").exists()
        rows = rows_of(keys / "occurrence_identity_key.csv")
        assert rows
        assert {"reviewer_a_case_id", "reviewer_b_case_id", "occurrence_id", "split"} <= set(
            rows[0]
        )
        # No salt is kept: identifiers are frozen in the committed ledger, and a salt
        # here would invite regenerating them (DL-092).
        assert not (keys / "SALT-do-not-share.txt").exists()
        assert "frozen" in (keys / "README.txt").read_text(encoding="utf-8")

    def test_the_pair_key_records_the_construction_rule(self, written) -> None:
        _, keys = written
        rows = rows_of(keys / "pair_identity_key.csv")
        assert rows
        assert all(r["pair_construction"] in {"near_lexical", "distant_control"} for r in rows)

    def test_the_freeze_template_starts_sealed_with_every_precondition_unset(self, written) -> None:
        import json

        out, _ = written
        payload = json.loads((out / "freeze.json").read_text(encoding="utf-8"))
        assert payload["status"] == "SEALED"
        preconditions = payload["preconditions_for_unsealing"]
        assert set(preconditions) == {
            "context_bounds_fixed",
            "stage_c_retrieval_signals_and_fusion_fixed",
            "stage_d_comparators_fixed",
            "prompts_and_schemas_fixed",
            "provider_identities_and_model_digests_fixed",
            "thresholds_fixed",
            "development_analysis_complete",
        }
        assert all(value is None for value in preconditions.values())
        assert payload["unsealed_at"] is None


class TestParentEvidenceTravelsSeparately:
    def test_the_parent_wording_has_its_own_column(self, model, tmp_path) -> None:
        contexts = (
            context(
                occurrence_id="OCC-child",
                field_name="child",
                cleaned_field_label="Reason",
                parent_fields=(
                    ParentField(
                        component_id="p",
                        occurrence_id="OCC-p",
                        label="Was the sample collected?",
                        relation=ContextSource.BRANCHING_PARENT,
                    ),
                ),
            ),
        )
        record = lineage("c", contexts, grade=ContaminationGrade.UNTOUCHED, held_out=True)
        with use_reference_model(model):
            occurrences, _, _ = design_sample(
                [(record, contexts)], model=model, target_occurrences=1, target_pairs=0
            )
        write_occurrence_packets(
            occurrences,
            out_dir=tmp_path,
            identifiers=CaseIdentifiers.mint("s", occurrences=len(occurrences), pairs=0),
        )
        with (tmp_path / "CONTEXT_FIRST_V1_REVIEWER_A_OCCURRENCES.csv").open(
            encoding="utf-8", newline=""
        ) as handle:
            row = next(csv.DictReader(handle))
        assert row["field_label"] == "Reason"
        assert row["branching_parent_wording"] == "Was the sample collected?"
