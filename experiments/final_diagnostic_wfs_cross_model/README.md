# Final diagnostic

This experiment compared three ways of presenting the same question to a language model: its wording (W), all
available facts as a flat list (F), and the same facts in structured form (S). There are two tasks. In the
first, the model classifies a question by role, domain and intent. In the second, it gives the semantic relation
between two questions and its direction.

Only one model was used. Although the directory name refers to several models, no comparison between models was
made.

## Design

| | |
|---|---|
| Classification | 36 questions under three conditions: 108 requests |
| Semantic comparison | 12 pairs of questions under three conditions: 36 requests |
| Model | `qwen3.5:4b`, GGUF, quantisation Q4_K_M |
| Model digest | `2a654d98e6fba55d452b7043684e9b57a947e393bbffa62485a7aac05ee4eefd` |
| Temperature | 0 |
| Context length (`num_ctx`) | 16384 |
| Maximum response (`num_predict`) | 256 |

Each question and each condition is a separate request. The reference answers are read only by the scoring step.
`gold_guard.py` stops the run if a field containing a reference answer occurs in a prompt.

## Files

| Path | Contents |
|---|---|
| `final_diag_wfs/` | Construction of the prompts, execution, validation and scoring |
| `frozen/*_prompt.txt` | Instructions for each task |
| `frozen/*_schema.json` | Response schema for each task |
| `frozen/final_diagnostic_vocabularies_frozen.json` | Permitted classification values |
| `frozen/final_diagnostic_experiment_manifest.json` | Description of the design, and the SHA-256 value of each input |

The two files of prepared questions and the two files of reference answers are not distributed. Their format is
described in [`docs/INPUT_FORMATS.md`](../../docs/INPUT_FORMATS.md#final-diagnostic).

## Running the experiment

Ollama must be running on the local computer with the model above. The run stops if the digest of the model or
the checksum of an input differs. From this directory:

```bash
python -m final_diag_wfs
```

Responses are written to `runs/` and scores to `analysis/`. These directories are ignored by Git.

`importer.py` can read responses obtained separately from other models. It was not used for the results in the
thesis.

## Scoring

Classification is scored only where the reference value is suitable for scoring: 33 questions for role, and 36
for domain and intent. A response is valid if it follows the schema and uses the permitted values. An invalid
response is scored as incorrect and is also counted separately.

The questions were selected to show differences between the conditions. The scores are not an estimate of
accuracy over the portfolio.
