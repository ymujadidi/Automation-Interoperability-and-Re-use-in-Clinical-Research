"""Pre-retrieval clinical scope routing (DL-083, DL-084).

Every case here is a **constructed shape**, not a row from any dataset. The rules must hold
for a REDCap, Medidata or OpenClinica export of an unrelated trial, so the tests are written
against the wording a rule claims to recognise rather than against variables that happen to
exist in the development corpus.
"""

from __future__ import annotations

import pytest

from ovg_crf_mapper.contracts.enums import ClinicalScopeRoute
from ovg_crf_mapper.provenance.scientific_policy import (
    STAGE_POLICY_SCOPE,
    scientific_policy_hash_for,
    scientific_policy_versions,
)
from ovg_crf_mapper.scope.clinical_routing import (
    AMBIGUOUS_ALONE,
    CLINICAL_ANCHORS,
    OPERATIONAL_CONTEXT,
    STRONG_OPERATIONAL,
    WEAK_OPERATIONAL,
    ScopeEvidenceView,
    normalise_scope_text,
    route_occurrence,
)

OPERATIONAL = ClinicalScopeRoute.WORKFLOW_OR_EDC_OPERATIONAL
CLINICAL = ClinicalScopeRoute.CLINICAL_CANDIDATE_SEARCH
UNCERTAIN = ClinicalScopeRoute.UNCERTAIN


def route(label: str, *, form: str = "study visit", section: str = "", note: str = ""):
    """Route a constructed field. Defaults put it in a form with no operational context."""
    return route_occurrence(
        ScopeEvidenceView(
            occurrence_id="OCC-constructed",
            form=normalise_scope_text(form),
            section=normalise_scope_text(section),
            label=normalise_scope_text(label),
            description="",
            instruction=normalise_scope_text(note),
        )
    )


# ======================================================================================
# Positive shapes: the field records the handling of the record, not the participant
# ======================================================================================


class TestWorkflowAndEdcControlsLeaveClinicalRetrieval:
    @pytest.mark.parametrize(
        ("label", "form"),
        [
            ("Page locked / Confirmed clean on", "study visit"),
            ("Page locked/confirmed clean on", "study visit"),
            ("Date CRF confirmed clean", "study visit"),
            ("Was this page transcribed from a paper record?", "study visit"),
            ("Was this form transcribed from paper?", "study visit"),
            ("CRF status", "study visit"),
            ("Case report form status", "study visit"),
            ("Reviewed by: initials", "study visit"),
            ("Initials of the reviewer", "data management review"),
            ("Product requested by: Print Name", "product request and sign off"),
            ("Initials of the Requestor", "product request and sign off"),
            ("Request authorised by", "product request and sign off"),
            ("Database lock confirmation", "close out"),
            ("Data entry completed by", "study visit"),
            ("Type of participant unblinding", "unblinding request form"),
        ],
    )
    def test_it_routes_out_of_clinical_scope(self, label, form) -> None:
        assert route(label, form=form).route is OPERATIONAL

    def test_the_rule_and_its_evidence_travel_with_the_decision(self) -> None:
        """An automated exclusion nobody can audit is worse than no exclusion (DL-084)."""
        decision = route("Page locked / Confirmed clean on")
        assert decision.rule_id.startswith("SCOPE-R")
        assert decision.evidence
        assert all(pointer.quote for pointer in decision.evidence)
        assert {pointer.locator for pointer in decision.evidence} <= {
            "strong_operational",
            "weak_operational",
            "operational_context",
            "clinical_anchor",
        }

    def test_a_strong_term_of_art_needs_no_supporting_context(self) -> None:
        """`confirmed clean` has no ordinary clinical reading, whatever form it sits in."""
        assert route("Page locked / Confirmed clean on", form="oncology follow up").route is (
            OPERATIONAL
        )


# ======================================================================================
# A single word is never sufficient
# ======================================================================================


