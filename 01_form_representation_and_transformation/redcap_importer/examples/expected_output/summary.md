# Reconstruction summary

- Source: csv `edge_cases.csv`
- Source SHA-256: `42ca45c8cd0b1a5d124dfd38037f801988359346bc0e6fbb0ef7097e2d6369de`
- Transformation version: `redcap-formlang/2`
- Source rows: 17; rows not accounted for: 0
- Instruments: 2

| Instrument | Rows | Sections | Questions | Not represented | Enumerations | Valid | Errors | Unsupported | Warnings | Form fingerprint |
|---|---|---|---|---|---|---|---|---|---|---|
| enrolment | 10 | 3 | 8 | 2 | 3 | yes | 0 | 4 | 1 | `ed44e6bc112c…` |
| adverse_events | 7 | 2 | 7 | 0 | 4 | yes | 0 | 1 | 0 | `4e58a0d8e15f…` |

## Dictionary-level issues

- INFO RC-NO-PROJECT-CONTEXT: A data dictionary file does not say which events use each instrument, which instruments repeat, or the instruments' display names. These are therefore not recorded.

## Property mappings across all instruments

| Class | Count |
|---|---|
| EXACT | 83 |
| APPROXIMATE | 1 |
| PRESERVED | 11 |
| UNSUPPORTED | 5 |
