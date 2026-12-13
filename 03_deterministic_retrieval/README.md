# 03: Deterministic retrieval and correspondence

This part of the implementation identifies candidate reference items for a question and derives the
semantic relation from assessed dimensions. It uses rules only. No language model is involved.

## The code

| Path in [`src/ovg_crf_mapper/`](../src/ovg_crf_mapper/) | Contents |
|---|---|
| `eligibility/` | Whether a component can be the source of a semantic link |
| `scope/` | Whether a component is within clinical scope |
| `retrieval/` | Retrieval and ranking of candidate reference items |
| `coverage/` | Whether the reference model contains an item for the component |
| `semantic_comparison/` | Assessment of each dimension |
| `correspondence/` | Derivation of the relation from the assessed dimensions |

The stages are assessed separately. An ineligible component is different from an occurrence for which the
reference model has no suitable item, and neither is a retrieval failure.

## Derivation of the relation

Six dimensions are assessed for a source occurrence and a named reference item: concept (D1), subject (D2),
observation mode (D3), value domain (D4), temporal frame (D5) and applicability (D6). Where D4 is
incompatible, D4q records a further qualification. D7 is contextual and does not affect the relation.

The relation is derived from these states by the rules in the reference model. It is one of `conformsTo`,
`refines`, `closeMatch` or `doesNotMatch`. If the evidence is insufficient the outcome is `abstain`, which
is a decision and not a semantic relation.

Retrieval returns candidates in order of their score. The score does not establish a relation, and no
similarity threshold is used in this stage.

## Running the procedure

The reference model and a source form are required. The complete procedure is run with one command, or each
stage separately:

```bash
ovg-crf run --help
ovg-crf import redcap --help
ovg-crf classify --help
ovg-crf retrieve --help
ovg-crf assess --help
```

Settings are read from a copy of [`config/settings.example.yaml`](../config/settings.example.yaml). Every
link proposed by the procedure has the status `suggested` or `needs_review`. Only a reviewer can change it
to `curated` or `approved`.

The rules followed by the implementation are given in
[`shared/DESIGN_RULES.md`](../shared/DESIGN_RULES.md).