class TestASingleWordNeverRoutesAFieldOut:
    @pytest.mark.parametrize("label", ["Date", "Name", "Status", "Time", "Signature", "Review"])
    def test_a_bare_ambiguous_label_is_uncertain_not_operational(self, label) -> None:
        """Required by the specification: these become `uncertain`, never operational."""
        decision = route(label, form="product request and sign off")
        assert decision.route is UNCERTAIN
        assert decision.route is not OPERATIONAL

    def test_a_bare_initials_field_is_the_conjunction_case_not_the_single_word_case(
        self,
    ) -> None:
        """`initials` is named in the specification as operational *meaning*, unlike the
        words it forbids routing on. So it needs the form to supply operational context, and
        without that context it is `uncertain` like anything else standing alone."""
        assert route("Initials", form="product request and sign off").route is OPERATIONAL
        assert route("Initials", form="oncology follow up").route is UNCERTAIN

    @pytest.mark.parametrize("label", ["Date", "Name", "Status"])
    def test_it_stays_uncertain_in_an_ordinary_clinical_form_too(self, label) -> None:
        assert route(label, form="screening").route is UNCERTAIN

    @pytest.mark.parametrize(
        "label",
        ["Vaccine", "Request", "Review", "Sign", "Monitor comments", "Query"],
    )
    def test_one_word_of_weak_evidence_is_not_a_conjunction(self, label) -> None:
        assert route(label, form="oncology follow up").route is not OPERATIONAL

    def test_operational_context_alone_does_not_route_a_field_out(self) -> None:
        """The form says where a field lives, not what it means (DL-084)."""
        decision = route("Weight in kilograms", form="product request and sign off")
        assert decision.route is CLINICAL

    def test_two_weak_markers_together_do_route_it_out(self) -> None:
        assert route("Reviewed by: initials", form="oncology follow up").route is OPERATIONAL

    def test_one_weak_marker_with_operational_context_routes_it_out(self) -> None:
        assert route("Authorised by", form="product request and sign off").route is OPERATIONAL

    def test_one_weak_marker_without_context_is_uncertain(self) -> None:
        decision = route("Authorised by", form="oncology follow up")
        assert decision.route is UNCERTAIN
        assert decision.rule_id == "SCOPE-R06"

    def test_a_reviewers_initials_need_context_to_route_out(self) -> None:
        """ "reviewer" is not an operational marker: a reviewing clinician is a reviewer too.

        So `Initials of the reviewer` carries one weak marker and needs the form to supply
        the other half of the conjunction. Adding "reviewer" to the marker list would have
        made this route out on a single word.
        """
        assert route("Initials of the reviewer", form="oncology follow up").route is UNCERTAIN
        assert route("Initials of the reviewer", form="data management review").route is (
            OPERATIONAL
        )


# ======================================================================================
# Negative safeguards: what must never leave clinical retrieval
# ======================================================================================


class TestGovernedClinicalContentIsNeverRoutedOut:
    @pytest.mark.parametrize(
        "label",
        [
            "Participant identifier",
            "Participant ID",
            "Subject identifier",
            "Date of birth",
            "Visit date",
            "Assessment date",
            "Specimen collection date and time",
            "Sample collection time",
            "Vaccine administration date",
            "Date of vaccination",
            "Concomitant medication name",
            "Adverse event outcome",
            "Serious adverse event status",
            "Pregnancy status",
            "Treatment allocation",
            "Randomisation number",
            "Oral body temperature",
            "Systolic blood pressure",
            "Informed consent form signed?",
        ],
    )
    def test_it_is_not_routed_to_operational(self, label) -> None:
        assert route(label).route is not OPERATIONAL

    @pytest.mark.parametrize(
        "label",
        [
            "Participant identifier",
            "Date of birth",
            "Vaccine administration date",
            "Adverse event outcome",
            "Treatment allocation",
        ],
    )
    def test_it_stays_in_clinical_retrieval_inside_an_operational_form(self, label) -> None:
        """A participant identifier in a sign-off form is still a participant identifier."""
        assert route(label, form="product request and sign off").route is CLINICAL

    def test_a_governed_consent_proposition_survives_operational_wording(self) -> None:
        """The information itself is part of the governed study record (DL-084)."""
        decision = route(
            "Has the participant signed the consent form, and is that consent still valid?",
            form="product request and sign off",
        )
        assert decision.route is not OPERATIONAL

    def test_the_clinical_anchor_is_a_veto_and_not_a_tie_breaker(self) -> None:
        """Operational evidence plus a governed anchor is `uncertain`, never operational."""
        decision = route("Date CRF confirmed clean for the adverse event log")
        assert decision.route is UNCERTAIN
        assert decision.rule_id == "SCOPE-R04"

    def test_an_anchor_never_upgrades_a_clinical_field_to_operational(self) -> None:
        assert route("Adverse event outcome").route is CLINICAL

    @pytest.mark.parametrize(
        "label",
        [
            # "update crf" is not "date crf"; "reconsent" is not "consent"; "unlocked" is
            # not "locked"; "discleaned" is not "cleaned".
            "Please reschedule the appointment and update CRF if applicable",
            "Participant has unlocked the diary",
        ],
    )
    def test_a_marker_matching_across_a_word_boundary_is_not_evidence(self, label) -> None:
        """A substring match is an accident, and scope is too consequential to decide on one.

        `update CRF` read as the data-management phrase `date crf` routed a clinical
        eligibility statement out of scope until matching was moved to word boundaries.
        """
        assert route(label).route is not OPERATIONAL

    def test_a_clinical_stem_still_matches_the_words_it_is_a_stem_of(self) -> None:
        """Anchors match at a word start, so `pregnan` catches both forms -- and still does
        not catch `reconsent` from `consent`, which begins mid-word."""
        assert route("Is the participant pregnant?").route is CLINICAL
        assert route("Pregnancy test result").route is CLINICAL
        assert route("Date of re-consent").route is not OPERATIONAL


