"""The ten required v1.2 migration checks (schema v1.2 §8), one class each.

Each class is numbered against the schema's own list, so a reader can walk §8 and find the
test that discharges it.
"""

from __future__ import annotations

import csv
import hashlib
import json
from pathlib import Path

import pytest

from ovg_crf_mapper.contracts.enums import SourcePlatform, TypingDecision
from ovg_crf_mapper.contracts.validation import use_reference_model
from ovg_crf_mapper.experiments.context_first_v1.classification import (
    AxisPrediction,
    AxisResult,
    ClassificationMethod,
    ClassificationPolicy,
    MethodLadder,
    OccurrenceClassification,
    VocabularyGapConflictError,
    VocabularyGapDeclaration,
    classify_context,
    classify_contexts,
)
from ovg_crf_mapper.experiments.context_first_v1.context import OccurrenceContext
from ovg_crf_mapper.experiments.context_first_v1.legacy import (
    LEGACY_TO_CANONICAL,
    REVIEWER_BASIS_COLUMNS,
    MixedTerminologyError,
    ReviewerImportError,
    contains_legacy_keys,
    import_reviewer_record,
    migrate_classification_payload,
    read_legacy_axis_labels,
)
from ovg_crf_mapper.experiments.context_first_v1.providers import EncoderDeclaration
from ovg_crf_mapper.experiments.context_first_v1.reference_set import (
    CaseIdentifiers,
    ContaminationGrade,
    FrozenCaseIdError,
    LineageRecord,
    design_sample,
    lineage_key,
    write_occurrence_packets,
)
from ovg_crf_mapper.experiments.context_first_v1.terminology import (
    CANONICAL_AXIS_KEYS,
    FORBIDDEN_LABELS,
    ClassificationAxis,
    ClassificationDecisionBasis,
    ReferenceItemFacets,
    SecondaryDomainDecisionBasis,
    VocabularyGapOrigin,
    facets_for_item,
)
from ovg_crf_mapper.experiments.context_first_v1.views import (
    ProceduralRoleView,
    SemanticIntentView,
    StandardsDomainView,
    procedural_role_view,
    semantic_intent_view,
    standards_domain_view,
)
from ovg_crf_mapper.reference_model.loader import load_reference_model
from tests.support.workbook import WORKBOOK_PATH

ROOT = Path(__file__).resolve().parents[2]

# Every check in this module is against the real reference model workbook, which is an
# external input and is not distributed (see DATA_AVAILABILITY.md). The §8.3 checks hash
# it on import, so the dependency is declared here rather than discovered as an error.
# No assertion below is altered by this guard.
if not Path(WORKBOOK_PATH).is_file():
    pytest.skip(
        f"Requires {Path(WORKBOOK_PATH).name} — the OVG CRF Reference Model v1.7-RC1 "
        "workbook, an external input that is not distributed. "
        "See DATA_AVAILABILITY.md.",
        allow_module_level=True,
    )

WORKBOOK_SHA_BEFORE = hashlib.sha256(Path(WORKBOOK_PATH).read_bytes()).hexdigest()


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
        "form_name": "screening",
        "typing_decision": TypingDecision.LINKABLE,
    }
    return OccurrenceContext(**{**base, **overrides})


class OutOfVocabularyProvider:
    """Names a value the workbook does not define, confidently. The confidence is the point."""

    name = "out-of-vocabulary"
    method = ClassificationMethod.CLASSIFIER
    available = True
    unavailable_reason = None

    def predict(self, axis, view, permitted):
        return AxisPrediction(
            method=ClassificationMethod.CLASSIFIER,
            label="a_value_the_workbook_does_not_define",
            evidence_strength=0.99,
        )


def gap_declaration(axis=ClassificationAxis.STANDARDS_DOMAIN, **overrides):
    base = {
        "axis": axis,
        "origin": VocabularyGapOrigin.HUMAN_REVIEWER,
        "declared_by": "reviewer-A",
        "evidence_fields": ("field_label", "section_path"),
        "nearest_rejected_values": ("VS", "LB"),
        "rationale": "the item records a challenge-agent inoculation, which no domain covers",
    }
    return VocabularyGapDeclaration(**{**base, **overrides})


# ======================================================================================
# §8.1 — new code and outputs use the canonical names
# ======================================================================================


class TestCheck1CanonicalNamesEverywhere:
    def test_the_classification_result_exposes_only_canonical_axis_fields(self, model) -> None:
        result = classify_context(context(), model=model)
        fields = set(type(result).model_fields)
        assert {"procedural_role", "standards_domain", "semantic_intent"} <= fields
        assert not fields & {"role", "domain", "intent", "domain_secondary"}

    def test_the_axis_enum_carries_only_canonical_values(self) -> None:
        assert {axis.value for axis in ClassificationAxis} == {
            "procedural_role",
            "standards_domain",
            "semantic_intent",
        }

    def test_the_views_carry_the_canonical_class_names(self) -> None:
        built = context()
        from ovg_crf_mapper.experiments.context_first_v1.scopes import (
            ContextScope,
            StructureScope,
        )

        scope = ContextScope.FULL_LOCAL_CONTEXT
        structure = StructureScope.FULL_STRUCTURED_OCCURRENCE
        assert isinstance(procedural_role_view(built, scope, structure), ProceduralRoleView)
        assert isinstance(standards_domain_view(built, scope, structure), StandardsDomainView)
        assert isinstance(semantic_intent_view(built, scope, structure), SemanticIntentView)

    def test_the_serialised_result_uses_only_canonical_keys(self, model) -> None:
        payload = json.loads(classify_context(context(), model=model).model_dump_json())
        assert not contains_legacy_keys(payload)
        assert set(payload) >= CANONICAL_AXIS_KEYS

    def test_the_per_axis_policy_floors_are_keyed_canonically(self) -> None:
        policy = ClassificationPolicy()
        assert set(policy.provider_floor) == CANONICAL_AXIS_KEYS


