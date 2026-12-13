"""Human review, status transitions, and re-review triggers.

Automation proposes; a person disposes. Two properties are enforced rather than trusted:

* **Automation cannot promote its own output.** The Stage 1 contract already refuses a
  human-only status without a human reviewer; :func:`apply_review` refuses it earlier and
  with a clearer message.
* **A changed reference-model binding or policy invalidates a review.** An assertion approved
  against one workbook is not approved against another, so :func:`assertions_needing_rereview`
  finds them by comparing the stored binding and configuration hash.
"""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum

from pydantic import Field, model_validator

from ovg_crf_mapper.config.settings import GovernancePolicy
from ovg_crf_mapper.contracts.base import Actor, Contract
from ovg_crf_mapper.contracts.enums import ActorKind, AuditEventType, ReviewReason
from ovg_crf_mapper.contracts.governance import AuditEvent, GovernedAssertion
from ovg_crf_mapper.reference_model.indexes import LoadedReferenceModel

__all__ = [
    "RereviewTrigger",
    "ReviewAction",
    "ReviewDecision",
    "ReviewQueue",
    "apply_review",
    "assertions_needing_rereview",
    "build_review_queue",
]


class ReviewAction(StrEnum):
    """What a reviewer did. Pipeline-owned."""

    ACCEPT = "accept"
    AMEND = "amend"
    REJECT = "reject"
    DEFER = "defer"
    REGISTER_GAP = "register_gap"


class RereviewTrigger(StrEnum):
    """Why a previously reviewed assertion must be looked at again."""

    REFERENCE_MODEL_CHANGED = "reference_model_changed"
    CONFIGURATION_CHANGED = "configuration_changed"
    POLICY_CHANGED = "policy_changed"


class ReviewDecision(Contract):
    """One reviewer's decision on one assertion."""

    assertion_id: str = Field(min_length=1)
    action: ReviewAction
    target_status: str = Field(min_length=1)
    rationale: str = Field(min_length=1)
    reviewer: Actor
    reviewed_at: datetime
    amendments: dict[str, object] = Field(
        default_factory=dict,
        description="Field-level changes, recorded before and after in the audit event.",
    )

    @model_validator(mode="after")
    def _an_amendment_names_what_changed(self) -> ReviewDecision:
        if self.action is ReviewAction.AMEND and not self.amendments:
            raise ValueError("an amend decision must name what it changed.")
        return self


class ReviewQueue(Contract):
    """Assertions awaiting review, grouped by why."""

    by_reason: dict[str, tuple[str, ...]] = Field(
        default_factory=dict,
        description="Review reason -> assertion ids. An assertion may appear under several.",
    )
    total: int = 0

    def for_reason(self, reason: ReviewReason) -> tuple[str, ...]:
        return self.by_reason.get(reason.value, ())


def build_review_queue(assertions: tuple[GovernedAssertion, ...]) -> ReviewQueue:
    """Group assertions by their stage-specific review reasons.

    Plan Stage 11 task 3: the queue is built on reasons, not one generic flag, so a curator
    can work through eligibility questions separately from dimension questions.
    """
    grouped: dict[str, list[str]] = {}
    queued: set[str] = set()
    for assertion in assertions:
        for reason in assertion.review_reasons:
            grouped.setdefault(reason.value, []).append(assertion.assertion_id)
            queued.add(assertion.assertion_id)
    return ReviewQueue(
        by_reason={reason: tuple(ids) for reason, ids in sorted(grouped.items())},
        total=len(queued),
    )


def apply_review(
    assertion: GovernedAssertion,
    decision: ReviewDecision,
    *,
    policy: GovernancePolicy | None = None,
) -> GovernedAssertion:
    """Apply a reviewer's decision, appending an audit event.

    Refuses a human-only status from an automated actor before the contract would, so the
    error names the governance rule rather than the field.
    """
    active_policy = policy or GovernancePolicy()

    if (
        decision.target_status in active_policy.human_only_statuses
        and decision.reviewer.kind is not ActorKind.HUMAN
    ):
        raise ValueError(
            f"status {decision.target_status!r} is human-only; automation may propose but "
            "may not persist it (design rule 10)."
        )

    event = AuditEvent(
        event_type=(
            AuditEventType.AMENDED
            if decision.action is ReviewAction.AMEND
            else AuditEventType.REVIEWED
        ),
        at=decision.reviewed_at,
        actor=decision.reviewer,
        detail=f"{decision.action.value}: {decision.rationale}",
        before=(
            {"link_status": assertion.link_status}
            if decision.action is ReviewAction.AMEND
            else None
        ),
        after=(
            {"link_status": decision.target_status, **decision.amendments}
            if decision.action is ReviewAction.AMEND
            else None
        ),
    )

    return assertion.model_copy(
        update={
            "link_status": decision.target_status,
            "reviewed_at": decision.reviewed_at,
            "reviewed_by": decision.reviewer,
            "audit_events": (*assertion.audit_events, event),
            # A reviewed assertion no longer sits in the queue for the reasons that put it
            # there; a new review reason would be added by a fresh run.
            "review_reasons": (),
        }
    )


def assertions_needing_rereview(
    assertions: tuple[GovernedAssertion, ...],
    *,
    model: LoadedReferenceModel,
    config_hash: str,
) -> tuple[tuple[GovernedAssertion, RereviewTrigger], ...]:
    """Find reviewed assertions whose basis has since changed.

    An assertion approved against one workbook is not approved against another. Comparison is
    by **checksum**, not version string: two workbooks may share a version while differing in
    content.
    """
    flagged: list[tuple[GovernedAssertion, RereviewTrigger]] = []
    for assertion in assertions:
        if assertion.reviewed_at is None:
            # Never reviewed, so nothing to re-review; it is still in the ordinary queue.
            continue
        if assertion.reference_model_checksum != model.binding.workbook_checksum:
            flagged.append((assertion, RereviewTrigger.REFERENCE_MODEL_CHANGED))
        elif assertion.config_hash != config_hash:
            flagged.append((assertion, RereviewTrigger.CONFIGURATION_CHANGED))
    return tuple(flagged)