class TestAdministrativeIntentIsNotEdcOperation:
    """The rule concerns workflow and EDC operation, not every administrative occurrence."""

    @pytest.mark.parametrize(
        "label",
        [
            "Site name",
            "Investigator's comment",
            "Country of enrolment",
            "Study visit number",
            "Reason if Yes was selected",
        ],
    )
    def test_ordinary_study_administration_stays_in_clinical_retrieval(self, label) -> None:
        assert route(label).route is CLINICAL

    def test_the_router_reads_wording_only(self) -> None:
        """Role, domain and intent are absent from the evidence view by construction.

        Routing on the pipeline's own earlier classification would make the decision about
        the guess rather than about the source (DL-084).
        """
        fields = set(ScopeEvidenceView.__dataclass_fields__)
        assert fields == {
            "occurrence_id",
            "form",
            "section",
            "label",
            "description",
            "instruction",
        }


# ======================================================================================
# The marker lists themselves
# ======================================================================================


class TestTheMarkersAreGenericAndNotFittedToOneStudy:
    def test_no_marker_is_a_bare_ambiguous_word(self) -> None:
        """`date`, `name`, `status` and friends must not appear as evidence of anything."""
        for marker in (*STRONG_OPERATIONAL, *WEAK_OPERATIONAL, *OPERATIONAL_CONTEXT):
            assert marker not in AMBIGUOUS_ALONE

    def test_every_strong_marker_is_multi_word(self) -> None:
        """A single word is never sufficient, so nothing sufficient may be a single word."""
        for marker in STRONG_OPERATIONAL:
            assert " " in marker, marker

    def test_every_clinical_anchor_is_a_phrase_or_a_qualified_stem(self) -> None:
        """Bare nouns would veto too much: `vaccine requested by` must still route out."""
        for anchor in CLINICAL_ANCHORS:
            assert " " in anchor or len(anchor) > 6, anchor

    def test_no_marker_names_a_study_form_or_variable(self) -> None:
        forbidden = ("ebov", "bd_", "sc_", "d0_", "d180", "prevacc", "redcap", "ovg-")
        for marker in (
            *STRONG_OPERATIONAL,
            *WEAK_OPERATIONAL,
            *OPERATIONAL_CONTEXT,
            *CLINICAL_ANCHORS,
            *AMBIGUOUS_ALONE,
        ):
            assert not any(token in marker for token in forbidden), marker

    def test_markers_are_lower_case_and_punctuation_free(self) -> None:
        """They are matched against normalised text, so anything else would never fire."""
        for marker in (
            *STRONG_OPERATIONAL,
            *WEAK_OPERATIONAL,
            *OPERATIONAL_CONTEXT,
            *CLINICAL_ANCHORS,
        ):
            assert normalise_scope_text(marker) == marker, marker


class TestNormalisation:
    def test_underscored_form_identifiers_and_punctuated_labels_normalise_alike(self) -> None:
        assert normalise_scope_text("d0_product_request_and_sign_off") == (
            "d0 product request and sign off"
        )
        assert normalise_scope_text("Page locked / Confirmed clean on ") == (
            "page locked confirmed clean on"
        )

    def test_absent_text_normalises_to_nothing(self) -> None:
        assert normalise_scope_text(None) == ""


# ======================================================================================
# Stage-scoped invalidation
# ======================================================================================


class TestRoutingInvalidatesRetrievalAndWhatFollowsIt:
    def test_the_routing_reading_is_in_the_policy_set(self) -> None:
        assert "clinical_scope_routing" in scientific_policy_versions()

    def test_changing_it_leaves_import_typing_and_classification_alone(self) -> None:
        before = scientific_policy_versions()
        after = {**before, "clinical_scope_routing": "clinical-scope-routing-9.9.9"}
        reused = ("normalise", "type", "classify")
        recomputed = ("retrieve", "coverage", "assess", "derive", "transform")
        for stage in reused:
            assert scientific_policy_hash_for(stage, before) == scientific_policy_hash_for(
                stage, after
            ), stage
        for stage in recomputed:
            assert scientific_policy_hash_for(stage, before) != scientific_policy_hash_for(
                stage, after
            ), stage

    def test_the_retrieval_tier_still_inherits_classification(self) -> None:
        assert set(STAGE_POLICY_SCOPE["classify"]) < set(STAGE_POLICY_SCOPE["retrieve"])
