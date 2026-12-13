"""Shared fixtures.

Note that no fixture binds a reference model globally. Binding is opt-in per test, so a
test that forgets to bind one fails closed exactly as production would.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime

import pytest

from ovg_crf_mapper.contracts.base import Actor
from ovg_crf_mapper.contracts.enums import ActorKind
from ovg_crf_mapper.contracts.validation import ReferenceModelValidator, use_reference_model
from tests.support.fake_validator import FakeReferenceModelValidator


@pytest.fixture
def validator() -> FakeReferenceModelValidator:
    return FakeReferenceModelValidator()


@pytest.fixture
def bound_model(
    validator: FakeReferenceModelValidator,
) -> Iterator[ReferenceModelValidator]:
    """Bind the fake reference model for the duration of one test."""
    with use_reference_model(validator) as bound:
        yield bound


@pytest.fixture
def automated_actor() -> Actor:
    return Actor(kind=ActorKind.AUTOMATED, identifier="pipeline-run-1")


@pytest.fixture
def human_actor() -> Actor:
    return Actor(kind=ActorKind.HUMAN, identifier="curator@ovg", display_name="A Curator")


@pytest.fixture
def now() -> datetime:
    return datetime(2026, 8, 20, 12, 0, tzinfo=UTC)
