"""Split ``SIMPLE_CONDITIONAL_DISPLAY`` into its parts.

The cell has the form ``CONTROL_ITEM,VALUE,MESSAGE``:

    PYREXIA,1,You may only answer in this field if Pyrexia >37.5°C? is answered Yes.

Three things matter and are easy to get wrong:

* The condition tests a **native option code**, never a label. Comparing it to a label later
  would silently fail.
* The message is human guidance and must never be parsed as logic.
* The message frequently contains commas, so only the first two commas separate fields.

Nothing here builds an expression AST. That is Stage 4's job; Stage 3 preserves the raw cell
alongside these structured parts so Stage 4 need not reopen the file.
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field

__all__ = ["InlineCondition", "parse_simple_conditional_display"]


class InlineCondition(BaseModel):
    """One parsed conditional-display cell."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    raw: str = Field(min_length=1, description="The cell exactly as authored.")
    control_item: str | None = Field(
        default=None, description="Item whose value governs this item's display."
    )
    control_value: str | None = Field(
        default=None,
        description="Native option code the control must hold. A code, never a label.",
    )
    message: str | None = Field(
        default=None, description="Guidance shown to the data enterer. Not logic."
    )
    well_formed: bool = Field(
        default=True, description="False where the cell did not have the expected shape."
    )

    @property
    def expresses_equality(self) -> bool:
        """Whether this yields a usable ``control == code`` condition.

        Inline conditional display can express only a single equality. An item whose real
        applicability is more complex carries that complexity only in external rule XML.
        """
        return self.well_formed and bool(self.control_item) and self.control_value is not None


def parse_simple_conditional_display(cell: str | None) -> InlineCondition | None:
    """Split the cell into control item, control value, and message.

    A cell that does not have at least two commas is retained verbatim and flagged as not
    well formed, rather than being coerced into a shape it does not have.
    """
    if not cell or not cell.strip():
        return None

    raw = cell.strip()
    parts = raw.split(",", 2)
    if len(parts) < 2:
        return InlineCondition(raw=raw, well_formed=False)

    control = parts[0].strip() or None
    value = parts[1].strip()
    message = parts[2].strip() if len(parts) > 2 else None

    return InlineCondition(
        raw=raw,
        control_item=control,
        control_value=value or None,
        message=message or None,
        well_formed=bool(control) and bool(value),
    )