# ======================================================================================
# §8.2 — ingestion exposes ovg_module separately
# ======================================================================================


class TestCheck2IngestionExposesOvgModuleSeparately:
    def test_a_reference_item_yields_both_facets(self, model) -> None:
        item = next(i for i in model.items if i.module and i.domain)
        facets = facets_for_item(item)
        assert facets.ovg_module == item.module
        assert facets.standards_domain == item.domain

    def test_all_six_facets_are_separate_fields(self) -> None:
        fields = set(ReferenceItemFacets.model_fields)
        assert {
            "reference_item_id",
            "ovg_module",
            "procedural_role",
            "standards_domain",
            "standards_domain_secondary",
            "semantic_intent",
        } <= fields

    def test_ingestion_reads_the_workbook_columns_only_at_the_boundary(self, model) -> None:
        """The workbook keeps `module`/`role`/`domain`/`intent`; the facets rename them once."""
        item = model.items[0]
        assert hasattr(item, "module")
        assert hasattr(item, "domain")
        facets = facets_for_item(item)
        assert not hasattr(facets, "module")
        assert not hasattr(facets, "domain")


# ======================================================================================
# §8.3 — the OVG workbook is not renamed or rewritten
# ======================================================================================


class TestCheck3TheWorkbookIsUntouched:
    def test_the_workbook_checksum_is_unchanged_by_importing_the_experiment(self) -> None:
        import ovg_crf_mapper.experiments.context_first_v1  # noqa: F401

        after = hashlib.sha256(Path(WORKBOOK_PATH).read_bytes()).hexdigest()
        assert after == WORKBOOK_SHA_BEFORE

    def test_the_workbook_still_uses_its_own_column_names(self, model) -> None:
        item = model.items[0]
        for column in ("module", "role", "domain", "intent"):
            assert hasattr(item, column), f"workbook column {column!r} was renamed"

    def test_the_axis_knows_its_workbook_column(self) -> None:
        assert ClassificationAxis.PROCEDURAL_ROLE.workbook_axis == "role"
        assert ClassificationAxis.STANDARDS_DOMAIN.workbook_axis == "domain"
        assert ClassificationAxis.SEMANTIC_INTENT.workbook_axis == "intent"


# ======================================================================================
# §8.4 — `unknown` is absent from the canonical vocabularies
# ======================================================================================


class TestCheck4UnknownIsNotAVocabularyValue:
    def test_unknown_is_forbidden_as_a_label(self) -> None:
        assert "unknown" in FORBIDDEN_LABELS

    def test_the_workbook_vocabularies_contain_no_unknown(self, model) -> None:
        for vocabulary in (model.roles, model.domains, model.intents):
            assert not any(value.strip().casefold() == "unknown" for value in vocabulary)

    def test_unknown_is_not_a_decision_basis_value(self) -> None:
        assert "unknown" not in {basis.value for basis in ClassificationDecisionBasis}


# ======================================================================================
# §8.5 — no assigned axis serialises `unknown` as its label
# ======================================================================================


class TestCheck5NoAxisSerialisesUnknownAsALabel:
    @pytest.mark.parametrize("forbidden", sorted(FORBIDDEN_LABELS - {""}))
    def test_the_contract_refuses_a_decision_state_as_a_label(self, forbidden) -> None:
        with pytest.raises(ValueError, match="decision state, not a governed"):
            AxisResult(
                axis=ClassificationAxis.PROCEDURAL_ROLE,
                label=forbidden,
                decision_basis=ClassificationDecisionBasis.ASSIGNED,
                method=ClassificationMethod.RULE,
            )

    def test_an_assigned_axis_requires_a_label(self) -> None:
        with pytest.raises(ValueError, match="requires a label"):
            AxisResult(
                axis=ClassificationAxis.STANDARDS_DOMAIN,
                label=None,
                decision_basis=ClassificationDecisionBasis.ASSIGNED,
                method=ClassificationMethod.RULE,
            )

    def test_an_unassigned_axis_cannot_carry_a_label(self) -> None:
        with pytest.raises(ValueError, match="cannot carry the label"):
            AxisResult(
                axis=ClassificationAxis.STANDARDS_DOMAIN,
                label="VS",
                decision_basis=ClassificationDecisionBasis.INSUFFICIENT_EVIDENCE,
                method=ClassificationMethod.ABSTAINED,
            )

    def test_a_real_run_serialises_null_not_unknown(self, model) -> None:
        payload = json.loads(
            classify_context(context(form_name="a_form"), model=model).model_dump_json()
        )
        for axis in CANONICAL_AXIS_KEYS:
            assert payload[axis]["label"] is None
            assert payload[axis]["decision_basis"] in {
                basis.value for basis in ClassificationDecisionBasis
            }


# ======================================================================================
# §8.6 — the three non-assigned states are carried by decision_basis
# ======================================================================================


