"""Stage 19: what enumerated label comparison may and may not establish.

Every test here is written against **constructed label sets**. None of them names a variable
from `instrument.csv`, and none asserts a state because the development reference says so: the
five cases that motivated DL-077 are represented in this file only as the shape "three source
categories, three reference categories, no shared spelling", which is a generic pattern and not
those five fields.

The five properties the correction has to hold:

* string-disjoint labels alone **never** imply `incompatible`;
* explicit governed disjointness **can still** imply `incompatible`;
* exact and canonical equivalence still works;
* governed semantic mappings still work;
* a missing semantic mapping produces `unknown`, and says what is missing.
"""

from __future__ import annotations

import pytest

from ovg_crf_mapper.pipeline.large_run import BATCHED_STAGES
from ovg_crf_mapper.provenance.scientific_policy import (
    STAGE_POLICY_SCOPE,
    scientific_policy_hash_for,
    scientific_policy_versions,
)
from ovg_crf_mapper.reference_model.loader import load_reference_model
from ovg_crf_mapper.semantic_comparison.d4_value_domains import (
    D4_VALUE_DOMAIN_VERSION,
    GovernedDisjointness,
    GovernedValueEvidence,
    GovernedValueMapping,
    build_governed_value_evidence,
    compare_value_sets,
    normalise_label,
)
from ovg_crf_mapper.semantic_comparison.states import Conclusion
from tests.support.workbook import WORKBOOK_PATH

NOTHING = GovernedValueEvidence()


@pytest.fixture(scope="module")
def model():
    return load_reference_model(WORKBOOK_PATH)


def compare(source, reference, *, governed=NOTHING, source_set="VS-SRC", reference_set="VS-REF"):
    return compare_value_sets(
        set(source),
        set(reference),
        source_value_set=source_set,
        reference_value_set=reference_set,
        governed=governed,
    )


def mapping(pairs, *, rule_id="TR-TEST", target="VS-REF", loss="no") -> GovernedValueEvidence:
    return GovernedValueEvidence(
        mappings=(
            GovernedValueMapping(
                rule_id=rule_id,
                target_value_set=target,
                pairs={normalise_label(k): normalise_label(v) for k, v in pairs.items()},
                information_loss=loss,
                rule_status="active",
            ),
        )
    )


def disjoint(*, rule_id="TR-TEST", source="VS-SRC", target="VS-REF") -> GovernedValueEvidence:
    return GovernedValueEvidence(
        disjointness=(
            GovernedDisjointness(
                rule_id=rule_id,
                source_value_set=source,
                target_value_set=target,
                reason="no deterministic conversion exists between these domains",
            ),
        )
    )


# ======================================================================================
# The correction
# ======================================================================================


class TestStringDisjointLabelsNeverImplyIncompatible:
    def test_two_sets_sharing_no_spelling_are_unknown(self) -> None:
        result = compare(["alpha", "beta"], ["gamma", "delta"])
        assert result.conclusion is Conclusion.UNKNOWN
        assert result.rule_id == "D4-VS06"

    def test_the_three_against_three_shape_is_unknown(self) -> None:
        """The generic shape behind DL-077, written without naming any source field.

        Three source categories and three reference categories sharing no spelling. Whether
        they denote the same three things is exactly what spelling cannot settle.
        """
        result = compare(
            [
                "examined - no abnormalities",
                "examined - minor findings",
                "examined - major findings",
            ],
            ["normal", "abnormal", "not done"],
        )
        assert result.conclusion is Conclusion.UNKNOWN
        assert result.conclusion is not Conclusion.INCOMPATIBLE

    def test_it_is_not_silently_turned_into_a_containment_relation_either(self) -> None:
        """Removing an unjustified `incompatible` must not install a different guess."""
        result = compare(["a1", "a2", "a3"], ["b1", "b2"])
        assert result.conclusion is Conclusion.UNKNOWN
        assert result.conclusion not in {
            Conclusion.SOURCE_MORE_GRANULAR,
            Conclusion.SOURCE_RESTRICTED,
            Conclusion.EQUIVALENT,
        }

    @pytest.mark.parametrize(
        ("source", "reference"),
        [
            (["one"], ["two"]),
            (["p", "q", "r", "s"], ["t"]),
            (["yes please", "no thanks"], ["affirmative", "negative"]),
        ],
    )
    def test_no_disjoint_pair_reaches_incompatible(self, source, reference) -> None:
        assert compare(source, reference).conclusion is not Conclusion.INCOMPATIBLE

    def test_a_partial_overlap_with_an_unmatched_residue_is_also_unknown(self) -> None:
        """The same inference in miniature: the residue is judged by spelling too (DL-078)."""
        result = compare(["yes", "no", "unknown"], ["yes", "no", "not done"])
        assert result.conclusion is Conclusion.UNKNOWN
        assert result.rule_id == "D4-VS07"
        assert result.exact_matches == ("no", "yes")

    def test_an_unresolved_comparison_records_no_mismatch_shape(self) -> None:
        """So D4q cannot be triggered by it: D4q runs only on `incompatible`, and additionally
        refuses to decide without a recorded shape."""
        assert compare(["a"], ["b"]).mismatch is None


