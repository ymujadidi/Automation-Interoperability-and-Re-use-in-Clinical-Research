# 05: Classification and semantic comparison with a language model

This part of the research examined whether a language model can assist with the classification of questions,
their alignment with the reference model and the discovery of related questions. It also examined whether
the form in which the evidence is presented affects the result.

A language model may propose a classification or a candidate. It does not establish a semantic relation, and
its output requires review.

## Evidence conditions

| Condition | Evidence shown to the model |
|---|---|
| W | The wording of the question |
| F | All available facts about the question, as a flat list |
| S | The same facts, organised by form, section, question, response and constraint |

The cases, candidates, instructions and model are the same in the three conditions. F and S must contain the
same facts, and this is checked before a run.

## Experiments

| Directory in [`experiments/`](../experiments/) | Purpose | Status |
|---|---|---|
| [`ch5_diagnostic_crossplatform_wfs_v1`](../experiments/ch5_diagnostic_crossplatform_wfs_v1/) | Selects a comparable OpenClinica form and REDCap form | Preparation |
| [`final_diagnostic_wfs_cross_model`](../experiments/final_diagnostic_wfs_cross_model/) | Classification and semantic comparison under W, F and S | Executed with `qwen3.5:4b` |
| [`ch5_supplementary_repository_wfs_v2`](../experiments/ch5_supplementary_repository_wfs_v2/) | Classification, alignment and discovery over repository occurrences | Executed with `qwen3.5:4b` |
| [`ch5_supplementary_repository_wfs_v1`](../experiments/ch5_supplementary_repository_wfs_v1/) | First version of the previous experiment | Stopped before completion |
| [`ch5_llm_semantics`](../experiments/ch5_llm_semantics/) | Re-analysis of existing reviews | Designed, not executed |

Versions 1 and 2 of the supplementary comparison cannot be compared, because version 1 was not completed.
Only one model was used in the executed experiments, so they do not show whether the findings apply to other
models. The cases were selected to be informative and do not represent the portfolio as a whole.

## The code

| Path | Contents |
|---|---|
| [`src/ch5_llm_semantics/`](../src/ch5_llm_semantics/) | Construction of the evidence, response schemas, provider interface, scoring and command line |
| [`src/ovg_crf_mapper/classification/`](../src/ovg_crf_mapper/classification/) | Classification by role, domain and intent |
| [`src/ovg_crf_mapper/semantic_comparison/`](../src/ovg_crf_mapper/semantic_comparison/) | Assessment of dimensions, and model assistance |
| [`config/judgement_providers.yaml`](../config/judgement_providers.yaml) | Models compared by `scripts/benchmark_providers.py` |

Prompts, response schemas and vocabularies are stored with each experiment or in its code.

## Running the experiments

The following command uses synthetic cases and a mock provider. It needs neither a model nor a network
connection.

```bash
python scripts/make_synthetic_workbook.py
ch5-llm-semantics demo --workbook synthetic_reference_model.xlsx
```

The executed experiments require [Ollama](https://ollama.com) on the local computer, the model with the digest
given in the README of the experiment, and prepared inputs that are not distributed. The digest is checked
before a run.