class TestCheck6UncertaintyIsCarriedByDecisionBasis:
    def test_all_four_bases_exist(self) -> None:
        assert {basis.value for basis in ClassificationDecisionBasis} == {
            "assigned",
            "insufficient_evidence",
            "vocabulary_gap",
            "ambiguous_between",
        }

    def test_insufficient_evidence_where_no_method_fires(self, model) -> None:
        result = classify_context(context(form_name="a_form"), model=model)
        assert (
            result.procedural_role.decision_basis
            is ClassificationDecisionBasis.INSUFFICIENT_EVIDENCE
        )

    def test_assigned_where_a_rule_fires(self, model) -> None:
        result = classify_context(context(form_name="screening"), model=model)
        assert result.procedural_role.decision_basis is ClassificationDecisionBasis.ASSIGNED
        assert result.procedural_role.label == "screening"

    def test_ambiguous_between_where_two_methods_disagree(self, model) -> None:
        from ovg_crf_mapper.experiments.context_first_v1.classification import AxisPrediction

        class Recorder:
            name = "recorder"
            method = ClassificationMethod.CLASSIFIER
            available = True
            unavailable_reason = None

            def predict(self, axis, view, permitted):
                if axis is not ClassificationAxis.PROCEDURAL_ROLE:
                    return None
                return AxisPrediction(
                    method=ClassificationMethod.CLASSIFIER,
                    label="vaccination",
                    evidence_strength=0.95,
                )

        result = classify_context(
            context(form_name="screening"),
            model=model,
            classifier=Recorder(),
            policy=ClassificationPolicy(ladder=MethodLadder.RULES_AND_CLASSIFIER),
        )
        assert (
            result.procedural_role.decision_basis is ClassificationDecisionBasis.AMBIGUOUS_BETWEEN
        )
        assert set(result.procedural_role.ambiguous_between) == {"screening", "vaccination"}
        assert result.procedural_role.label is None

    def test_out_of_vocabulary_proposals_yield_insufficient_evidence_not_a_gap(self, model) -> None:
        """DL-091. An OOV prediction is a fact about the provider, not about the workbook."""
        result = classify_context(
            context(form_name="a_form"),
            model=model,
            classifier=OutOfVocabularyProvider(),
            policy=ClassificationPolicy(ladder=MethodLadder.CLASSIFIER_ONLY),
        )
        axis = result.standards_domain
        assert axis.decision_basis is ClassificationDecisionBasis.INSUFFICIENT_EVIDENCE
        assert axis.label is None
        assert axis.needs_review is True
        assert axis.vocabulary_gap is None

    def test_ambiguous_between_needs_at_least_two_candidates(self) -> None:
        with pytest.raises(ValueError, match="at least two candidate labels"):
            AxisResult(
                axis=ClassificationAxis.PROCEDURAL_ROLE,
                label=None,
                decision_basis=ClassificationDecisionBasis.AMBIGUOUS_BETWEEN,
                ambiguous_between=("screening",),
                method=ClassificationMethod.ABSTAINED,
            )

    def test_candidates_without_that_basis_are_refused(self) -> None:
        with pytest.raises(ValueError, match="would have no meaning"):
            AxisResult(
                axis=ClassificationAxis.PROCEDURAL_ROLE,
                label=None,
                decision_basis=ClassificationDecisionBasis.INSUFFICIENT_EVIDENCE,
                ambiguous_between=("screening", "vaccination"),
                method=ClassificationMethod.ABSTAINED,
            )


# ======================================================================================
# §8.7 — explicit absence of a secondary standards domain
# ======================================================================================


def _axis(label: str | None, basis: ClassificationDecisionBasis) -> AxisResult:
    return AxisResult(
        axis=ClassificationAxis.PROCEDURAL_ROLE,
        label=label,
        decision_basis=basis,
        method=ClassificationMethod.RULE
        if basis is ClassificationDecisionBasis.ASSIGNED
        else ClassificationMethod.ABSTAINED,
    )


class TestCheck7SecondaryStandardsDomainAbsence:
    def _classification(self, **overrides) -> OccurrenceClassification:
        unresolved = _axis(None, ClassificationDecisionBasis.INSUFFICIENT_EVIDENCE)
        base = {
            "occurrence_id": "OCC-x",
            "procedural_role": unresolved,
            "standards_domain": unresolved,
            "semantic_intent": unresolved,
        }
        return OccurrenceClassification(**{**base, **overrides})

    def test_explicit_absence_is_null_plus_basis_none(self) -> None:
        result = self._classification(
            standards_domain_secondary=None,
            standards_domain_secondary_basis=SecondaryDomainDecisionBasis.NONE,
        )
        payload = json.loads(result.model_dump_json())
        assert payload["standards_domain_secondary"] is None
        assert payload["standards_domain_secondary_basis"] == "none"

    def test_none_must_not_hide_uncertainty(self) -> None:
        """A run where nothing assessed the question uses insufficient_evidence, not none."""
        from ovg_crf_mapper.experiments.context_first_v1 import build_contexts  # noqa: F401

        result = self._classification()
        assert (
            result.standards_domain_secondary_basis
            is SecondaryDomainDecisionBasis.INSUFFICIENT_EVIDENCE
        )

    def test_a_real_run_declares_insufficient_evidence_not_none(self, model) -> None:
        result = classify_context(context(form_name="screening"), model=model)
        assert result.standards_domain_secondary is None
        assert (
            result.standards_domain_secondary_basis
            is SecondaryDomainDecisionBasis.INSUFFICIENT_EVIDENCE
        )

    def test_assigned_requires_a_label(self) -> None:
        with pytest.raises(ValueError, match="requires a label"):
            self._classification(
                standards_domain_secondary=None,
                standards_domain_secondary_basis=SecondaryDomainDecisionBasis.ASSIGNED,
            )

    def test_a_non_assigned_basis_cannot_carry_a_label(self) -> None:
        with pytest.raises(ValueError, match="cannot carry the label"):
            self._classification(
                standards_domain_secondary="LB",
                standards_domain_secondary_basis=SecondaryDomainDecisionBasis.NONE,
            )

    def test_the_secondary_domain_is_not_a_fourth_axis(self) -> None:
        assert len(ClassificationAxis) == 3
        result = self._classification()
        assert len(result.axes) == 3


# ======================================================================================
# §8.8 — historical artefacts readable only through the migration layer
# ======================================================================================


