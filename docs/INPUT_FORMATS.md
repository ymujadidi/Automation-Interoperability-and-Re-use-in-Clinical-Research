# Format of the inputs that are not distributed

Some procedures read files that cannot be distributed. This document gives the location and structure
expected for each, so that a reader with authorised access can supply them. Paths are relative to the
repository root. Most of them are ignored by Git, so that a file placed there is not committed by mistake.

## Reference models

| File | Structure |
|---|---|
| `OVG_CRF_Reference_Model_v1_7_RC1_final_YM.xlsx`, or any path given with `--workbook` | Defined by `src/ovg_crf_mapper/reference_model/workbook_schema.py`. An example of the layout can be written with `python scripts/make_synthetic_workbook.py` |
| `07_early_reference_model_implementation/ovg_standard/standard/ovg_vaccine_crf_abstract_standard_v1_1.jsonld` | Defined by `standard.py` in the same implementation |

## Source forms

| File | Structure |
|---|---|
| `instrument.csv` | A REDCap data dictionary as downloaded from REDCap, with the standard column headings |
| `openclinica_crf_a.xls`, `openclinica_crf_b.xls` | OpenClinica 3 CRF templates with the sheets `CRF`, `Sections`, `Groups` and `Items` |
| The file named by the environment variable `OVG_SOURCE_DICTIONARY` | A REDCap data dictionary, used by the two projection scripts |
| The files listed in `config/context_first_v1_sources.json` | REDCap data dictionaries or OpenClinica 3 CRF templates. Each entry also states the study, the lineage and whether the form was used during development |
| The files listed in `experiments/ch5_llm_semantics/retrospective_reanalysis.yaml` | Twelve OpenClinica 3 CRF templates and a directory of REDCap data dictionaries |

The names `openclinica_crf_a.xls` and similar are neutral. They replace the original study file names.

## Reviews used in the staged evaluation

The completed workbooks belong in `data/gold/first_pass_v1_0/`.

| File | Structure |
|---|---|
| `REVIEWER_A_COMPLETED.xlsx`, `REVIEWER_B_COMPLETED.xlsx` | Sheets `Occurrence_Review` and `Semantic_Pair_Review`, with headings in row 2. The columns are listed in `experiments/ch5_llm_semantics/pack_docs/reviewer_workbook_schema.json` |
| `CONTEXT_FIRST_V1_DEVELOPMENT_GOLD_PROVISIONAL_v1_0.xlsx` | Sheets `Occurrence_Gold` and `Semantic_Gold`, with headings in row 1. Case number, source field, the three classifications with their basis and provenance, the reference decision and item, and the state of each dimension |
| `docs/experiments/CONTEXT_FIRST_V1_CASE_ID_LEDGER.csv` | `case_kind`, `case_number`, `reviewer_a_case_id`, `reviewer_b_case_id`. `case_kind` is `occurrence` or `pair` |

`scripts/context_first_v1_migrate_gold.py` reads these files and writes the two reference files used by
Stages C and D to `data/gold/canonical_v1_2/`.

## Final diagnostic

These files belong in `experiments/final_diagnostic_wfs_cross_model/frozen/`. Their SHA-256 values are
checked against `final_diagnostic_experiment_manifest.json` before the run starts.

| File | Structure |
|---|---|
| `final_diagnostic_wfs_classification_inputs.jsonl` | One question on each line: `selection_id` (`Q01` to `Q36`) and the evidence for `W`, `F` and `S` |
| `final_diagnostic_wfs_semantic_inputs.jsonl` | One pair on each line: `pair_id` (`P01` to `P12`) and the evidence for `W`, `F` and `S` |
| `final_diagnostic_classification_gold_frozen.csv` | `selection_id`, and for each of `role`, `domain` and `intent` the columns `gold_<axis>` and `score_<axis>` (`yes` or `no`) |
| `final_diagnostic_semantic_gold_frozen.csv` | `pair_id`, `gold_relation`, `gold_direction`, and the identity and wording of the two questions |

## Supplementary comparison

The first three files belong in `experiments/ch5_supplementary_repository_wfs_v1/`. They are written by the
preparation step of version 1 and read by version 2.

| File | Structure |
|---|---|
| `cohort.csv` | One occurrence on each row, with its identifier, platform, form, question and reviewed classification and routing |
| `candidate_pools.jsonl` | One occurrence on each line, with the reference items and repository occurrences offered to the model |
| `ovg_reference_information_audit.csv` | `reference_item_id`, `preferred_label`, `definition`, `subject`, `observation_mode`, `datatype`, `value_set`, `unit`, `temporal_frame`, `applicability`, `constraints`, `role`, `domain`, `intent`, `provenance_examples`, `notes` |
| `experiments/ch5_llm_semantics/restricted/Ch5_Rapid_Reanalysis_Restricted_References/` | `occurrence_annotations_by_reviewer.jsonl`, `pair_annotations_by_reviewer.jsonl`, `occurrence_source_requests.csv` and `pair_source_requests.csv`, prepared from the completed reviews |
| `experiments/ch5_llm_semantics/work/retrospective/` | The imported source forms, written by `ch5-llm-semantics prepare-authorised-sources` |

## Scoring of the 125-record study

The structure is described in the
[README of that experiment](../experiments/wfs_125_execution_recovery_v1/README.md).

## Chapter 6

The structure is described in the
[README of directory 06](../06_operational_evaluation_and_reuse/README.md).
