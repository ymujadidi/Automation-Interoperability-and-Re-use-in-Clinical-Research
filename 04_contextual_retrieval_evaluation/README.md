# 04: Evaluation of contextual evidence

This part of the research examined whether context improves the classification of a question, the retrieval
of reference items and the comparison of meaning. The outputs of the procedure were compared with the
assessments of two reviewers, referred to as Reviewer A and Reviewer B.

## Contents

| Path | Contents |
|---|---|
| [`src/ovg_crf_mapper/evaluation/`](../src/ovg_crf_mapper/evaluation/) | Measures of agreement, classification, retrieval and calibration, and the partition of cases |
| [`src/ovg_crf_mapper/experiments/context_first_v1/`](../src/ovg_crf_mapper/experiments/context_first_v1/) | Implementation of the staged evaluation |
| [`scripts/`](../scripts/) | Commands for each stage |
| [`docs/CONTEXT_FIRST_METHOD.md`](../docs/CONTEXT_FIRST_METHOD.md) | Conditions, settings and order of the stages |
| [`config/context_first_v1_sources.json`](../config/context_first_v1_sources.json) | Template for the list of source forms |
| [`experiments/wfs_125_execution_recovery_v1/`](../experiments/wfs_125_execution_recovery_v1/) | Scoring of the 125-record study |

## Methodological points

**Agreement is reported for each dimension.** The dimensions are not averaged. Concept and temporal frame can
often be assessed from CRF metadata, whereas subject and applicability often cannot. A mean would combine
quantities that do not have the same meaning.

**D4q has a conditional denominator.** It is assessed only where the reference judgement for D4 is
`incompatible`. Other pairs are recorded as `not_applicable` and are excluded from the denominator.

**Disagreement and insufficient evidence are retained.** A case for which the reviewers did not assign a
value is not scored as though a value had been assigned.

## Running the evaluation

The commands are given in [`docs/CONTEXT_FIRST_METHOD.md`](../docs/CONTEXT_FIRST_METHOD.md#running-the-stages).
They require the reference model, the source forms and the completed reviews, which are not distributed.
Their format is described in [`docs/INPUT_FORMATS.md`](../docs/INPUT_FORMATS.md).