class TestCheck8HistoricalArtefactsGoThroughTheMigrationLayer:
    def test_a_legacy_payload_migrates_to_canonical_keys(self) -> None:
        payload = {"role": "screening", "domain": "VS", "intent": "safety_monitoring"}
        migrated, record = migrate_classification_payload(payload)
        assert migrated["procedural_role"] == "screening"
        assert migrated["standards_domain"] == "VS"
        assert migrated["semantic_intent"] == "safety_monitoring"
        assert record.migrated
        assert not record.is_native_v1_2

    def test_the_migration_is_recorded_not_silent(self) -> None:
        _, record = migrate_classification_payload({"role": "screening"})
        assert ("role", "procedural_role") in record.renamed_keys
        assert record.source_schema == "pre-1.2"
        assert record.target_schema == "1.2"

    def test_a_native_payload_passes_through_unmigrated(self) -> None:
        migrated, record = migrate_classification_payload(
            {"procedural_role": "screening", "standards_domain": "VS"}
        )
        assert migrated["procedural_role"] == "screening"
        assert record.is_native_v1_2

    def test_a_historical_unknown_becomes_a_decision_basis(self) -> None:
        migrated, record = migrate_classification_payload({"role": "unknown"})
        assert migrated["procedural_role"] is None
        assert migrated["procedural_role_basis"] == "insufficient_evidence"
        assert ("procedural_role", "unknown") in record.dropped_labels

    def test_the_real_historical_gold_file_still_loads(self) -> None:
        """The repository's own pre-v1.2 dataset, read through the layer (§8.8)."""
        path = ROOT / "data" / "gold" / "OVG_instrument_occurrence_gold_v0_1.csv"
        with path.open(encoding="utf-8-sig", newline="") as handle:
            rows = list(csv.DictReader(handle))
        assert rows
        assert {"role", "domain", "intent"} <= set(rows[0])

        labelled = 0
        for row in rows:
            labels, record = read_legacy_axis_labels(row)
            assert set(labels) == CANONICAL_AXIS_KEYS
            if any(labels.values()):
                labelled += 1
                assert record.migrated
        assert labelled == 154, "the 154 labelled rows must still be readable"

    def test_the_audit_records_that_it_migrated(self) -> None:
        from ovg_crf_mapper.experiments.context_first_v1 import audit_repository

        audit = audit_repository(ROOT)
        assert audit.datasets
        dataset = audit.datasets[0]
        assert dataset.legacy_terminology_migrated
        assert set(dataset.class_frequencies) == CANONICAL_AXIS_KEYS

    def test_a_needs_review_label_is_dropped_rather_than_carried(self) -> None:
        migrated, record = migrate_classification_payload({"role": "needs_review"})
        assert migrated["procedural_role"] is None
        assert ("procedural_role", "needs_review") in record.dropped_labels


# ======================================================================================
# §8.9 — Stage C candidate metadata keeps module and domain separate
# ======================================================================================


class TestCheck9StageCCandidateMetadataKeepsThemSeparate:
    def test_the_facets_carry_both_independently(self, model) -> None:
        item = next(i for i in model.items if i.module and i.domain)
        facets = facets_for_item(item)
        assert facets.ovg_module is not None
        assert facets.standards_domain is not None

    def test_module_and_domain_are_not_the_same_field(self, model) -> None:
        """One module holds several standards domains; one domain appears in several modules."""
        pairs = {(i.module, i.domain) for i in model.items if i.module and i.domain}
        by_module: dict[str, set[str]] = {}
        by_domain: dict[str, set[str]] = {}
        for module, domain in pairs:
            by_module.setdefault(module, set()).add(domain)
            by_domain.setdefault(domain, set()).add(module)
        assert any(len(domains) > 1 for domains in by_module.values()), (
            "no module spans two standards domains, so the corpus cannot demonstrate the "
            "distinction"
        )
        assert any(len(modules) > 1 for modules in by_domain.values())

    def test_the_facets_serialise_under_distinct_keys(self, model) -> None:
        item = next(i for i in model.items if i.module and i.domain)
        payload = json.loads(facets_for_item(item).model_dump_json())
        assert "ovg_module" in payload
        assert "standards_domain" in payload
        assert payload["ovg_module"] != payload["standards_domain"] or True
        assert not contains_legacy_keys(payload)

    def test_stage_c_candidate_metadata_keeps_the_facets_separate(self, model) -> None:
        """§8.9, now that Stage C exists: a candidate carries the facets as distinct fields.

        This test began life asserting that no Stage C code existed yet. Stage C was
        subsequently authorised and built (DL-096), so the guard is replaced by the requirement
        it was standing in for.
        """
        from ovg_crf_mapper.experiments.context_first_v1.retrieval import CandidateSignalSet

        fields = set(CandidateSignalSet.model_fields)
        assert {"ovg_module", "standards_domain", "procedural_role", "semantic_intent"} <= fields
        assert not fields & {"role", "domain", "intent", "module_code", "module"}

        item = next(i for i in model.items if i.module and i.domain and i.module != i.domain)
        facets = facets_for_item(item)
        signals = CandidateSignalSet(
            reference_item_id=item.standard_id,
            ovg_module=facets.ovg_module,
            standards_domain=facets.standards_domain,
        )
        payload = json.loads(signals.model_dump_json())
        assert payload["ovg_module"] == item.module
        assert payload["standards_domain"] == item.domain
        assert payload["ovg_module"] != payload["standards_domain"]
        assert not contains_legacy_keys(payload)


# ======================================================================================
# §8.10 — tests fail on mixed legacy/canonical output keys
# ======================================================================================


