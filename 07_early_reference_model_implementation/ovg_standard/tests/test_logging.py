from __future__ import annotations

import logging

from ovg_crf_mapper.logging_config import configure_logging, field_label
from ovg_crf_mapper.models import SourceField


def test_configure_logging_sets_level() -> None:
    configure_logging("DEBUG")
    assert logging.getLogger().level == logging.DEBUG


def test_field_label_truncates_long_labels() -> None:
    field = SourceField(
        variable="x",
        form="demo",
        field_type="text",
        label="A" * 80,
    )
    rendered = field_label(field)
    assert rendered.startswith("demo/x")
    assert "..." in rendered