class TestGovernedDisjointnessStillImpliesIncompatible:
    def test_a_declared_no_safe_transform_reaches_incompatible(self) -> None:
        result = compare(["a", "b"], ["c", "d"], governed=disjoint())
        assert result.conclusion is Conclusion.INCOMPATIBLE
        assert result.rule_id == "D4-VS05"
        assert result.governed_mappings_used == ("TR-TEST",)
        assert result.mismatch is not None

    def test_the_declaration_must_name_this_pair_of_domains(self) -> None:
        result = compare(["a"], ["b"], governed=disjoint(source="VS-OTHER"))
        assert result.conclusion is Conclusion.UNKNOWN

    def test_a_declaration_cannot_override_identical_labels(self) -> None:
        """Identity is settled by the labels themselves; a bridging rule is irrelevant to it."""
        result = compare(["a", "b"], ["a", "b"], governed=disjoint())
        assert result.conclusion is Conclusion.EQUIVALENT

    def test_incompatible_is_reachable_only_through_a_governed_declaration(self) -> None:
        """The property the correction turns on, asserted over a spread of shapes."""
        shapes = [
            (["a"], ["b"]),
            (["a", "b"], ["c", "d", "e"]),
            (["a", "b", "c"], ["a", "x", "y"]),
            (["a"], ["a", "b"]),
            (["a", "b"], ["a"]),
        ]
        for source, reference in shapes:
            assert compare(source, reference).conclusion is not Conclusion.INCOMPATIBLE
        assert compare(["a"], ["b"], governed=disjoint()).conclusion is Conclusion.INCOMPATIBLE


class TestExactAndCanonicalEquivalenceStillWorks:
    def test_identical_labels_are_equivalent(self) -> None:
        result = compare(["yes", "no"], ["yes", "no"])
        assert result.conclusion is Conclusion.EQUIVALENT
        assert result.rule_id == "D4-VS01"

    def test_case_and_whitespace_do_not_defeat_identity(self) -> None:
        result = compare([" Yes ", "NO"], ["yes", "no"])
        assert result.conclusion is Conclusion.EQUIVALENT

    def test_a_strict_subset_is_source_restricted(self) -> None:
        result = compare(["yes", "no"], ["yes", "no", "unknown"])
        assert result.conclusion is Conclusion.SOURCE_RESTRICTED
        assert result.rule_id == "D4-VS03"

    def test_a_strict_superset_is_source_more_granular(self) -> None:
        result = compare(["yes", "no", "unknown"], ["yes", "no"])
        assert result.conclusion is Conclusion.SOURCE_MORE_GRANULAR
        assert result.rule_id == "D4-VS04"

    def test_normalisation_does_not_go_further_than_case_and_whitespace(self) -> None:
        """Stemming or punctuation-stripping would start deciding that two differently
        written labels mean the same thing, which is the judgement this module refuses."""
        assert normalise_label("Not done") == "not done"
        assert normalise_label("not-done") != normalise_label("not done")


