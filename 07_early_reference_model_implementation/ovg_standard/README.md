# OVG CRF Standard Mapper

This is an earlier research implementation. Its relationship to the principal implementation is described in
the [README of directory 07](../README.md).

## Purpose

The program reads a REDCap data dictionary and suggests, for each field, how it corresponds to the OVG Vaccine
CRF Abstract Standard v1.1. A suggestion contains the candidate reference items, the type of semantic link, the
correspondence between answer values and the transformation required. A person then accepts, rejects or amends
the suggestion.

Three principles were retained in the later work:

- the response of the model is validated against a JSON Schema and against the standard before it is stored;
- a suggestion remains a suggestion until a person has reviewed it;
- only field metadata is processed. Text is checked for patterns resembling personal data before it is sent to
  a provider.

## Reference model

The standard is not distributed. The program expects it at
`standard/ovg_vaccine_crf_abstract_standard_v1_1.jsonld`. It is a JSON-LD file of 115 reference items in 16
modules, with 23 value sets and 14 transformation rules. Its structure can be seen in
[`standard.py`](src/ovg_crf_mapper/standard.py). The response schema, system prompt and examples used by the
program are included in `standard/`.

## Installation

Python 3.11 or later is required. I tested it with Python 3.12.9. A separate virtual environment must be used,
because the package has the same name as the principal implementation.

```bash
cd 07_early_reference_model_implementation/ovg_standard
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -e ".[dev,openai]"
```

The `openai` extra is required even if OpenAI is not used. The package imports `httpx` when it starts, and
`httpx` is declared only in that extra. The installation includes PyTorch and is large.

## Use

| Command | Function |
|---|---|
| `ovg-crf ingest` | Reads a data dictionary in CSV or XLSX format |
| `ovg-crf suggest` | Produces suggestions and stores them in a run directory |
| `ovg-crf curate` | Records the decisions of a reviewer, in an interactive session |
| `ovg-crf evaluate` | Compares the suggestions with the decisions |
| `ovg-crf export` | Writes the suggestions, or the reviewed links, to a file |

With the standard in place, the following commands use a synthetic data dictionary and a mock provider. The
second command takes the run identifier printed by the first.

```bash
ovg-crf suggest --dict tests/fixtures/sample_10_fields.csv --provider mock
ovg-crf export --run data/runs/<run-id> --format csv
```

The provider and other settings are given in [`config.yaml`](config.yaml). The `local` provider uses an
OpenAI-compatible server on the same computer. The `openai` provider reads its key from the environment
variable `OPENAI_API_KEY`. The embedding model `all-MiniLM-L6-v2` is downloaded when it is first used.

Each run creates a directory in `data/runs/` with the suggestions, a summary, a log and a record of the model,
prompt and settings. This directory is ignored by Git.

## Method

1. Fields that do not collect data, such as descriptive text, are set aside.
2. Candidate reference items are retrieved by regular expression and by similarity of sentence embeddings.
3. A prompt is constructed from the metadata of the field and the candidates.
4. The response is validated against the schema and the standard.
5. Rules check for known errors, such as confusing the storage temperature of a vaccine with body temperature.
   If a rule and the model disagree, the suggestion is marked for review.
6. The suggestion is stored with its provenance.

## Tests

```bash
pytest
```

Without the standard, 32 tests pass, 38 are skipped and 4 fail. The four failures occur because the tests read
a study data dictionary that is not distributed:

- `test_sample_csv_descriptive_count`
- `test_sample_csv_identifier_fields`
- `test_study_dictionary_field_count_matches_input`
- `test_study_dictionary_non_data_prefilter_count`

## Limitations

The program supports REDCap only. It has not been maintained alongside the principal implementation, and has not
been converted to the later reference model. The references to CDISC, SDTM, MedDRA and WHODrug in the standard
are made at the level of the concept and have not been certified.

## Licence

The code is available under the PolyForm Noncommercial License 1.0.0. See [`LICENSE`](../../LICENSE). The licence
does not cover the standard.