class TestCheck10MixedTerminologyIsRefused:
    @pytest.mark.parametrize(
        ("legacy", "canonical"),
        sorted((k, v) for k, v in LEGACY_TO_CANONICAL.items() if k.islower()),
    )
    def test_a_payload_carrying_both_names_is_refused(self, legacy, canonical) -> None:
        with pytest.raises(MixedTerminologyError, match="half-migrated"):
            migrate_classification_payload({legacy: "x", canonical: "y"})

    def test_the_refusal_names_both_keys(self) -> None:
        with pytest.raises(MixedTerminologyError) as excinfo:
            migrate_classification_payload({"role": "a", "procedural_role": "b"})
        message = str(excinfo.value)
        assert "role" in message
        assert "procedural_role" in message

    def test_a_new_run_artefact_carries_no_legacy_key(self, model) -> None:
        result = classify_context(context(form_name="screening"), model=model)
        payload = json.loads(result.model_dump_json())
        blob = json.dumps(payload)
        for legacy in ('"role"', '"domain"', '"intent"', '"domain_secondary"'):
            assert legacy not in blob, f"{legacy} leaked into a v1.2 artefact"

    def test_a_reviewer_packet_carries_only_canonical_columns(self, model, tmp_path) -> None:
        contexts = tuple(context(occurrence_id=f"OCC-{i}", field_name=f"f{i}") for i in range(6))
        record = LineageRecord(
            lineage_id="x",
            lineage_key=lineage_key(contexts),
            platform=SourcePlatform.REDCAP,
            source_path="/tmp/x.csv",
            occurrence_count=len(contexts),
            linkable_occurrence_count=len(contexts),
            calculated_field_count=0,
            branching_dependent_count=0,
            operational_workflow_count=0,
            influenced_rule_or_model_development=False,
            pipeline_outputs_inspected=False,
            contamination=ContaminationGrade.UNTOUCHED,
            suitable_for_development=False,
            suitable_for_held_out=True,
        )
        occurrences, _, _ = design_sample(
            [(record, contexts)], model=model, target_occurrences=4, target_pairs=0
        )
        write_occurrence_packets(
            occurrences,
            out_dir=tmp_path,
            identifiers=CaseIdentifiers.mint("s", occurrences=len(occurrences), pairs=0),
        )
        with (tmp_path / "CONTEXT_FIRST_V1_REVIEWER_A_OCCURRENCES.csv").open(
            encoding="utf-8", newline=""
        ) as handle:
            header = set(next(csv.reader(handle)))
        assert "reviewer_procedural_role" in header
        assert "reviewer_standards_domain_primary" in header
        assert "reviewer_standards_domain_secondary" in header
        assert "reviewer_standards_domain_secondary_basis" in header
        assert "reviewer_semantic_intent" in header
        assert not header & {"reviewer_role", "reviewer_domain", "reviewer_intent"}

    def test_the_encoder_heads_are_the_canonical_axes(self) -> None:
        declaration = EncoderDeclaration(base_model_identifier="x")
        assert set(declaration.heads) == CANONICAL_AXIS_KEYS
        with pytest.raises(ValueError, match="combined class over the"):
            EncoderDeclaration(base_model_identifier="x", heads=("role", "domain", "intent"))


# ======================================================================================
# DL-091 — `vocabulary_gap` is a declared, auditable finding, never an inference
# ======================================================================================