class TestGovernedMappingsStillWork:
    def test_a_mapping_that_makes_the_sets_identical_gives_equivalent(self) -> None:
        result = compare(["1", "0"], ["yes", "no"], governed=mapping({"1": "Yes", "0": "No"}))
        assert result.conclusion is Conclusion.EQUIVALENT
        assert result.rule_id == "D4-VS02"
        assert result.governed_mappings_used == ("TR-TEST",)
        assert result.mapped_labels == ("0", "1")

    def test_a_mapping_that_makes_the_source_a_subset_gives_source_restricted(self) -> None:
        result = compare(["1"], ["yes", "no"], governed=mapping({"1": "Yes", "0": "No"}))
        assert result.conclusion is Conclusion.SOURCE_RESTRICTED
        assert result.rule_id == "D4-VS02"

    def test_a_mapping_that_makes_the_source_a_superset_gives_more_granular(self) -> None:
        result = compare(["1", "0", "9"], ["yes", "no"], governed=mapping({"1": "Yes", "0": "No"}))
        assert result.conclusion is Conclusion.SOURCE_MORE_GRANULAR

    def test_a_mapping_for_another_value_set_is_not_applied(self) -> None:
        result = compare(
            ["1", "0"], ["yes", "no"], governed=mapping({"1": "Yes", "0": "No"}, target="VS-OTHER")
        )
        assert result.conclusion is Conclusion.UNKNOWN

    def test_a_mapping_that_does_not_resolve_the_sets_leaves_them_unknown(self) -> None:
        result = compare(["1", "7"], ["yes", "no"], governed=mapping({"1": "Yes"}))
        assert result.conclusion is Conclusion.UNKNOWN


class TestAMissingMappingIsReportedAsMissing:
    def test_the_comparison_names_what_it_lacked(self) -> None:
        result = compare(["alpha"], ["beta"])
        assert result.missing_semantic_mapping
        assert "alpha" in result.missing_semantic_mapping
        assert "beta" in result.missing_semantic_mapping
        assert result.missing_information

    def test_both_label_sets_are_preserved_whatever_the_outcome(self) -> None:
        for source, reference in ((["a"], ["b"]), (["a"], ["a"]), (["a"], ["a", "b"])):
            result = compare(source, reference)
            assert result.source_labels == tuple(sorted(source))
            assert result.reference_labels == tuple(sorted(reference))

    def test_the_comparator_version_travels_with_every_answer(self) -> None:
        assert compare(["a"], ["b"]).comparator_version == D4_VALUE_DOMAIN_VERSION
        assert compare(["a"], ["a"]).comparator_version == D4_VALUE_DOMAIN_VERSION

    def test_every_outcome_names_a_rule(self) -> None:
        for source, reference, governed in (
            (["a"], ["a"], NOTHING),
            (["a"], ["a", "b"], NOTHING),
            (["a", "b"], ["a"], NOTHING),
            (["a"], ["b"], NOTHING),
            (["a", "b"], ["a", "c"], NOTHING),
            (["a"], ["b"], disjoint()),
            (["1"], ["yes"], mapping({"1": "Yes"})),
        ):
            assert compare(source, reference, governed=governed).rule_id.startswith("D4-VS")


# ======================================================================================
# What the workbook actually publishes
# ======================================================================================


