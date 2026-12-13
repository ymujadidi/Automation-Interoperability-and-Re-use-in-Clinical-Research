# Automation, Interoperability, and Re-use in Clinical Research

**Yama Farooq Mujadidi**, University of Oxford

This repository contains the research code that accompanies my DPhil thesis, *Automation,
Interoperability, and Re-use in Clinical Research*. It holds the implementations, experimental
procedures and analytical scripts described in the thesis, together with the instructions needed to
install, configure and run them.

The code supports the representation, registration, comparison, classification and re-use of clinical
research form designs. It was written for research. It has not been validated for use in the conduct of
a clinical trial and should not be treated as production software.

The repository provides the procedures that produced the research results. It does not contain the
results, the study material or the reference models. [`DATA_AVAILABILITY.md`](DATA_AVAILABILITY.md)
describes what is absent, and [`REPRODUCIBILITY.md`](REPRODUCIBILITY.md) explains what can be run
without it.

## Contents

| Directory | Contents | Thesis |
|---|---|---|
| [`00_data_acquisition/`](00_data_acquisition/) | Read-only export of data dictionaries from REDCap | Chapter 3 |
| [`01_form_representation_and_transformation/`](01_form_representation_and_transformation/) | Platform-independent representation of form designs, transformation from REDCap and OpenClinica 3, and the two importers for Mauro Data Mapper | Chapters 3 and 4 |
| [`02_reference_model_development/`](02_reference_model_development/) | Loading, validation and governance of the OVG CRF reference model | Chapters 4 and 5 |
| [`03_deterministic_retrieval/`](03_deterministic_retrieval/) | Eligibility, retrieval, coverage and derivation of correspondence by rule | Chapter 5 |
| [`04_contextual_retrieval_evaluation/`](04_contextual_retrieval_evaluation/) | Evaluation of contextual evidence against human review | Chapter 5 |
| [`05_llm_classification_and_retrieval/`](05_llm_classification_and_retrieval/) | Classification and semantic comparison with a language model | Chapter 5 |
| [`06_operational_evaluation_and_reuse/`](06_operational_evaluation_and_reuse/) | Analysis of recurrence across the study portfolio, and the effort figure | Chapter 6 |
| [`07_early_reference_model_implementation/`](07_early_reference_model_implementation/) | An earlier implementation, `ovg_standard`, kept to show how the approach developed | None |

The numbered directories follow the research contributions. Most of the Python code belongs to one
installable package, so directories 02 to 05 describe the relevant modules and do not hold copies of
them.

| Path | Contents |
|---|---|
| `src/ovg_crf_mapper/` | The principal implementation |
| `src/ch5_llm_semantics/` | The Chapter 5 language-model experiment package |
| `experiments/` | The execution scripts, prompts, schemas and settings of each experiment |
| `scripts/` | Command-line scripts for the staged evaluation, and the synthetic workbook generator |
| `config/` | Configuration templates |
| `docs/` | The method of the staged evaluation, and the format of the inputs that are not distributed |
| `shared/` | Notes on the shared modules, and the design rules cited in the source code |
| `tests/` | Automated tests |

[`THESIS_MAP.md`](THESIS_MAP.md) relates each part of the thesis to the code.

## Installation

The Python package requires Python 3.12.

```bash
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -e ".[dev]"
pytest
```

The data acquisition scripts need additional libraries, which are installed with
`pip install -e ".[acquisition]"`. The importers are a separate Java build and require JDK 21. The
earlier implementation must be installed in its own virtual environment, because it uses the same
package name as the principal implementation.

## A first run

The reference model is not distributed. The following command writes a small synthetic workbook with
the same structure, so that the code can be run without it.

```bash
python scripts/make_synthetic_workbook.py
ovg-crf reference validate --workbook synthetic_reference_model.xlsx
ch5-llm-semantics demo --workbook synthetic_reference_model.xlsx
```

The second command loads the workbook and reports its contents. The third processes six synthetic
cases with a mock provider and makes no network call. Its output is written to
`experiments/ch5_llm_semantics/work/demo/`. The synthetic workbook has three items, is labelled
`1.7-RC1-SYNTHETIC`, and is not a substitute for the reference model.

The two importers can also be run on synthetic metadata. The commands are given in the
[README of directory 01](01_form_representation_and_transformation/README.md#running-the-importers).

## Reference models

The principal implementation uses the OVG CRF Reference Model v1.7-RC1, an Excel workbook of 140
reference items. The earlier implementation uses the OVG Vaccine CRF Abstract Standard v1.1, a JSON-LD
file of 115 reference items. Neither is included. Both are artefacts of the Oxford Vaccine Group and
are held there.

The workbook is supplied with `--workbook <path>`, or by setting `reference_model.workbook_path` in a
copy of [`config/settings.example.yaml`](config/settings.example.yaml). The sheets and columns it must
contain are defined in
[`workbook_schema.py`](src/ovg_crf_mapper/reference_model/workbook_schema.py).

## Experiments

| Directory in `experiments/` | Procedure | Status |
|---|---|---|
| [`wfs_125_execution_recovery_v1`](experiments/wfs_125_execution_recovery_v1/) | Scoring of the 125-record study from its case records | Scoring only. The original classification and retrieval scripts were not retained |
| [`ch5_diagnostic_crossplatform_wfs_v1`](experiments/ch5_diagnostic_crossplatform_wfs_v1/) | Selection of a comparable pair of forms | Preparation. No model is used |
| [`final_diagnostic_wfs_cross_model`](experiments/final_diagnostic_wfs_cross_model/) | Diagnostic comparison of the W, F and S conditions | Executed with one model |
| [`ch5_supplementary_repository_wfs_v2`](experiments/ch5_supplementary_repository_wfs_v2/) | Supplementary comparison on repository occurrences | Executed with one model |
| [`ch5_supplementary_repository_wfs_v1`](experiments/ch5_supplementary_repository_wfs_v1/) | Earlier version of the supplementary comparison | Stopped before completion. Its modules are used by version 2 |
| [`corrected_model_visible_projection_v1`](experiments/corrected_model_visible_projection_v1/), [`v2`](experiments/corrected_model_visible_projection_v2/) | Export of the evidence shown to the model | Version 2 replaces version 1 |
| [`ch5_llm_semantics`](experiments/ch5_llm_semantics/) | Re-analysis of existing reviews | Designed, not executed |

No comparison between models was made in this work. The name `final_diagnostic_wfs_cross_model` reflects
an original intention and has been kept because other files refer to it.

## Citation

Please cite the thesis and the tagged release of this repository. The details are in
[`CITATION.cff`](CITATION.cff).

## Licence

The code and documentation are available under the PolyForm Noncommercial License 1.0.0. The full terms
are in [`LICENSE`](LICENSE). The licence permits noncommercial use, and use by charitable, educational,
public research, public health and government organisations. It is not an open-source licence as defined
by the Open Source Initiative. Earlier versions of the repository were distributed under Apache-2.0, and
permissions already granted under that licence are not affected.

The licence applies to the rights that I hold in the code. Where the University of Oxford or the Oxford Vaccine
Group holds rights in any part of it, their authorisation is also required. This has not been confirmed.

The licence does not cover the following:

| Material | Terms |
|---|---|
| The two reference models | Held by the Oxford Vaccine Group and not distributed |
| CDISC, CDASH, SDTM, MedDRA, WHODrug and other external standards named in the code | Their own terms |
| Software dependencies | Their own licences |
| The Gradle wrapper in `01_form_representation_and_transformation/` | Apache License 2.0. Its notices are retained |
