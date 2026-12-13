# Relationship between the thesis and the code

This table relates the methods described in the thesis to their implementation. The final column gives
what is needed to run each part. Inputs that are not distributed are described in
[`docs/INPUT_FORMATS.md`](docs/INPUT_FORMATS.md).

## Chapter 3: form representation

| Method | Implementation | Required to run it |
|---|---|---|
| Export of study data dictionaries | [`00_data_acquisition/code/`](00_data_acquisition/code/) | A REDCap database |
| Form language: forms, sections, questions, response definitions and constraints | [`importer_shared/formlang/`](01_form_representation_and_transformation/importer_shared/) | Nothing further |
| Reconstruction of REDCap instruments | [`redcap_importer/`](01_form_representation_and_transformation/redcap_importer/) | A data dictionary. A synthetic one is included |
| Reconstruction of OpenClinica 3 CRFs | [`openclinica_importer/`](01_form_representation_and_transformation/openclinica_importer/) | A CRF template. A synthetic one can be generated |
| Common representation used in Chapter 5 | `src/ovg_crf_mapper/adapters/`, `normalisation/`, `expressions/` | A source form and the reference model |

## Chapter 4: repository

| Method | Implementation | Required to run it |
|---|---|---|
| Registration, identity, provenance and versions of form designs in Mauro | [`importer_shared/repository/`](01_form_representation_and_transformation/importer_shared/), `formlang-to-mauro/`, `mauro-plugin/` | A Mauro Data Mapper 0.0.3-beta server |
| Review status and governance of semantic links | `src/ovg_crf_mapper/governance/`, `review/`, `persistence/` | The reference model |
| Loading and validation of the reference model | [`src/ovg_crf_mapper/reference_model/`](src/ovg_crf_mapper/reference_model/) | The reference model, or the synthetic workbook |

`src/ovg_crf_mapper/persistence/mauro_client.py` is a separate client for the Mauro interface. It has been
tested only against a substitute for the server.

## Chapter 5: classification and semantic correspondence

| Method | Implementation | Required to run it |
|---|---|---|
| Component eligibility and clinical scope | `src/ovg_crf_mapper/eligibility/`, `scope/` | The reference model and a source form |
| Classification by role, standards domain and intent | `src/ovg_crf_mapper/classification/`, `experiments/context_first_v1/` | The reference model and a source form |
| Candidate retrieval and reference-model coverage | `src/ovg_crf_mapper/retrieval/`, `coverage/` | The reference model and a source form |
| Comparison by dimension and derivation of the relation | `src/ovg_crf_mapper/semantic_comparison/`, `correspondence/` | The reference model and a source form |
| Transformation between value representations | `src/ovg_crf_mapper/transformations/` | The reference model and a source form |
| Staged evaluation, Stages A to D | [`scripts/`](scripts/), described in [`docs/CONTEXT_FIRST_METHOD.md`](docs/CONTEXT_FIRST_METHOD.md) | The reference model, source forms and completed reviews |
| Scoring of the 125-record study | [`wfs_125_execution_recovery_v1/`](experiments/wfs_125_execution_recovery_v1/) | The case records |
| Selection of the diagnostic forms | [`ch5_diagnostic_crossplatform_wfs_v1/`](experiments/ch5_diagnostic_crossplatform_wfs_v1/) | The prepared source packages and reviews |
| Final diagnostic under the W, F and S conditions | [`final_diagnostic_wfs_cross_model/`](experiments/final_diagnostic_wfs_cross_model/) | The prepared inputs, the human reference and Ollama |
| Supplementary comparison on repository occurrences | [`ch5_supplementary_repository_wfs_v2/`](experiments/ch5_supplementary_repository_wfs_v2/) | The prepared cohort, the reviews and Ollama |
| Measures of agreement, retrieval and classification | `src/ovg_crf_mapper/evaluation/` | Nothing further for the unit tests |

## Chapter 6: operational evaluation

| Method | Implementation | Required to run it |
|---|---|---|
| Analysis of recurrence across the study portfolio | [`analysis.py`](06_operational_evaluation_and_reuse/code/analysis.py) | The portfolio metadata, the study register and the study exports |
| Figure 6.2, reported build and validation effort | [`Figure_6_2_OVG_Reported_Effort.R`](06_operational_evaluation_and_reuse/code/Figure_6_2_OVG_Reported_Effort.R) | A CSV file of reported hours |

`analysis.py` is the Python script that the examiners asked to be deposited with the thesis.

## Earlier implementation

[`ovg_standard`](07_early_reference_model_implementation/ovg_standard/) does not correspond to a chapter,
and no result in the thesis was produced with it.
