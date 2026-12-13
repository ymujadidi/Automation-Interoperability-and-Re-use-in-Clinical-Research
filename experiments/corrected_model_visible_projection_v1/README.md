# Export of the evidence shown to the model, version 1

This script exports the evidence that a language model receives under the W, F and S conditions, so that the
conditions can be compared. It has been replaced by [version 2](../corrected_model_visible_projection_v2/) and should
not be used for new work.

Version 1 took the questions on which a component depends from a bounded context. The default limit was 4 and the
maximum was 16. Questions with more dependencies were therefore shown incompletely. Version 2 reads the dependencies
from the parsed expression.

Version 1 is retained because version 2 compares its output with that of version 1.

| Path | Contents |
|---|---|
| `_repair.py` | The export script |
| `corrected_proj/` | Construction and formatting of the evidence |

The inputs and settings are the same as for version 2 and are described in its
[README](../corrected_model_visible_projection_v2/README.md#inputs).

```bash
python experiments/corrected_model_visible_projection_v1/_repair.py
```
