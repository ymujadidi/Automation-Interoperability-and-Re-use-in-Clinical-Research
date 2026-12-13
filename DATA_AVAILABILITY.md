# Data availability

This repository contains the code and procedures used in the research. It does not contain the study
material, the reference models or the results. No participant-level data were used in the research
reported here.

## Included

| Material | Location |
|---|---|
| Principal implementation and Chapter 5 experiment package | `src/` |
| REDCap and OpenClinica 3 importers and their shared modules | `01_form_representation_and_transformation/` |
| Data acquisition scripts | `00_data_acquisition/` |
| Chapter 6 analysis script and figure script | `06_operational_evaluation_and_reuse/code/` |
| Earlier implementation | `07_early_reference_model_implementation/` |
| Experiment scripts, prompts, response schemas, classification vocabularies and inference settings | `experiments/` |
| Configuration templates | `config/` |
| Tests, with synthetic fixtures | `tests/`, and beside each importer |

Every example and fixture supplied as data is synthetic. Some tests name individual variables in a study
form, because they check how that form is read. They are skipped unless the form is supplied.

## Not included

| Material | Reason |
|---|---|
| Study data dictionaries, CRF templates and question wording | They are study instruments and belong to the units and sponsors responsible for the studies |
| The two reference models | They are governed artefacts of the Oxford Vaccine Group |
| The portfolio metadata and study register used in Chapter 6 | They describe the studies of the unit field by field |
| Completed review workbooks, reference classifications and reference relations | They contain study wording and the judgements of individual reviewers |
| The evidence shown to the models, and the model responses | They contain or describe study wording |
| Result tables, figures and execution records | They are reported in the thesis. The repository provides the procedures that produced them |

The Chapter 6 script `analysis.py` is the original version. It contains the names of the studies on which its
screening rules depend, and a written summary of the findings that it copies to one of its output tables.

Where one of these files is the input to a later step, the code that reads it is included and its
format is described in [`docs/INPUT_FORMATS.md`](docs/INPUT_FORMATS.md). I have not created replacement
data for these steps, because invented values could be mistaken for research results.

No credentials are included. The acquisition scripts read connection details from environment variables,
and the importers do not request any.

## Access

The study material, the reference models and the portfolio metadata are held by the Oxford Vaccine Group,
University of Oxford. Requests for access should be made to the Group, and are subject to its governance
and to the agreements made with the sponsor of each study.