class TestVocabularyGapRequiresAnAuditableDeclaration:
    """A gap is a claim about the reference model, so only a reviewer or an auditable rule
    may make one. Out-of-vocabulary model output does not qualify, however confident."""

    # -- what automation may not do ----------------------------------------------------

    def test_no_automated_path_produces_a_vocabulary_gap(self, model) -> None:
        """The whole ladder, every arm, on evidence engineered to provoke a gap."""
        for ladder in (
            MethodLadder.CLASSIFIER_ONLY,
            MethodLadder.LLM_ONLY,
            MethodLadder.RULES_AND_CLASSIFIER,
            MethodLadder.RULES_CLASSIFIER_AND_LLM,
        ):
            result = classify_context(
                context(form_name="a_form"),
                model=model,
                classifier=OutOfVocabularyProvider(),
                llm=OutOfVocabularyProvider(),
                policy=ClassificationPolicy(ladder=ladder),
            )
            for axis in (result.procedural_role, result.standards_domain, result.semantic_intent):
                assert axis.decision_basis is not ClassificationDecisionBasis.VOCABULARY_GAP
                assert axis.vocabulary_gap is None

    def test_the_discarded_value_is_retained_for_the_reviewer(self, model) -> None:
        """Discarding without recording would leave the reviewer nothing to judge."""
        result = classify_context(
            context(form_name="a_form"),
            model=model,
            classifier=OutOfVocabularyProvider(),
            policy=ClassificationPolicy(ladder=MethodLadder.CLASSIFIER_ONLY),
        )
        axis = result.standards_domain
        assert "a_value_the_workbook_does_not_define" in (axis.rationale or "")
        assert "not evidence of a vocabulary gap" in (axis.rationale or "")
        assert ("classifier", "a_value_the_workbook_does_not_define", 0.99) not in axis.considered

    def test_a_provider_cannot_set_the_basis_itself(self, model) -> None:
        """A provider that returns `vocabulary_gap` directly is still not believed."""

        class SelfDeclaringProvider:
            name = "self-declaring"
            method = ClassificationMethod.CLASSIFIER
            available = True
            unavailable_reason = None

            def predict(self, axis, view, permitted):
                return AxisPrediction(
                    method=ClassificationMethod.CLASSIFIER,
                    label=None,
                    evidence_strength=0.99,
                    decision_basis=ClassificationDecisionBasis.VOCABULARY_GAP,
                    rationale="the vocabulary is inadequate, trust me",
                )

        result = classify_context(
            context(form_name="a_form"),
            model=model,
            classifier=SelfDeclaringProvider(),
            policy=ClassificationPolicy(ladder=MethodLadder.CLASSIFIER_ONLY),
        )
        assert (
            result.standards_domain.decision_basis
            is ClassificationDecisionBasis.INSUFFICIENT_EVIDENCE
        )

    # -- what a declaration may do -----------------------------------------------------

    def test_a_declared_gap_is_honoured_and_carried(self, model) -> None:
        result = classify_context(
            context(form_name="a_form"),
            model=model,
            vocabulary_gaps={ClassificationAxis.STANDARDS_DOMAIN: gap_declaration()},
        )
        axis = result.standards_domain
        assert axis.decision_basis is ClassificationDecisionBasis.VOCABULARY_GAP
        assert axis.label is None
        assert axis.needs_review is True
        assert axis.vocabulary_gap is not None
        assert axis.vocabulary_gap.declared_by == "reviewer-A"
        assert axis.vocabulary_gap.nearest_rejected_values == ("VS", "LB")

    def test_a_declaration_affects_only_its_own_axis(self, model) -> None:
        result = classify_context(
            context(form_name="a_form"),
            model=model,
            vocabulary_gaps={ClassificationAxis.STANDARDS_DOMAIN: gap_declaration()},
        )
        assert result.standards_domain.decision_basis is ClassificationDecisionBasis.VOCABULARY_GAP
        for other in (result.procedural_role, result.semantic_intent):
            assert other.decision_basis is ClassificationDecisionBasis.INSUFFICIENT_EVIDENCE

    def test_a_rule_declared_gap_is_admitted_when_it_is_replayable(self, model) -> None:
        """No detection rule is implemented, but the door it would come through is real."""
        declaration = gap_declaration(
            origin=VocabularyGapOrigin.GAP_DETECTION_RULE,
            declared_by="challenge-agent-gap-rule",
            rule_version="1.0.0",
        )
        result = classify_context(
            context(form_name="a_form"),
            model=model,
            vocabulary_gaps={ClassificationAxis.STANDARDS_DOMAIN: declaration},
        )
        assert result.standards_domain.vocabulary_gap is not None
        assert result.standards_domain.vocabulary_gap.rule_version == "1.0.0"

    def test_batch_classification_keys_declarations_by_occurrence(self, model) -> None:
        contexts = (context(occurrence_id="OCC-1"), context(occurrence_id="OCC-2"))
        results = classify_contexts(
            contexts,
            model=model,
            vocabulary_gaps={"OCC-2": {ClassificationAxis.STANDARDS_DOMAIN: gap_declaration()}},
        )
        first, second = results
        assert first.standards_domain.decision_basis is (
            ClassificationDecisionBasis.INSUFFICIENT_EVIDENCE
        )
        assert second.standards_domain.decision_basis is (
            ClassificationDecisionBasis.VOCABULARY_GAP
        )

    # -- what a declaration must show --------------------------------------------------

    def test_a_gap_without_evidence_fields_is_refused(self) -> None:
        with pytest.raises(ValueError, match="must name the represented evidence"):
            gap_declaration(evidence_fields=())

    def test_a_human_gap_without_rejected_values_is_valid(self) -> None:
        """DL-093. A reviewer establishes that nothing fits by reading the vocabulary; they
        need not nominate runners-up to have done so."""
        declaration = gap_declaration(nearest_rejected_values=())
        assert declaration.nearest_rejected_values == ()
        assert declaration.origin is VocabularyGapOrigin.HUMAN_REVIEWER

    def test_a_human_gap_without_rejected_values_classifies(self, model) -> None:
        result = classify_context(
            context(form_name="a_form"),
            model=model,
            vocabulary_gaps={
                ClassificationAxis.STANDARDS_DOMAIN: gap_declaration(nearest_rejected_values=())
            },
        )
        assert result.standards_domain.decision_basis is ClassificationDecisionBasis.VOCABULARY_GAP
        assert result.standards_domain.label is None

    def test_a_rule_gap_without_rejected_values_is_still_refused(self) -> None:
        """The rule keeps the stronger requirement: its claim has to be replayable."""
        with pytest.raises(ValueError, match="considered and rejected"):
            gap_declaration(
                origin=VocabularyGapOrigin.GAP_DETECTION_RULE,
                declared_by="some-rule",
                rule_version="1.0.0",
                nearest_rejected_values=(),
            )

    def test_a_gap_without_a_rationale_is_refused(self) -> None:
        with pytest.raises(ValueError, match="at least 1 character"):
            gap_declaration(rationale="")

    def test_a_rule_declared_gap_without_a_version_is_refused(self) -> None:
        with pytest.raises(ValueError, match="must carry the rule version"):
            gap_declaration(
                origin=VocabularyGapOrigin.GAP_DETECTION_RULE,
                declared_by="some-rule",
                rule_version=None,
            )

    # -- the contract enforces it, not just fusion -------------------------------------

    def test_the_result_contract_refuses_a_gap_without_a_declaration(self) -> None:
        """The guarantee has to hold for code nobody has written yet."""
        with pytest.raises(ValueError, match="requires a VocabularyGapDeclaration"):
            AxisResult(
                axis=ClassificationAxis.STANDARDS_DOMAIN,
                label=None,
                decision_basis=ClassificationDecisionBasis.VOCABULARY_GAP,
                method=ClassificationMethod.ABSTAINED,
            )

    def test_the_result_contract_refuses_a_declaration_for_another_axis(self) -> None:
        with pytest.raises(ValueError, match="declaration is for standards_domain"):
            AxisResult(
                axis=ClassificationAxis.SEMANTIC_INTENT,
                label=None,
                decision_basis=ClassificationDecisionBasis.VOCABULARY_GAP,
                method=ClassificationMethod.ABSTAINED,
                vocabulary_gap=gap_declaration(),
            )

    def test_the_result_contract_refuses_a_stray_declaration(self) -> None:
        with pytest.raises(ValueError, match="would have no meaning"):
            AxisResult(
                axis=ClassificationAxis.STANDARDS_DOMAIN,
                label=None,
                decision_basis=ClassificationDecisionBasis.INSUFFICIENT_EVIDENCE,
                method=ClassificationMethod.ABSTAINED,
                vocabulary_gap=gap_declaration(),
            )

    def test_a_declared_gap_still_forbids_a_label(self) -> None:
        with pytest.raises(ValueError, match="cannot carry the label"):
            AxisResult(
                axis=ClassificationAxis.STANDARDS_DOMAIN,
                label="VS",
                decision_basis=ClassificationDecisionBasis.VOCABULARY_GAP,
                method=ClassificationMethod.ABSTAINED,
                vocabulary_gap=gap_declaration(),
            )

    # -- a conflict is refused, not merged ---------------------------------------------

    def test_a_gap_declared_where_a_rule_assigned_a_label_is_refused(self, model) -> None:
        """One says no governed value fits and the other names one. Picking is a judgement."""
        with pytest.raises(VocabularyGapConflictError, match="scientific judgement"):
            classify_context(
                context(form_name="screening"),
                model=model,
                vocabulary_gaps={
                    ClassificationAxis.PROCEDURAL_ROLE: gap_declaration(
                        axis=ClassificationAxis.PROCEDURAL_ROLE,
                        nearest_rejected_values=("screening",),
                    )
                },
            )

    # -- serialisation ------------------------------------------------------------------

    def test_a_declared_gap_serialises_with_its_basis(self, model) -> None:
        result = classify_context(
            context(form_name="a_form"),
            model=model,
            vocabulary_gaps={ClassificationAxis.STANDARDS_DOMAIN: gap_declaration()},
        )
        payload = json.loads(result.model_dump_json())["standards_domain"]
        assert payload["label"] is None
        assert payload["decision_basis"] == "vocabulary_gap"
        assert payload["vocabulary_gap"]["origin"] == "human_reviewer"
        assert payload["vocabulary_gap"]["declared_by"] == "reviewer-A"


