# Design rules

The source code refers to these rules by number, for example "design rule 6". They follow from the method
described in Chapters 3 and 5.

## Semantic rules

1. Question wording alone does not establish semantic correspondence.
2. Component eligibility, reference-model coverage, candidate retrieval, classification, semantic comparison,
   derivation of the relation and transformation are separate stages.
3. `outOfScope` describes the coverage of a source component. It is not a semantic relation.
4. `doesNotMatch` is a negative relation to a named reference item. It is not used to express uncertainty.
5. `abstain` is a decision outcome. It is not a fifth semantic relation.
6. D1 to D6, and D4q where it applies, determine the relation. D7 is contextual and does not change it.
7. Transformation is separate from correspondence. A semantic link does not show that values can be converted
   safely.
8. A calculated field can be the source of a semantic link. The fields from which it is derived are recorded
   separately.
9. Metadata from the source platform is retained. The common representation is added to it and does not replace
   it.
10. Automated outputs have the status `suggested` or `needs_review`. Only a person can change the status to
    `curated` or `approved`.
11. Confidence is used to select cases for review. It is not a probability of correctness unless calibration has
    been demonstrated.
12. Reference items are not added, removed, merged or redefined automatically.
13. Vocabularies and correspondence rules are read from the reference model and are not repeated in the code.
14. A graph, a similarity score or the output of a language model does not prove semantic equivalence.

## OpenClinica rules files

An OpenClinica 3 CRF can be imported without its rules file.

- The CRF template is required. Any number of rules files may be supplied with it.
- Conditional display defined in the template is read whether or not a rules file is supplied.
- The source record states whether the rules file was `provided_and_parsed`, `not_supplied`, `not_expected` or
  `provided_but_invalid`.
- If no condition is found and no rules file was supplied, the applicability of the item is recorded as
  `not_available`. If the user has declared that no rules file exists, it is recorded as
  `none_encoded_in_supplied_sources`.
- The absence of a rules file is never interpreted as the absence of a condition.

## Implementation rules

- Inputs, settings, the checksum of the reference model and the version of the code are recorded for each run.
- Sampling and evaluation use fixed seeds.
- Participant data are not processed or logged.
- Language models are disabled by default and are accessed through a common interface.
- A language model may propose the state of a dimension with its evidence. It does not select the relation or
  create a transformation rule.
- An invalid input structure stops the run. Missing optional evidence is recorded as missing.

## References of the form DL-nnn

Comments in the source code refer to design decisions by a number such as DL-096. These numbers identify entries
in my development record, which is not distributed. The comment itself states the decision that applies.
