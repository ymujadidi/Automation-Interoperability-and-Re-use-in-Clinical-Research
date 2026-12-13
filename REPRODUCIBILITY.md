# Reproducibility

This document explains which procedures can be run from the repository alone, which require additional
inputs, and which cannot be repeated.

## Running the tests

The tests were run on Python 3.12.9 in a new virtual environment, with only the files in this repository.

| Component | Command | Passed | Skipped | Failed |
|---|---|---|---|---|
| Principal implementation | `pytest` from the repository root | 866 | 1,185 | 0 |
| REDCap and OpenClinica 3 importers | `sh gradlew test` in `01_form_representation_and_transformation/` | 211 | 8 | 0 |
| Earlier implementation | `pytest` in `07_early_reference_model_implementation/ovg_standard/` | 32 | 38 | 4 |

The importers were built with JDK 21 and Gradle 9.1.0 in the `gradle:9.1.0-jdk21` container. The Windows
form of the importer commands has not been tested.

Many tests use the reference model or a study form. They are skipped when that input is absent, and the
reason given by `pytest -rs` names the file required. The list of these files is in
[`conftest.py`](conftest.py). A failure is converted to a skip only when the error concerns a file on that
list; any other failure is reported as a failure.

The four failures in the earlier implementation occur because a study data dictionary is not distributed.
I have left these tests as they were written.

Python 3.12 is required. The package has not been tested on later versions.

## Procedures by directory

| Directory | Can be run from the repository alone | Additional inputs needed |
|---|---|---|
| 00 | Conversion of REDCap XML form definitions, with a file supplied by the user | A REDCap database and a read-only account |
| 01 | Both importers, on synthetic metadata | A data dictionary or CRF template for other forms. Registration requires a Mauro Data Mapper 0.0.3-beta server |
| 02 | Loading and validation of the synthetic workbook | The reference model |
| 03 | The unit tests that do not use the reference model | The reference model and a source form |
| 04 | None of the evaluation | The reference model, source forms and completed reviews |
| 05 | The demonstration with a mock provider | The prepared inputs, the human reference and a local Ollama server |
| 06 | None of the analysis | The portfolio metadata, the study register and the study exports |
| 07 | The tests that do not use the earlier reference model | The earlier reference model and a data dictionary |

The inputs are described in [`docs/INPUT_FORMATS.md`](docs/INPUT_FORMATS.md).

## Limits on reproduction

**Language-model inference.** The model, its digest, the prompts, the response schemas and the inference
parameters are recorded in the experiment directories. Repeating a run with the same settings may still
produce different responses, because inference is not guaranteed to be deterministic across software
versions and hardware.

**The 125-record study.** The original scripts that produced the classifications and the retrieval results
were not retained. The repository contains a procedure that calculates the measures from the case records. It
can be used to check the calculation, but not to repeat the study. What is known about the original method is
given in the [README of the experiment](experiments/wfs_125_execution_recovery_v1/README.md#scope).

**The reference model.** More than one copy of the workbook was saved under the same file name. The copy
used in the experiments has the SHA-256 value given in the
[README of directory 02](02_reference_model_development/README.md#the-workbook). The loader records this
value for every run and can be set to refuse any other.

**The Chapter 6 analysis.** The screening rules in `analysis.py` were written for one snapshot of the
portfolio. They depend on the names of the studies in it, and the script expects thirteen study files with
fixed names. One of its final checks expects the number of source blocks found in that snapshot. The rules must
be reviewed before the script is applied to other metadata.

**Software environment.** `requirements.txt` and `pyproject.toml` give the lowest version of each dependency,
and not the exact versions used in the experiments. A complete record of the original environment is not
available.

## Changes made for publication

Some scripts differ from those used in the research. The changes remove study information, or correct an error
that prevented a script from starting. They do not alter the rules for classification, retrieval, scoring or
correspondence, or the denominators. Scripts that are not listed have no change to their procedure.

| Script | Change |
|---|---|
| `06_operational_evaluation_and_reuse/code/Figure_6_2_OVG_Reported_Effort.R` | The reported hours are read from a file. Not executed since the change |
| `experiments/wfs_125_execution_recovery_v1/verify_from_preserved_records.py` | Checks of private source files, quoted results and the details of two cases were removed. The calculated measures are the same as before the change |
| `experiments/ch5_diagnostic_crossplatform_wfs_v1/_prepare.py` | Two functions were moved, so that they are defined before they are used |
| `_repair.py` and `_export.py`, in `experiments/corrected_model_visible_projection_v1/` and `_v2/` | The same correction. The study names and file names were replaced by neutral names. The original study names can be supplied through environment variables |
| `analyse.py`, in `experiments/ch5_supplementary_repository_wfs_v1/` and `_v2/` | Draft thesis text and fixed statements about the results are no longer written to the report. The calculations are unchanged |
| `scripts/context_first_v1_stage_d.py`, `scripts/context_first_v1_validity_audit.py` | Statements about the results and an unused list of study variables were removed |
| `config/context_first_v1_sources.json`, `experiments/ch5_llm_semantics/retrospective_reanalysis.yaml` | The names of the source files were replaced by neutral names |

Tests that checked recorded results are not included. Where a test of the OpenClinica reader named a study form,
it now checks the same property without the name.