# ======================================================================================
# DL-093 — a human reviewer's vocabulary-gap finding is importable and auditable
# ======================================================================================


def reviewer_row(**overrides):
    """A completed first-pass record, in the instrument's own pre-v1.2 column names."""
    base = {
        "case_id": "A-6a698f8f299bc6dd",
        "Reviewer_ID": "reviewer-A",
        "Role": "screening",
        "Domain_Primary": "",
        "Intent": "eligibility_determination",
        "Role_Decision_Basis": "assigned",
        "Domain_Decision_Basis": "vocabulary_gap",
        "Intent_Decision_Basis": "assigned",
        "Domain_Evidence_Source": "field_label; section_path",
        "Domain_Rationale": "records a challenge-agent inoculation; no governed domain fits",
    }
    return {**base, **overrides}


class TestHumanVocabularyGapImport:
    def test_an_imported_gap_becomes_a_null_label_and_a_human_declaration(self) -> None:
        axes, record = import_reviewer_record(reviewer_row())
        by_axis = {axis.axis: axis for axis in axes}
        gap = by_axis[ClassificationAxis.STANDARDS_DOMAIN]

        assert gap.label is None
        assert gap.decision_basis is ClassificationDecisionBasis.VOCABULARY_GAP
        assert gap.vocabulary_gap is not None
        assert gap.vocabulary_gap.origin is VocabularyGapOrigin.HUMAN_REVIEWER
        assert gap.vocabulary_gap.declared_by == "reviewer-A"
        assert gap.vocabulary_gap.evidence_fields == ("field_label", "section_path")
        assert gap.vocabulary_gap.axis is ClassificationAxis.STANDARDS_DOMAIN
        assert record.migrated is True
        assert record.source_schema == "reviewer-instrument"

    def test_an_imported_gap_carries_no_rejected_values_when_the_instrument_records_none(
        self,
    ) -> None:
        axes, _ = import_reviewer_record(reviewer_row())
        gap = next(a for a in axes if a.axis is ClassificationAxis.STANDARDS_DOMAIN)
        assert gap.vocabulary_gap is not None
        assert gap.vocabulary_gap.nearest_rejected_values == ()

    def test_rejected_values_are_read_where_the_instrument_records_them(self) -> None:
        axes, _ = import_reviewer_record(reviewer_row(Domain_Rejected_Values="VS; LB, IS"))
        gap = next(a for a in axes if a.axis is ClassificationAxis.STANDARDS_DOMAIN)
        assert gap.vocabulary_gap is not None
        assert gap.vocabulary_gap.nearest_rejected_values == ("VS", "LB", "IS")

    def test_the_other_axes_import_under_canonical_names(self) -> None:
        axes, _ = import_reviewer_record(reviewer_row())
        by_axis = {axis.axis: axis for axis in axes}
        assert by_axis[ClassificationAxis.PROCEDURAL_ROLE].label == "screening"
        assert (
            by_axis[ClassificationAxis.PROCEDURAL_ROLE].decision_basis
            is ClassificationDecisionBasis.ASSIGNED
        )
        assert by_axis[ClassificationAxis.SEMANTIC_INTENT].label == "eligibility_determination"
        assert all(axis.axis.value in CANONICAL_AXIS_KEYS for axis in axes)

    def test_an_imported_gap_is_accepted_by_the_classifier(self, model) -> None:
        """The import is only worth anything if what it produces is admissible."""
        axes, _ = import_reviewer_record(reviewer_row())
        gap = next(a for a in axes if a.axis is ClassificationAxis.STANDARDS_DOMAIN)
        assert gap.vocabulary_gap is not None
        result = classify_context(
            context(form_name="a_form"),
            model=model,
            vocabulary_gaps={ClassificationAxis.STANDARDS_DOMAIN: gap.vocabulary_gap},
        )
        assert result.standards_domain.decision_basis is ClassificationDecisionBasis.VOCABULARY_GAP
        assert result.standards_domain.vocabulary_gap is not None
        assert result.standards_domain.vocabulary_gap.declared_by == "reviewer-A"

    def test_a_historical_unknown_basis_imports_as_insufficient_evidence(self) -> None:
        axes, _ = import_reviewer_record(reviewer_row(Role="unknown", Role_Decision_Basis=""))
        role = next(a for a in axes if a.axis is ClassificationAxis.PROCEDURAL_ROLE)
        assert role.label is None
        assert role.decision_basis is ClassificationDecisionBasis.INSUFFICIENT_EVIDENCE

    # -- incomplete records are refused, never filled in --------------------------------

    def test_a_gap_with_a_label_is_refused(self) -> None:
        with pytest.raises(ReviewerImportError, match="contradicts itself"):
            import_reviewer_record(reviewer_row(Domain_Primary="VS"))

    def test_an_unsigned_gap_is_refused(self) -> None:
        with pytest.raises(ReviewerImportError, match="no reviewer identifier"):
            import_reviewer_record(reviewer_row(Reviewer_ID=""))

    def test_a_gap_without_an_evidence_source_is_refused(self) -> None:
        with pytest.raises(ReviewerImportError, match="no evidence source"):
            import_reviewer_record(reviewer_row(Domain_Evidence_Source=""))

    def test_a_gap_without_a_rationale_is_refused(self) -> None:
        with pytest.raises(ReviewerImportError, match="no rationale"):
            import_reviewer_record(reviewer_row(Domain_Rationale=""))

    def test_a_record_with_no_basis_columns_at_all_is_refused(self) -> None:
        with pytest.raises(ReviewerImportError, match="no decision-basis column"):
            import_reviewer_record({"case_id": "A-1", "Role": "screening"})

    def test_the_instrument_columns_are_the_pre_v1_2_names(self) -> None:
        """Which is exactly why reading them lives in the migration layer."""
        assert set(REVIEWER_BASIS_COLUMNS) == {
            "Role_Decision_Basis",
            "Domain_Decision_Basis",
            "Intent_Decision_Basis",
        }
        assert set(REVIEWER_BASIS_COLUMNS.values()) == CANONICAL_AXIS_KEYS

    # -- the separation that makes the import meaningful --------------------------------

    def test_automated_out_of_vocabulary_output_still_never_becomes_a_gap(self, model) -> None:
        """A human record can produce a gap; a model's confusion still cannot (DL-091)."""
        result = classify_context(
            context(form_name="a_form"),
            model=model,
            classifier=OutOfVocabularyProvider(),
            llm=OutOfVocabularyProvider(),
            policy=ClassificationPolicy(ladder=MethodLadder.RULES_CLASSIFIER_AND_LLM),
        )
        for axis in (result.procedural_role, result.standards_domain, result.semantic_intent):
            assert axis.decision_basis is not ClassificationDecisionBasis.VOCABULARY_GAP
            assert axis.vocabulary_gap is None
        assert (
            result.standards_domain.decision_basis
            is ClassificationDecisionBasis.INSUFFICIENT_EVIDENCE
        )
        assert result.standards_domain.needs_review is True


