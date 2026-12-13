"""Shared contract foundations.

Every contract is frozen and forbids unknown fields. Frozen because an assertion that can
be mutated after creation cannot be audited; ``extra="forbid"`` because a typo in a
platform adapter must fail loudly rather than vanish into an ignored attribute.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime
from typing import Any, ClassVar

from pydantic import BaseModel, ConfigDict, Field, model_validator

from ovg_crf_mapper.contracts.enums import (
    ActorKind,
    ImportFindingKind,
    ImportWarningSeverity,
    VocabularyAxis,
)
from ovg_crf_mapper.contracts.validation import (
    VocabularyBinding,
    check_binding_matches_active_model,
    current_binding,
    validate_vocabulary_value,
)

__all__ = [
    "Actor",
    "Contract",
    "EvidencePointer",
    "SourceImportWarning",
    "WorkbookValidatedContract",
]


class Contract(BaseModel):
    """Base for all pipeline contracts."""

    model_config = ConfigDict(
        frozen=True,
        extra="forbid",
        str_strip_whitespace=False,
        validate_assignment=True,
        use_enum_values=False,
        ser_json_timedelta="iso8601",
    )


class WorkbookValidatedContract(Contract):
    """Base for contracts carrying workbook-owned vocabulary values.

    Subclasses declare ``__workbook_fields__`` mapping field name to the axis its value
    must belong to. Every declared field is validated against the bound reference model at
    construction, and the resulting binding is retained on the instance.

    Validation runs on every construction, including when re-reading persisted JSON. A
    stored ``vocabulary_binding`` is preserved rather than overwritten, so a value that was
    valid under an older workbook but is not valid under the loaded one surfaces as an
    error with both versions visible, instead of being silently re-blessed.
    """

    #: Field name -> axis. Fields may hold ``str``, ``None``, or a sequence of ``str``.
    __workbook_fields__: ClassVar[Mapping[str, VocabularyAxis]] = {}

    # Populated by the validator below from the bound reference model, never by the caller.
    # Declared with a None default so constructing a contract does not require computing a
    # binding by hand; the validator replaces it before the model is built.
    vocabulary_binding: VocabularyBinding = Field(
        default=None,  # type: ignore[assignment]
        description="Reference model that authorised this contract's vocabulary values.",
        validate_default=False,
    )

    @model_validator(mode="before")
    @classmethod
    def _validate_workbook_owned_values(cls, data: Any) -> Any:
        if not isinstance(data, dict):
            return data

        binding: VocabularyBinding | None = None
        for field_name, axis in cls.__workbook_fields__.items():
            value = data.get(field_name)
            if value is None:
                continue
            values = value if isinstance(value, list | tuple | set | frozenset) else [value]
            for item in values:
                if item is None:
                    continue
                _, binding = validate_vocabulary_value(axis, str(item))

        stored = data.get("vocabulary_binding")
        if stored is None:
            # Every workbook-validated contract carries a binding, even when all of its
            # optional vocabulary fields happen to be unset on this instance.
            data["vocabulary_binding"] = binding if binding is not None else current_binding()
        else:
            # Re-reading a persisted record: its values have just been re-validated against
            # the loaded model, but the binding it carries must also be the loaded model's.
            # Otherwise the record would keep claiming authority from a workbook that did
            # not authorise this load (Stage 2 requirement 13).
            check_binding_matches_active_model(
                stored
                if isinstance(stored, VocabularyBinding)
                else VocabularyBinding.model_validate(stored)
            )
        return data


class Actor(Contract):
    """Who performed an action.

    ``kind`` is load-bearing for governance: statuses the policy marks human-only require
    an actor of kind ``human``. Automation cannot promote its own output
    (design rule 10).
    """

    kind: ActorKind
    identifier: str = Field(min_length=1, description="Username, service name, or run id.")
    display_name: str | None = None


class EvidencePointer(Contract):
    """A traceable pointer to the evidence behind a decision.

    Holds a short quotation, never an inferred paraphrase. ``quote`` is optional because
    some evidence is structural (a datatype, a value-set id) rather than textual.
    """

    side: str = Field(
        description="Which artefact the evidence is drawn from, e.g. 'source' or 'reference'.",
        min_length=1,
    )
    attribute: str = Field(min_length=1, description="Named attribute the evidence came from.")
    quote: str | None = Field(
        default=None,
        description="Verbatim excerpt. Not a paraphrase and not a conclusion.",
    )
    locator: str | None = Field(
        default=None,
        description="Sheet/row/column, file path, or component id permitting audit.",
    )


class SourceImportWarning(Contract):
    """A non-fatal observation recorded during import.

    Findings are evidence, not decoration: ``rule_artifact_status = provided_but_invalid``
    must be accompanied by a ``high`` severity finding rather than silently degrading
    applicability.

    ``kind`` and ``severity`` are separate axes. Kind says what happened — a missing optional
    artefact, an unsupported feature, a source inconsistency. Severity says how much it
    matters. Two findings can share a severity and demand entirely different responses.
    """

    kind: ImportFindingKind
    severity: ImportWarningSeverity
    code: str = Field(min_length=1, description="Stable machine-readable finding code.")
    message: str = Field(min_length=1)
    locator: str | None = Field(
        default=None, description="File, sheet, row, or component the finding concerns."
    )
    original_value: str | None = Field(
        default=None,
        description=(
            "Value as found in the source, where a safe interpretation was applied. Retained "
            "alongside the interpretation so nothing is repaired invisibly."
        ),
    )
    interpreted_value: str | None = Field(
        default=None, description="Value the importer used, where it differs from the source."
    )
    raised_at: datetime | None = None
