# Method of the staged evaluation

The staged evaluation described in Chapter 5 examined whether the context of a question improves its
classification, the retrieval of candidate reference items and the comparison of meaning. This document
sets out the procedure and the settings used. The implementation is in
`src/ovg_crf_mapper/experiments/context_first_v1/`, and the commands are in `scripts/`. The results are
reported in the thesis.

## Stage A: context

Stage A reconstructs the context of each occurrence from its source form. The context consists of the
question, its form and section, the nearest heading, preceding descriptive text, the field note, the
response definition, constraints, and the questions on which its display depends. The amount of context
is bounded:

| Setting | Default |
|---|---|
| Preceding descriptive rows | 3 |
| Neighbouring questions | 1 |
| Parent questions | 4 |
| Characters of descriptive text | 400 |

## Stage B: classification

Each occurrence is classified by procedural role, standards domain and semantic intent. Two factors are
varied: the textual context and the structural information supplied.

| Textual context | Structural information |
|---|---|
| `label_only` | `no_structure` |
| `label_plus_field_name` | `intrinsic_structure` |
| `label_plus_form` | `full_structured_occurrence` |
| `label_plus_form_and_section` | |
| `full_local_context` | |

This gives 15 conditions. Evidence for the procedural role is taken in a fixed order:

| Evidence | Confidence |
|---|---|
| Event or visit | 0.95 |
| Operational scope | 0.90 |
| Form | 0.85 |
| Section | 0.80 |
| Heading | 0.72 |
| Question wording | 0.45 |

A classification by rule is accepted at 0.60 or above, and one from a model at 0.70 or above. Where the
methods disagree, the procedure abstains. The rule for the standards domain requires the domain code to
appear in the evidence in upper case. The outcome `vocabulary_gap` is recorded only by a person or by an
explicit rule, and is never inferred from a failure to classify.

## Reference set

Occurrences and source-reference pairs were selected for review with a fixed seed. Forms were grouped by
lineage, so that versions of the same form could not appear in both the development and the held-out
partition. Two reviewers assessed the cases separately. Each received different case identifiers, and
neither was shown the output of the procedure. The files are prepared and checked with
`context_first_v1_reference_set.py`, `context_first_v1_verify_case_ids.py` and
`context_first_v1_migrate_gold.py`.

## Stage C: retrieval and coverage

Three retrieval conditions are compared:

| Condition | Evidence used |
|---|---|
| R1 | Question wording |
| R2 | Wording and context |
| R3 | Wording, context and structure |

Classification is then added to the score: not at all (C0), from the human reviews (CH), or as assigned by
the procedure (CA). A candidate is scored as a weighted sum:

| Component | Weight |
|---|---|
| Wording | 1.00 |
| Occurrence context | 0.35 |
| Standards domain | 0.30 |
| Structural compatibility | 0.25 |
| Procedural role | 0.20 |
| Semantic intent | 0.20 |

Candidates with equal scores are ordered by their identifier. An occurrence outside clinical scope is
excluded first. Otherwise it is assigned to the highest-ranked reference item if the score reaches the
threshold, and recorded as a potential gap in the reference model if it does not. The threshold is chosen
on the remaining lineages while one lineage is left out in turn.

The occurrences used in this stage are reconstructed from the source forms. The reviews supply only the
reference judgement.

## Stage D: semantic comparison

Stage D assesses a source occurrence against a named reference item on concept (D1), subject (D2),
observation mode (D3), value domain (D4), temporal frame (D5) and applicability (D6). D4q qualifies an
incompatible value domain and is assessed only when D4 is incompatible. D7 is contextual and does not
affect the relation.

The relation is derived from the assessed dimensions by the rules in the reference model. The possible
relations are `conformsTo`, `refines`, `closeMatch` and `doesNotMatch`. Where the evidence is insufficient
the outcome is `abstain`, which is a decision and not a relation.

D-A uses the question wording only. D-B uses the full representation of the occurrence. D-C uses the same
representation, but each dimension is assessed only on the evidence relevant to it. A further condition,
D-D, would have used a language model and was not run. Agreement is calculated for each dimension separately. For D4q the
denominator is the number of pairs for which D4 was incompatible. D7 is not scored.

## Running the stages

```bash
python scripts/context_first_v1.py --experiment context_first_v1 --crf instrument.csv --workbook <workbook> --factorial --out <output.json>
python scripts/context_first_v1_stage_c.py --experiment context_first_v1 --workbook <workbook>
python scripts/context_first_v1_stage_d.py --experiment context_first_v1 --workbook <workbook>
python scripts/context_first_v1_validity_audit.py --experiment context_first_v1 --workbook <workbook>
```

The inputs are described in [`INPUT_FORMATS.md`](INPUT_FORMATS.md). Stages C and D write to
`docs/experiments/` unless `--out` is given. That directory is ignored by Git.