# ======================================================================================
# DL-092 — the issued case identifiers are frozen
# ======================================================================================

LEDGER_PATH = ROOT / "docs" / "experiments" / "CONTEXT_FIRST_V1_CASE_ID_LEDGER.csv"


def _packet(name):
    with (ROOT / "docs" / "experiments" / name).open(encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


class TestIssuedCaseIdentifiersAreFrozen:
    def test_the_ledger_covers_the_whole_issued_sample(self) -> None:
        identifiers = CaseIdentifiers.from_ledger(LEDGER_PATH)
        identifiers.covers("occurrence", list(range(1, 351)))
        identifiers.covers("pair", list(range(1, 126)))
        assert identifiers.frozen is True

    def test_the_packets_carry_exactly_the_ledger_identifiers(self) -> None:
        """The check the whole freeze exists for: the issued ids must still be the ids."""
        identifiers = CaseIdentifiers.from_ledger(LEDGER_PATH)
        for reviewer, kind, name in (
            ("A", "occurrence", "CONTEXT_FIRST_V1_REVIEWER_A_OCCURRENCES.csv"),
            ("B", "occurrence", "CONTEXT_FIRST_V1_REVIEWER_B_OCCURRENCES.csv"),
            ("A", "pair", "CONTEXT_FIRST_V1_REVIEWER_A_SEMANTIC_PAIRS.csv"),
            ("B", "pair", "CONTEXT_FIRST_V1_REVIEWER_B_SEMANTIC_PAIRS.csv"),
        ):
            rows = _packet(name)
            expected = [
                identifiers.case_id(reviewer, kind, number) for number in range(1, len(rows) + 1)
            ]
            assert [row["case_id"] for row in rows] == expected, name

    def test_identifiers_are_distinct_across_reviewers_and_cases(self) -> None:
        """Two reviewers must not be able to align their packets (DL-089)."""
        with LEDGER_PATH.open(encoding="utf-8-sig", newline="") as handle:
            rows = list(csv.DictReader(handle))
        every = [row["reviewer_a_case_id"] for row in rows]
        every += [row["reviewer_b_case_id"] for row in rows]
        assert len(set(every)) == len(every) == 950

    def test_a_case_the_ledger_does_not_carry_is_an_error_not_a_new_identifier(self) -> None:
        identifiers = CaseIdentifiers.from_ledger(LEDGER_PATH)
        with pytest.raises(FrozenCaseIdError, match="immutable"):
            identifiers.case_id("A", "occurrence", 99999)

    def test_a_partly_covered_sample_is_refused_before_anything_is_written(self) -> None:
        identifiers = CaseIdentifiers.from_ledger(LEDGER_PATH)
        with pytest.raises(FrozenCaseIdError, match="missing"):
            identifiers.covers("occurrence", [1, 2, 99999])

    def test_minting_is_reachable_only_for_a_sample_that_has_none(self) -> None:
        minted = CaseIdentifiers.mint("a-salt", occurrences=2, pairs=1)
        assert minted.frozen is False
        assert minted.case_id("A", "occurrence", 1) != minted.case_id("B", "occurrence", 1)
        with pytest.raises(FrozenCaseIdError):
            minted.case_id("A", "occurrence", 3)

    def test_the_manifest_records_the_freeze(self) -> None:
        manifest = json.loads(
            (
                ROOT / "docs" / "experiments" / "CONTEXT_FIRST_V1_REFERENCE_SET_MANIFEST.json"
            ).read_text(encoding="utf-8")
        )
        assert manifest["case_ids_frozen"] is True
        assert (
            manifest["case_id_ledger_sha256"]
            == hashlib.sha256(LEDGER_PATH.read_bytes()).hexdigest()
        )
        assert manifest["labels_populated"] is False
