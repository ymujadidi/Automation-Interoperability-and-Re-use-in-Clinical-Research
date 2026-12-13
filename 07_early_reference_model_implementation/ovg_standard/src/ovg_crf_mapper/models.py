from typing import Optional

from pydantic import BaseModel


class SourceField(BaseModel):
    variable: str
    form: str
    section: Optional[str] = None
    field_type: str
    label: str  # plain text (HTML stripped)
    label_raw: Optional[str] = None  # original REDCap label, for provenance
    choices: Optional[str] = None
    field_note: Optional[str] = None
    validation: Optional[str] = None
    branching_logic: Optional[str] = None
    identifier: bool = False


class StandardItem(BaseModel):
    standard_id: str
    canonical_name: str
    preferred_label: str
    definition: str
    module: str
    role: str
    domain: str
    domain_secondary: Optional[str] = None
    intent: str
    value_set: str
    datatype: str
    unit: Optional[str] = None
    constraints: Optional[str] = None
    transformation_guidance: Optional[str] = None
    match_pattern: str
    item_status: str
    evidence_basis: str


# Suggestion is NOT hand-modelled field by field. It is whatever the LLM returns,
# AFTER it has passed jsonschema validation against ovg_suggester_output.schema.json.
# Persist it as validated JSON plus provenance.