class TestGovernedEvidenceIsReadFromTheWorkbook:
    def test_mappings_are_read_only_where_a_rule_names_a_value_set_and_states_pairs(
        self, model
    ) -> None:
        evidence = build_governed_value_evidence(model)
        for entry in evidence.mappings:
            assert entry.pairs
            assert entry.target_value_set in {v.value_set_id for v in model.value_sets}
            assert entry.rule_status == "active"

    def test_a_rule_whose_status_is_not_active_is_not_used(self, model) -> None:
        """A rule whose boundary is not frozen is a candidate, not a governed answer."""
        unfrozen = {
            rule.rule_id
            for rule in model.transformation_rules
            if (rule.rule_status or "").strip().casefold() != "active"
        }
        assert unfrozen
        evidence = build_governed_value_evidence(model)
        used = {entry.rule_id for entry in evidence.mappings} | {
            entry.rule_id for entry in evidence.disjointness
        }
        assert not used & unfrozen

    def test_matching_is_by_exact_value_set_id_not_by_resemblance(self, model) -> None:
        """A rule is claimed for a value set only where the id literally appears in it."""
        evidence = build_governed_value_evidence(model)
        rules = {rule.rule_id: rule for rule in model.transformation_rules}
        for entry in evidence.mappings:
            target_text = (rules[entry.rule_id].target or "").casefold()
            assert entry.target_value_set.casefold() in target_text

    def test_this_workbook_publishes_no_governed_disjointness(self, model) -> None:
        """Recorded as a fact about the reference model, not as a property of the code.

        The `no_safe_transform` rules in 1.7-RC1 describe their domains in prose and name no
        value-set id, so the governed-disjointness route exists and does not fire here. If a
        later workbook names ids, this test is the thing that will notice.
        """
        assert build_governed_value_evidence(model).disjointness == ()


# ======================================================================================
# Stage-scoped batch invalidation
# ======================================================================================


class TestAPolicyChangeInvalidatesOnlyWhatDependsOnIt:
    """Correcting a comparator must not force a corpus to be re-imported and re-retrieved."""

    def test_every_policy_reading_is_in_some_stage_scope(self) -> None:
        """A reading in no scope would be a reading no batch is invalidated by."""
        readings = set(scientific_policy_versions()) - {"set_version"}
        covered = {name for scope in STAGE_POLICY_SCOPE.values() for name in scope}
        assert readings <= covered

    def test_scopes_are_cumulative_along_the_chain(self) -> None:
        """A stage reads its predecessors' committed output, so it inherits their readings.

        Without this, `derive` could keep an output derived from an assessment that has since
        been recomputed — a stale result wearing a fresh key.
        """
        seen: set[str] = set()
        for stage in BATCHED_STAGES:
            scope = set(STAGE_POLICY_SCOPE[stage.value])
            assert seen <= scope, f"{stage.value} dropped an upstream reading"
            seen = scope

    def test_changing_a_comparator_reading_leaves_the_upstream_stages_alone(self) -> None:
        before = scientific_policy_versions()
        after = {**before, "d4_value_domains": "d4-value-domain-9.9.9"}
        unchanged = ("normalise", "type", "classify", "retrieve", "coverage")
        changed = ("assess", "derive", "transform")
        for stage in unchanged:
            assert scientific_policy_hash_for(stage, before) == scientific_policy_hash_for(
                stage, after
            )
        for stage in changed:
            assert scientific_policy_hash_for(stage, before) != scientific_policy_hash_for(
                stage, after
            )

    def test_changing_an_import_reading_invalidates_everything(self) -> None:
        """`applicability` is read at normalisation, so every stage inherits it."""
        before = scientific_policy_versions()
        after = {**before, "applicability": "applicability-9.9.9"}
        for stage in STAGE_POLICY_SCOPE:
            assert scientific_policy_hash_for(stage, before) != scientific_policy_hash_for(
                stage, after
            )

    def test_an_unrecognised_stage_gets_the_whole_policy(self) -> None:
        """Conservative on purpose: recomputing needlessly costs time, reusing wrongly costs
        correctness."""
        before = scientific_policy_versions()
        after = {**before, "d4_value_domains": "d4-value-domain-9.9.9"}
        assert scientific_policy_hash_for("a-stage-nobody-scoped", before) != (
            scientific_policy_hash_for("a-stage-nobody-scoped", after)
        )

    def test_the_set_version_is_not_hashed(self) -> None:
        """It changes only when a reading joins or leaves, and both already change the scope
        of every stage that uses the reading."""
        before = scientific_policy_versions()
        after = {**before, "set_version": "scientific-policy-set-99.0.0"}
        for stage in STAGE_POLICY_SCOPE:
            assert scientific_policy_hash_for(stage, before) == scientific_policy_hash_for(
                stage, after
            )
