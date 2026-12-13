# Data dictionary

## Input to the model

| Field | Contents |
|---|---|
| `pair_id` | Identifier of the pair, without meaning |
| `candidate` | Definition of the reference item |
| `renderings.W`, `renderings.F`, `renderings.S` | Text of each condition, with the identifiers of its facts, a checksum and its length |
| `inventory_hash` | Checksum of the facts from which the conditions were prepared |

Reference judgements, reviewer comments, sampling information and responses from other conditions are not included in
these files.

## Fact

| Field | Contents |
|---|---|
| `fact_id` | Identifier, for example `f_0001` |
| `object`, `property`, `value`, `value_type` | The fact and its type |
| `availability` | `present`, `unavailable`, `examined_empty` or `represented_condition` |
| `evidence_category` | `wording`, `containment`, `order`, `value_domain`, `units`, `constraint`, `dependency`, `parent`, `context` or `platform_behaviour` |
| `w_visible`, `fs_visible` | Whether the fact is shown in W, and in F and S |

## Reference judgement

This file is read only by the scoring step.

| Field | Contents |
|---|---|
| `evidence_scope` | Evidence available to the reviewer: `wording` or `full` |
| `D1` to `D6`, and `D4q` | State of each dimension |
| `derived_outcome` | Relation or decision derived from the states |
| `freeze_hash` | Checksum of the imported review |

## Measures

Each row gives the numerator, the denominator, the cases included, the model, the condition, the repetition, the scope
of the reference and, if a measure cannot be estimated, the reason.
