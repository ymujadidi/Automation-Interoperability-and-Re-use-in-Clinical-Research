# 01: Form representation and transformation

This directory contains the implementation of the platform-independent form language described in
Chapter 3, and of the registration of form designs described in Chapter 4. It supports REDCap data
dictionaries and OpenClinica 3 CRF templates.

There are two implementations, and they serve different purposes.

| Implementation | Purpose | Location |
|---|---|---|
| Java importers | Reconstruct a form in the form language and register it in Mauro Data Mapper | This directory |
| Python adapters | Supply the common representation used by the Chapter 5 procedures | [`src/ovg_crf_mapper/`](../src/ovg_crf_mapper/) |

They share no code. The results in the thesis were not produced with the importers.

## The importers

| Directory | Contents |
|---|---|
| [`redcap_importer/`](redcap_importer/README.md) | REDCap data dictionary to form language, and registration in Mauro |
| [`openclinica_importer/`](openclinica_importer/README.md) | OpenClinica 3 CRF template to form language, and registration in Mauro |
| [`importer_shared/`](importer_shared/README.md) | The form language, its validation, the repository rules and the Mauro plugin |

The transformation follows three steps. The source is read without interpretation. The form is then
reconstructed in the form language and validated. The validated form is finally represented in Mauro.
The form language depends neither on the source platforms nor on Mauro.

### Running the importers

JDK 21 is required. Mauro is not needed for the following commands, which use synthetic metadata. They are
run from this directory.

```bash
sh gradlew :redcap-to-formlang:reconstruct -Pinput=redcap_importer/examples/synthetic/edge_cases.csv -Poutput=build/redcap_example

sh gradlew :openclinica-source:writeSyntheticCrf -Poutput=build/synthetic_enrolment.xls
sh gradlew :openclinica-to-formlang:reconstruct -Pinput=build/synthetic_enrolment.xls -Poutput=build/openclinica_example
```

On Windows, use `.\gradlew.bat` in place of `sh gradlew`. In PowerShell, place each `-P` argument in
quotation marks. I have not tested the Windows form of these commands.

Installation of the plugin in Mauro is described in the
[shared documentation](importer_shared/README.md#installing-the-plugin-in-mauro).

## The Python adapters

| Path in `src/ovg_crf_mapper/` | Contents |
|---|---|
| `adapters/` | Readers for REDCap and OpenClinica 3 |
| `normalisation/` | Construction of the common representation |
| `expressions/` | Parsing of branching logic and calculations |
| `transformations/` | Transformation between value representations, and the conditions under which it is safe |

The representation records why a value is absent:

| State | Meaning |
|---|---|
| `represented` | The platform encoded the information and it was read |
| `none_encoded` | The platform can express the information, and none was encoded |
| `not_available` | The file supplied cannot show whether the information exists |

For example, an OpenClinica CRF template supplied without its rules file does not show whether the display
of an item depends on a rule. This is recorded as `not_available` and not as the absence of a condition.

Forms are imported with the following commands. Both need the reference model, or the synthetic workbook
described in the [main README](../README.md#a-first-run).

```bash
ovg-crf import redcap --help
ovg-crf import openclinica --help
```

[`config/source_package.example.yaml`](../config/source_package.example.yaml) shows how a source form is
described in a file.

## Evidence shown to the model

Two scripts export the evidence available to a language model under each condition of the Chapter 5
diagnostic: [`corrected_model_visible_projection_v1`](../experiments/corrected_model_visible_projection_v1/)
and [`corrected_model_visible_projection_v2`](../experiments/corrected_model_visible_projection_v2/).
Version 2 replaces version 1.
