"""The D1-only view of a pair, and the allowlist that keeps other dimensions out of it.

D1 asks one question: *what proposition is being collected?* The workbook says so itself —
``Dimensions.reference_property`` for D1 is ``definition + concept identity``.

The failure mode this module exists to prevent is D1 quietly re-deciding another dimension. A
source field reading "Fever in the last 7 days" and a reference item reading "Fever occurrence"
differ, but the difference is **temporal frame**, and it belongs to D5. If D1 also reports it,
the same fact is counted twice and a `closeMatch` becomes a `doesNotMatch` on double-counted
evidence.

So the D1 view is built by an **allowlist**, not by redaction. A field is present because it
was named here, and the fields that carry another dimension's evidence were never named:

============================  ==========================================================
Reference field               Dimension that owns it
============================  ==========================================================
``subject``                   D2
``observation_mode``          D3
``datatype``, ``value_set``,  D4
``unit``, ``value_constraints``
``temporal_frame``,           D5
``temporal_reference``
``applicability``             D6
``role``, ``domain``,         D7
``intent``
============================  ==========================================================

None of them appear on :class:`ConceptEvidence`, and
:func:`assert_no_other_dimension_fields` fails loudly if one is ever added.

The definition *prose* may of course mention timing or a subject — it is the workbook's own
account of the concept and D1's declared reference property. The rule is about **fields**, not
about words: D1 never reads a structured value another dimension is responsible for comparing.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from ovg_crf_mapper.reference_model.models import StandardItem

__all__ = [
    "CONCEPT_EVIDENCE_VERSION",
    "FIELDS_OWNED_BY_OTHER_DIMENSIONS",
    "ConceptEvidence",
    "ConceptSourceView",
    "assert_no_other_dimension_fields",
    "build_concept_evidence",
    "concept_terms",
    "is_concept_bearing_instruction",
    "normalise_concept_text",
]

CONCEPT_EVIDENCE_VERSION = "d1-concept-evidence-1.0.0"

#: Reference-item fields D1 may never read, and the dimension that owns each. Asserted
#: against :class:`ConceptEvidence` by a test, so adding one of these to the view breaks the
#: build rather than quietly double-counting evidence.
FIELDS_OWNED_BY_OTHER_DIMENSIONS: dict[str, str] = {
    "subject": "D2",
    "observation_mode": "D3",
    "datatype": "D4",
    "value_set": "D4",
    "unit": "D4",
    "value_constraints": "D4",
    "temporal_frame": "D5",
    "temporal_reference": "D5",
    "applicability": "D6",
    "role": "D7",
    "domain": "D7",
    "domain_secondary": "D7",
    "intent": "D7",
}

_TAG = re.compile(r"<[^>]+>")
_WHITESPACE = re.compile(r"\s+")
_NON_WORD = re.compile(r"[^a-z0-9 ]+")

#: Leading imperatives that scaffold a prompt without naming the concept. Stripped from the
#: front only: "indicate whether fever was present" keeps "whether ... present", which is the
#: concept-bearing part.
_PROMPT_SCAFFOLD = (
    "please",
    "kindly",
    "enter",
    "record",
    "report",
    "select",
    "choose",
    "tick",
    "check",
    "provide",
    "specify",
    "indicate",
    "state",
    "give",
    "input",
    "complete",
)

#: Instruction text that explains *how to fill the box* rather than *what is being asked*.
#: An instruction matching any of these is not concept-bearing and is left out of the view.
_FORMATTING_INSTRUCTION = (
    "dd/mm",
    "dd-mm",
    "yyyy",
    "mm/dd",
    "decimal place",
    "decimal places",
    "tick one",
    "tick all",
    "select one",
    "select all",
    "check one",
    "check all",
    "one box",
    "use capital",
    "block capitals",
    "leave blank",
    "free text",
    "max characters",
    "maximum characters",
    "characters only",
    "numeric only",
    "digits only",
    "format:",
)


def normalise_concept_text(text: str | None) -> str:
    """Comparison form of a concept-bearing string.

    HTML out, scaffolding verbs off the front, punctuation and case flattened. Never stored
    in place of the original: the evidence pointers quote the authored text, and this form
    exists only so two strings can be compared.
    """
    if not text:
        return ""
    plain = _TAG.sub(" ", text)
    plain = plain.replace("&nbsp;", " ").replace("&amp;", "and")
    plain = _NON_WORD.sub(" ", plain.casefold())
    plain = _WHITESPACE.sub(" ", plain).strip()

    # Strip leading scaffolding repeatedly: "please enter date of birth" -> "date of birth".
    changed = True
    while changed:
        changed = False
        for verb in _PROMPT_SCAFFOLD:
            if plain == verb:
                return ""
            if plain.startswith(verb + " "):
                plain = plain[len(verb) + 1 :]
                changed = True
    return plain.strip()


def concept_terms(*texts: str | None) -> tuple[str, ...]:
    """Distinct normalised concept terms from the given strings, longest first.

    Order matters to the rules: the longest term is the most specific statement of the
    concept, and a rule that matches on a two-word fragment when a five-word term was
    available has matched the wrong thing.
    """
    seen: dict[str, None] = {}
    for text in texts:
        term = normalise_concept_text(text)
        if term:
            seen.setdefault(term, None)
    return tuple(sorted(seen, key=lambda term: (-len(term), term)))


def is_concept_bearing_instruction(instruction: str | None) -> bool:
    """Whether an instruction says what is being asked rather than how to type it.

    Conservative in the direction of exclusion. A formatting instruction admitted into the
    concept view is noise that a rule might match on; a concept-bearing instruction excluded
    costs a rule a chance to fire, and the fallback for that is `unknown`, which is safe.
    """
    if not instruction:
        return False
    lowered = instruction.casefold()
    if any(marker in lowered for marker in _FORMATTING_INSTRUCTION):
        return False
    return len(normalise_concept_text(instruction)) >= 8


@dataclass(frozen=True)
class ConceptSourceView:
    """The source side of a D1 comparison. Text only.

    Built from the source occurrence by :func:`build_concept_evidence`, and deliberately
    carrying no datatype, no value domain, no unit and no gating expression — those are D4's
    and D6's evidence, and a concept comparator that reads them is comparing something else.
    """

    occurrence_id: str
    #: Displayed question text, verbatim. Quoted in evidence pointers.
    question_text: str | None = None
    #: Instruction, included only where it is concept-bearing.
    instruction: str | None = None
    description: str | None = None
    #: The source field identifier. Used only by the governed-alias rule, and only against
    #: an external standard's variable name declared by the reference item — never as a
    #: study-specific naming convention.
    component_id: str | None = None

    @property
    def terms(self) -> tuple[str, ...]:
        return concept_terms(self.question_text, self.description, self.instruction)

    @property
    def primary_term(self) -> str:
        return normalise_concept_text(self.question_text) or (self.terms[0] if self.terms else "")

    @property
    def has_text(self) -> bool:
        return bool(self.terms)


@dataclass(frozen=True)
class ConceptEvidence:
    """Everything D1 may look at, for one pair.

    The allowlist. Every field here is either source text or one of the workbook's three
    concept properties — preferred label, canonical name, definition — plus ``item_kind``,
    which is the workbook's own statement of what *kind* of proposition the item records
    (``derived_reference``, ``abstract_parent``, and so on). ``external_alignment`` is the
    governed alias column.
    """

    source: ConceptSourceView
    standard_id: str
    preferred_label: str
    canonical_name: str
    definition: str
    item_kind: str
    external_alignment: str | None = None
    evidence_version: str = CONCEPT_EVIDENCE_VERSION

    @property
    def reference_terms(self) -> tuple[str, ...]:
        return concept_terms(self.preferred_label, self.canonical_name.replace("_", " "))

    @property
    def reference_term(self) -> str:
        return normalise_concept_text(self.preferred_label)

    @property
    def definition_normalised(self) -> str:
        return normalise_concept_text(self.definition)

    @property
    def alignment_tokens(self) -> frozenset[str]:
        """Governed external variable names this item declares alignment to.

        ``-`` means the workbook declares none, and is returned as an empty set rather than
        as a token: an item aligned to nothing must not alias-match a source field named "-".
        """
        raw = (self.external_alignment or "").strip()
        if not raw or raw == "-":
            return frozenset()
        tokens: set[str] = set()
        for chunk in re.split(r"[\s/,;]+", raw):
            token = chunk.strip().casefold()
            # Standard names ("CDASH", "SDTM") identify the vocabulary, not the variable.
            if len(token) >= 3 and token not in {"cdash", "sdtm", "fda", "taug", "vax", "who"}:
                tokens.add(token)
        return frozenset(tokens)


def build_concept_evidence(source: ConceptSourceView, item: StandardItem) -> ConceptEvidence:
    """Assemble the D1 view for one pair, naming every field explicitly.

    Written as an explicit constructor rather than a copy of the item so that adding a field
    to :class:`StandardItem` cannot widen what D1 sees. Widening D1's evidence has to be a
    decision someone made here, in the open.
    """
    return ConceptEvidence(
        source=source,
        standard_id=item.standard_id,
        preferred_label=item.preferred_label,
        canonical_name=item.canonical_name,
        definition=item.definition,
        item_kind=item.item_kind,
        external_alignment=item.external_alignment,
    )


def assert_no_other_dimension_fields() -> None:
    """Fail if the D1 view has grown a field another dimension owns.

    Called by the test suite. The check is cheap and the failure it prevents is not: a D4
    value-set difference reported as a D1 concept difference would look, in a manifest, like
    a legitimate `doesNotMatch`.
    """
    present = set(ConceptEvidence.__dataclass_fields__) | set(
        ConceptSourceView.__dataclass_fields__
    )
    trespassing = sorted(present & set(FIELDS_OWNED_BY_OTHER_DIMENSIONS))
    if trespassing:
        owners = ", ".join(
            f"{name} (owned by {FIELDS_OWNED_BY_OTHER_DIMENSIONS[name]})" for name in trespassing
        )
        raise AssertionError(
            "the D1 concept view must not carry evidence another dimension compares: " + owners
        )
