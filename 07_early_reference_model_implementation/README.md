# 07: Earlier implementation

This directory contains an earlier research implementation, [`ovg_standard`](ovg_standard/). I have kept it to
show how the approach developed. It is not a separate contribution, and no result in the thesis was produced
with it.

## Relationship to the principal implementation

| | Earlier implementation | Principal implementation |
|---|---|---|
| Location | `ovg_standard/` | [`src/`](../src/) |
| Reference model | OVG Vaccine CRF Abstract Standard v1.1 | OVG CRF Reference Model v1.7-RC1 |
| Format | JSON-LD | Excel workbook |
| Reference items | 115 | 140 |
| Source platforms | REDCap | REDCap and OpenClinica 3 |
| Semantic decision | One type of link is suggested by the model | The relation is derived from separately assessed dimensions |

The reference model developed from the first version into the second. The software did not. The principal
implementation was written separately and shares no code with the earlier one.

Both implementations use the package name `ovg_crf_mapper` and the command `ovg-crf`, so the earlier
implementation must be installed in its own virtual environment. Installation and use are described in its
[README](ovg_standard/README.md).
