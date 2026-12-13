"""A synthetic workbook builder for failure-mode tests.

The real workbook is authority and is never modified, so every malformed case — a missing
sheet, a dangling value-set reference, an unknown dimension — is exercised against a small
workbook written here.

The base content mirrors the real workbook's *shape* exactly: same sheets, same column
names, same title row above ``Standard_Items``, same authoring conventions. It is
deliberately tiny in content, so a test that passes because a fixture was permissive is
visible. It is not a substitute for the real workbook, and the loader tests assert against
that file directly.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path

from openpyxl import Workbook

__all__ = ["WORKBOOK_PATH", "base_sheets", "write_workbook"]

#: The real reference workbook, at the repository root.
WORKBOOK_PATH = (
    Path(__file__).resolve().parents[2] / "OVG_CRF_Reference_Model_v1_7_RC1_final_YM.xlsx"
)

Sheet = tuple[tuple[str, ...], tuple[tuple[object | None, ...], ...]]


def base_sheets() -> dict[str, Sheet]:
    """A minimal workbook that loads and validates cleanly."""
    return {
        "Framework_Version": (
            ("version", "date", "status", "change", "author"),
            (
                ("1.6", "2026-08-07", "superseded development redesign", "…", "YFM"),
                (
                    "1.7-RC1",
                    "2026-08-09",
                    "FINAL CONTENT CANDIDATE - HUMAN FREEZE PENDING",
                    "…",
                    "YFM",
                ),
                ("1.7", None, "RESERVED DATED FREEZE", "…", "YFM"),
            ),
        ),
        "Module_Catalogue": (
            (
                "module_code",
                "module",
                "description",
                "applicable_scope",
                "items",
                "indicative_evidence_fields",
            ),
            (
                ("DMG", "Demographics", "Identity and demographics.", "All study types", 2, 100),
                ("VSP", "Vital signs", "Vital signs.", "All study types", 1, 50),
            ),
        ),
        "Standard_Items": (
            (
                "standard_id",
                "module",
                "item_kind",
                "canonical_name",
                "preferred_label",
                "definition",
                "role",
                "domain",
                "domain_secondary",
                "intent",
                "subject",
                "observation_mode",
                "datatype",
                "value_set",
                "unit",
                "temporal_frame",
                "temporal_reference",
                "applicability",
                "value_constraints",
                "external_alignment",
                "transformation_guidance",
                "curation_notes",
                "item_status",
                "evidence_basis",
                "indicative_evidence_fields",
                "evidence_studies",
                "evidence_forms",
                "example_source_fields_indicative",
                "match_pattern",
                "match_pattern_use",
                "dimension_review_status",
            ),
            (
                (
                    "OVG-DMG-003",
                    "DMG",
                    "atomic_reference",
                    "date_of_birth",
                    "Date of birth",
                    "Participant date of birth.",
                    "screening",
                    "DM",
                    None,
                    "demographics",
                    "participant",
                    "administrative",
                    "date",
                    "OVG-VS-DATE",
                    None,
                    "not_applicable",
                    None,
                    "Where date of birth is collected.",
                    "Date value.",
                    "CDASH BRTHDTC",
                    "TR-012 DOB+ref date -> age.",
                    None,
                    "authored",
                    "dataset_derived",
                    161,
                    100,
                    30,
                    "…",
                    r"date of birth|\bdob\b",
                    "evidence_only",
                    "reviewed_1.7_rc1",
                ),
                (
                    "OVG-DMG-004",
                    "DMG",
                    "derived_reference",
                    "age",
                    "Age",
                    "Age at assessment or derived age.",
                    "screening",
                    "DM",
                    None,
                    "demographics",
                    "participant",
                    "not_defining",
                    "decimal",
                    "OVG-VS-AGE",
                    "years/months",
                    "relative_to_event",
                    "Age at a stated reference date",
                    "…",
                    "Numeric age.",
                    "CDASH AGE/AGEU",
                    "TR-012.",
                    None,
                    "authored",
                    "dataset_derived",
                    556,
                    112,
                    51,
                    "…",
                    r"\bage\b",
                    "evidence_only",
                    "reviewed_1.7_rc1",
                ),
                (
                    "OVG-VSP-008",
                    "VSP",
                    "derived_reference",
                    "vital_sign_toxicity_grade",
                    "Vital sign toxicity grade",
                    "Derived toxicity grade for a vital sign.",
                    "baseline",
                    "VS",
                    None,
                    "safety_monitoring",
                    "participant",
                    "calculated",
                    "integer",
                    "OVG-VS-GRADE-0-4",
                    None,
                    "not_applicable",
                    None,
                    "…",
                    "Grade 0-4.",
                    None,
                    "TR-016.",
                    None,
                    "authored",
                    "dataset_derived",
                    36,
                    10,
                    5,
                    "…",
                    r"toxicity grade",
                    "evidence_only",
                    "reviewed_1.7_rc1",
                ),
            ),
        ),
        "Classification_Vocab": (
            (
                "axis",
                "value",
                "definition",
                "unit_of_assignment",
                "role_in_semantic_linking",
                "adjudication_note",
            ),
            (
                ("role", "screening", "Pre-enrolment.", "occurrence", "context only", "…"),
                ("role", "baseline", "Baseline.", "occurrence", "context only", "…"),
                # Present because the classification policy names them (DL-053): the
                # fixture must carry the vocabulary the default configuration references,
                # or fail-closed validation reports a fixture gap as a policy error.
                ("role", "vaccination", "Vaccine administration.", "occurrence", "…", "…"),
                ("domain", "EX", "Exposure", "occurrence", "context only", "…"),
                ("domain", "DM", "Demographics", "occurrence", "context only", "…"),
                ("domain", "VS", "Vital Signs", "occurrence", "context only", "…"),
                ("intent", "demographics", "Who the participant is.", "occurrence", "…", "…"),
                ("intent", "safety_monitoring", "Safety.", "occurrence", "…", "…"),
            ),
        ),
        "Value_Sets": (
            ("value_set_id", "name", "values", "use", "mapping_notes"),
            (
                ("OVG-VS-YESNO", "Yes/No", "Yes; No", "Indicator", "Map by label."),
                ("OVG-VS-DATE", "Date", "ISO 8601 date (YYYY-MM-DD)", "Date fields", "…"),
                ("OVG-VS-AGE", "Age", "decimal", "Age", "Record unit."),
                (
                    "OVG-VS-GRADE-0-4",
                    "Toxicity grade",
                    "Grade 0; Grade 1; Grade 2; Grade 3; Grade 4",
                    "Graded severity",
                    "…",
                ),
            ),
        ),
        "Dimensions": (
            (
                "dimension",
                "name",
                "reference_property",
                "adjudicator_verdicts",
                "verdict_meaning",
                "role_in_correspondence",
                "typical_evidence",
            ),
            (
                (
                    "D1",
                    "Concept",
                    "definition",
                    "same | source_narrower | overlapping | different | unknown",
                    "…",
                    "Defining.",
                    "judgement",
                ),
                (
                    "D2",
                    "Subject",
                    "subject",
                    "same | different | unknown",
                    "…",
                    "Defining.",
                    "profile",
                ),
                (
                    "D3",
                    "Observation mode",
                    "observation_mode",
                    "compatible | incompatible | unknown",
                    "…",
                    "Defining.",
                    "ch3",
                ),
                (
                    "D4",
                    "Value domain",
                    "datatype + value_set",
                    "equivalent | source_more_granular | source_restricted "
                    "| incompatible | unknown",
                    "…",
                    "Defining.",
                    "ch3",
                ),
                (
                    "D5",
                    "Temporal frame",
                    "temporal_frame",
                    "same | source_narrower | different | not_applicable | unknown",
                    "…",
                    "Defining.",
                    "ch3",
                ),
                (
                    "D6",
                    "Applicability",
                    "applicability",
                    "same | source_narrower | different | unknown",
                    "…",
                    "Defining.",
                    "profile",
                ),
                (
                    "D7",
                    "Usage context",
                    "role + domain + intent",
                    "aligned | different | unknown",
                    "…",
                    "Retrieval/analysis only.",
                    "classification",
                ),
                (
                    "D4q",
                    "Decisive value-domain mismatch",
                    "conditional qualifier to D4",
                    "yes | no | unknown | not_applicable",
                    "…",
                    "Auxiliary to D4.",
                    "ch3",
                ),
            ),
        ),
        "Correspondence_Rules": (
            (
                "relation_or_outcome",
                "type",
                "D1",
                "D2",
                "D3",
                "D4",
                "D4_decisive_mismatch",
                "D5",
                "D6",
                "additional_rule",
                "unknown_handling",
                "logic_expression",
            ),
            (
                (
                    "conformsTo",
                    "correspondence",
                    "same",
                    "same",
                    "compatible",
                    "equivalent",
                    "not_applicable",
                    "same or not_applicable",
                    "same",
                    "…",
                    "Any unknown -> abstain.",
                    'D1="same" AND D2="same"',
                ),
                (
                    "refines",
                    "correspondence",
                    "same or source_narrower",
                    "same",
                    "compatible",
                    "equivalent or source_more_granular or source_restricted",
                    "not_applicable",
                    "same or source_narrower or not_applicable",
                    "same or source_narrower",
                    "…",
                    "…",
                    "NARROWING_PRESENT=TRUE",
                ),
                (
                    "closeMatch",
                    "correspondence",
                    "same or source_narrower or overlapping",
                    "same",
                    "compatible or incompatible",
                    "equivalent/source_more_granular/source_restricted/incompatible",
                    "no or not_applicable",
                    "same/source_narrower/different/not_applicable",
                    "same/source_narrower/different",
                    "…",
                    "…",
                    "KNOWN_MISMATCH_OR_OVERLAP=TRUE",
                ),
                (
                    "doesNotMatch",
                    "correspondence",
                    "any",
                    "any",
                    "any",
                    "any",
                    "any",
                    "any",
                    "any",
                    "…",
                    "…",
                    'D1="different" OR D2="different"',
                ),
                (
                    "abstain",
                    "decision_outcome",
                    "insufficiently known",
                    "insufficiently known",
                    "insufficiently known",
                    "insufficiently known",
                    "unknown where relevant",
                    "insufficiently known",
                    "insufficiently known",
                    "…",
                    "…",
                    "REQUIRED_UNKNOWN_PRESENT=TRUE",
                ),
            ),
        ),
        "Transformation_Rules": (
            (
                "rule_id",
                "transform_kind",
                "source",
                "target",
                "rule",
                "applicability",
                "preconditions",
                "precondition_evidence",
                "reversible",
                "information_loss",
                "risk",
                "rule_status",
            ),
            (
                (
                    "TR-012",
                    "derivation",
                    "Date of birth + reference date",
                    "Age",
                    "Calculate age.",
                    "Where age is required.",
                    "DOB present.",
                    "ch3",
                    "no",
                    "yes",
                    "Medium",
                    "active",
                ),
                (
                    "TR-015",
                    "derivation",
                    "Extended ordinal severity scale",
                    "OVG-VS-SEV-3",
                    "Candidate collapse.",
                    "DEVELOPMENT BOUNDARY.",
                    "Adjudicator establishes …",
                    "judgement",
                    "no",
                    "yes",
                    "Medium",
                    "development_boundary_not_frozen",
                ),
                (
                    "TR-016",
                    "derivation",
                    "Measured vital sign",
                    "OVG-VS-GRADE-0-4",
                    "Apply the grading profile.",
                    "Only where the profile is known.",
                    "Grading profile available.",
                    "profile",
                    "no",
                    "yes",
                    "High",
                    "active",
                ),
            ),
        ),
        "Semantic_Link_Types": (
            ("axis", "value", "direction", "meaning", "authority_required"),
            (
                ("1 correspondence", "conformsTo", "source > reference", "…", "curated/approved"),
                ("1 correspondence", "refines", "source > reference", "…", "curated/approved"),
                ("1 correspondence", "closeMatch", "source > reference", "…", "suggested allowed"),
                ("1 correspondence", "doesNotMatch", "source > reference", "…", "curated/approved"),
                ("2 transformation", "none", "source > reference", "…", "-"),
                ("2 transformation", "normalisesTo", "source > reference", "…", "curated"),
                ("2 transformation", "canDerive", "source > reference", "…", "curated"),
                ("2 transformation", "noSafeTransform", "source > reference", "…", "curated"),
                ("2 transformation", "unknown", "source > reference", "…", "needs_review"),
                ("3 provenance", "derivedFrom", "source > source", "…", "curated/approved"),
            ),
        ),
        "Decision_Outcomes": (
            ("stage", "outcome", "meaning", "denominator"),
            (
                ("0 component typing", "notApplicable", "Not a linkable component.", "typing"),
                ("1 model coverage", "outOfScope", "No plausible reference item.", "coverage"),
                ("2 pair adjudication", "assert", "A relation was assigned.", "correspondence"),
                ("2 pair adjudication", "abstain", "Evidence insufficient.", "abstention"),
            ),
        ),
        "Item_Statuses": (
            ("item_status", "meaning"),
            (
                ("authored", "Defined in the reference model."),
                ("draft", "Proposed."),
                ("curated", "Reviewed."),
                ("approved", "Approved for operational use."),
                ("deprecated", "Superseded."),
            ),
        ),
        "Link_Statuses": (
            ("link_status", "meaning"),
            (
                ("suggested", "Generated; not authoritative."),
                ("needs_review", "Requires curator attention."),
                ("curated", "A curator accepted it."),
                ("approved", "Approved for operational reuse."),
                ("rejected", "Reviewed and rejected."),
                ("deprecated", "No longer recommended."),
            ),
        ),
        "Source_Profile_Mapping": (
            (
                "canonical_attribute",
                "semantic purpose",
                "REDCap source",
                "OpenClinica 3 source",
                "normalisation / caution",
            ),
            (
                ("source_form", "Form identity", "Form Name", "CRF_NAME", "Retain native id."),
                ("source_text", "Question text", "Field Label", "LEFT_ITEM_TEXT", "…"),
            ),
        ),
        "Scope_and_Use_Guidance": (
            ("Step / section", "Guidance"),
            (
                ("Purpose", "A versioned reference for recurring collection concepts."),
                ("Scope boundary", "Not a replacement for CDISC."),
            ),
        ),
        "Coverage_Gap_Decisions": (
            (
                "evidence / gap",
                "development evidence",
                "decision",
                "reference item(s) / handling",
                "rationale",
            ),
            (
                ("Prior vaccination dose count", "23 fields", "ADD", "OVG-VHX-004", "…"),
                (
                    "CRF lock/clean",
                    "operational metadata",
                    "KEEP OUT",
                    "repository provenance",
                    "…",
                ),
            ),
        ),
    }


def write_workbook(
    directory: Path,
    *,
    name: str = "reference_model.xlsx",
    sheets: Mapping[str, Sheet] | None = None,
    drop_sheets: Iterable[str] = (),
    drop_columns: Mapping[str, set[str]] | None = None,
    empty_sheets: Iterable[str] = (),
    title_rows: Mapping[str, int] | None = None,
    asterisk_sheets: Iterable[str] = (),
    blank_row_sheets: Iterable[str] = (),
    replace_rows: Mapping[str, Sequence[Sequence[object | None]]] | None = None,
    append_rows: Mapping[str, Sequence[Sequence[object | None]]] | None = None,
) -> Path:
    """Write a synthetic workbook, optionally malformed in one specific way."""
    content = dict(sheets or base_sheets())
    drop_columns = drop_columns or {}
    title_rows = dict(title_rows or {})
    # Standard_Items carries a title row in the real workbook; keep that by default.
    title_rows.setdefault("Standard_Items", 1)
    replace_rows = replace_rows or {}
    append_rows = append_rows or {}

    workbook = Workbook()
    workbook.remove(workbook.active)

    for sheet_name, (columns, rows) in content.items():
        if sheet_name in set(drop_sheets):
            continue
        worksheet = workbook.create_sheet(sheet_name)
        if sheet_name in set(empty_sheets):
            continue

        for _ in range(title_rows.get(sheet_name, 0)):
            worksheet.append([f"{sheet_name} — title row, not a header"])

        dropped = drop_columns.get(sheet_name, set())
        keep = [index for index, column in enumerate(columns) if column not in dropped]
        header = [columns[index] for index in keep]
        if sheet_name in set(asterisk_sheets):
            header = [f"{column}*" for column in header]
        worksheet.append(header)

        body: Sequence[Sequence[object | None]] = replace_rows.get(sheet_name, rows)
        for row in [*body, *append_rows.get(sheet_name, ())]:
            worksheet.append([row[index] if index < len(row) else None for index in keep])
        if sheet_name in set(blank_row_sheets):
            worksheet.append([None] * len(header))

    path = directory / name
    workbook.save(path)
    workbook.close()
    return path
