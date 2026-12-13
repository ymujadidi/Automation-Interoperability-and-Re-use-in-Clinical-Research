# Scoring of the 125-record study

This script calculates the classification and retrieval measures of the 125-record study from the records of
its cases. The study compared three conditions: question wording (W), the available facts as a flat list (F)
and the same facts in structured form (S).

## Scope

The original scripts that produced the classifications and the retrieval results were not retained. I searched
the development repositories, their history and the experimental archives, and did not find them. They have not
been reconstructed here.

The surviving account of the study was written afterwards. It states that the classifications were produced by
rule-based Python code, written during a session with a language model, and not by a separate request to a model
for each case. The retrieval used TF-IDF similarity with a structured reranker. I have not been able to confirm
this account from original execution records, and the copies that survive do not agree on the model used in the
session. No model is therefore named here.

The script in this directory repeats the calculation of the scores. It was written after the study and is not
the original scorer.

## Inputs

The inputs are not distributed. They are placed in `originals/`, in this directory.

| File | Required | Contents |
|---|---|---|
| `WFS_125_LLM_Run_Results.xlsx` | Yes | Sheet `Case Results`, with the classification of each case |
| `Semantic_Link_WFS_125_Experiment.xlsx` | Yes | Sheets `Case Results` and `Top 5 Candidates`, with the retrieval result of each case |
| `WFS_125_blinded_source_cases.csv` | No | Source information for each case |
| `WFS_125_case_reference_audit.csv` | No | Origin of the reference classification of each case |

The file `docs/experiments/CONTEXT_FIRST_V1_CASE_ID_LEDGER.csv` is also required. Its format is given in
[`docs/INPUT_FORMATS.md`](../../docs/INPUT_FORMATS.md#reviews-used-in-the-staged-evaluation).

In the following tables, `{c}` stands for `W`, `F` or `S`. Headings are in the first row.

**`WFS_125_LLM_Run_Results.xlsx`, sheet `Case Results`**

| Column | Contents |
|---|---|
| `Case`, `Pair ID` | Case number and pair identifier |
| `Field name`, `Question label` | Source question |
| `Reference source` | Origin of the reference classification |
| `Reference role`, `Reference domain`, `Reference intent` | Reference classification. Blank if none was assigned |
| `{c} role`, `{c} domain`, `{c} intent` | Classification returned |
| `{c} role correct`, `{c} domain correct`, `{c} intent correct`, `{c} exact3` | `TRUE` or `FALSE` |

**`Semantic_Link_WFS_125_Experiment.xlsx`, sheet `Case Results`**

| Column | Contents |
|---|---|
| `Case`, `Pair ID`, `Field name`, `Question label`, `Form`, `Section` | Case and source question |
| `Truth basis` | Origin of the reference judgement |
| `Reference decision`, `Reference item`, `Reference label` | Reference judgement |
| `Named pair ref`, `Named pair relation truth` | Reference item of the reviewed pair and its relation |
| `{c} Top-1 correct`, `{c} Top-3 correct`, `{c} Top-5 correct` | `TRUE` or `FALSE` |
| `{c} truth rank` | Rank of the reference item. Blank if it was not retrieved |

The sheet `Top 5 Candidates` has one candidate on each row, with the columns `Case` and `Condition`.

## Running the script

From the repository root:

```bash
python experiments/wfs_125_execution_recovery_v1/verify_from_preserved_records.py
```

The measures are written to `extracted/verification_recompute.json`, and a table of the joined cases to
`case_input_output_reference_map.csv`. Both files are ignored by Git, because they contain study information.

## Measures

- Classification is scored only where a reference value was assigned. Each axis has its own denominator.
- The exact measure requires all three axes to be correct. Its denominator is the number of cases with a
  complete reference classification.
- Retrieval is scored only for cases with a reference item.
- The mean reciprocal rank is calculated twice: with cases that were not retrieved excluded, and with these
  cases scored as zero.
