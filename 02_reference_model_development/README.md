# 02: Reference model

The OVG CRF Reference Model contains the reference items against which the questions of a study form are
compared. Its development is described in Chapter 5. This directory describes the code that loads,
validates and applies it. The reference model itself is not distributed.

## The code

| Path | Contents |
|---|---|
| [`src/ovg_crf_mapper/reference_model/`](../src/ovg_crf_mapper/reference_model/) | Loading, typed schema, validation, indexes and checksum |
| [`src/ovg_crf_mapper/governance/`](../src/ovg_crf_mapper/governance/) | Review status of semantic links and the permitted changes of status |
| [`config/settings.example.yaml`](../config/settings.example.yaml) | Settings, including the path of the workbook and its expected checksum |
| [`scripts/make_synthetic_workbook.py`](../scripts/make_synthetic_workbook.py) | Writes a synthetic workbook with the same structure |

Vocabularies, reference items and the rules for deriving a relation are read from the workbook when the
code is run. They are not repeated in the source code.

## The workbook

Version 1.7-RC1 is an Excel workbook of 28 sheets. It contains 140 reference items in 16 modules, with the
classification vocabularies, value sets, transformation rules and correspondence rules. The sheets and
columns required are defined in
[`workbook_schema.py`](../src/ovg_crf_mapper/reference_model/workbook_schema.py).

The copy used in the experiments has the following SHA-256 value:

`a9bab24bb305c127e33a1a2fb02639dcc3c3a5cdb26f4bfb091a92af15b45ddd`

The same file name was used for other copies, so the checksum and not the name identifies the workbook.
Version 1.7-RC1 is a release candidate. It has not been formally approved as a standard.

A reader with authorised access supplies the workbook with `--workbook <path>`, or by setting
`reference_model.workbook_path` in a copy of the example settings. The checksum is recorded with each run.
If `reference_model.expected_checksum` is set, a workbook with a different checksum is refused.

## Validation

```bash
ovg-crf reference validate --workbook <path>
```

The command reports the version, the contents and any findings. Among other checks, the loader confirms
that:

- the required sheets and columns are present;
- each reference to a value set can be resolved;
- each matching pattern is valid;
- the role, domain and intent of each item belong to the vocabularies.

## Running without the reference model

```bash
python scripts/make_synthetic_workbook.py
ovg-crf reference validate --workbook synthetic_reference_model.xlsx
```

The synthetic workbook has three items and is labelled `1.7-RC1-SYNTHETIC`. It demonstrates the operation
of the loader and is not a version of the reference model.
