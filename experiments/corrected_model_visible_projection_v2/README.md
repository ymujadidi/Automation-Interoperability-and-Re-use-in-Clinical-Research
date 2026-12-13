# Export of the evidence shown to the model, version 2

This script exports the evidence that a language model receives for each question under the W, F and S conditions.
The export makes it possible to confirm that W contains only the wording, and that F and S contain the same facts in
different forms. No model is run.

## Differences from version 1

- The questions on which a component depends are read from the parsed branching expression. Version 1 took them from a
  bounded context and could omit some of them.
- Each fact about a parent question identifies that question.
- Information about the representation itself, such as version labels, is written to the manifest. It is not shown to
  the model.

## Files

| Path | Contents |
|---|---|
| `_export.py` | The export script |
| `corrected_proj_v2/inventory.py` | Construction of the facts |
| `corrected_proj_v2/render.py` | Formatting for W, F and S |

## Inputs

The following inputs are not distributed. Their format is described in
[`docs/INPUT_FORMATS.md`](../../docs/INPUT_FORMATS.md).

- The reference model, in the repository root.
- The prepared inputs of the [final diagnostic](../final_diagnostic_wfs_cross_model/).
- The source forms `openclinica_crf_a.xls` and `openclinica_crf_b.xls`, in the repository root, and the REDCap
  dictionary named by `OVG_SOURCE_DICTIONARY`.
- The output of version 1.

| Environment variable | Contents |
|---|---|
| `OVG_SOURCE_DICTIONARY` | Path of the REDCap data dictionary. Required |
| `OVG_STUDY_A_ID`, `OVG_STUDY_B_ID`, `OVG_STUDY_C_ID` | Study identifiers used in the prepared inputs. Neutral names are used if they are not set |

## Running the script

```bash
python experiments/corrected_model_visible_projection_v2/_export.py
```

The evidence is written to `model_visible/`, the checks to `checks/` and the comparison with version 1 to `review/`.
These directories are ignored by Git.
