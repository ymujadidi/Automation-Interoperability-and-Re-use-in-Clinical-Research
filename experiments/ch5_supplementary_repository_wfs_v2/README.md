# Supplementary comparison, version 2

This experiment examined whether a small language model running on a local computer can use the W, F and S
representations for three tasks:

| Task | Question |
|---|---|
| Classification | What are the role, domain and intent of the source question? |
| Alignment with the reference model | Which of the candidate reference items, if any, corresponds to it? |
| Discovery | Which other questions in the repository may be related to it? |

W contains the wording of the question. F contains all available facts as a flat list. S contains the same facts
in structured form.

## Design

| | |
|---|---|
| Cases | 30 OpenClinica occurrences, under three conditions: 90 requests |
| Model | `qwen3.5:4b`, GGUF, quantisation Q4_K_M |
| Model digest | `2a654d98e6fba55d452b7043684e9b57a947e393bbffa62485a7aac05ee4eefd` |
| Temperature | 0 |
| Context length (`num_ctx`) | 4096 |
| Maximum response (`num_predict`) | 800 |
| Selection seed | `ch5-supp-wfs-20260911-v1` |

The three tasks are completed in one request. The candidates are selected before the run and are the same in each
condition, with at most three in each group. The semantic relation is derived from the dimensions returned by the
model. It is not taken from the response.

## Files

| Path | Contents |
|---|---|
| `ch5_supp_wfs_v2/__init__.py` | Settings of the run |
| `ch5_supp_wfs_v2/engine.py` | Instructions, response schema and requests |
| `ch5_supp_wfs_v2/runner.py` | Order of the run |
| `ch5_supp_wfs_v2/analyse.py` | Scoring and tables |

The cases and candidates were prepared with [version 1](../ch5_supplementary_repository_wfs_v1/), and this version
also uses modules from that directory.

## Running the experiment

The experiment requires Ollama, a graphics processor with enough memory for the model, the reference model and the
prepared files described in [`docs/INPUT_FORMATS.md`](../../docs/INPUT_FORMATS.md#supplementary-comparison). From
this directory:

```bash
python -m ch5_supp_wfs_v2
```

The script records the digest of the model, which should be compared with the value above. It then runs one case and
continues only if the projected time is below 30 minutes. The outputs are written to this directory and are ignored
by Git.

## Interpretation

- `schema_valid` records only that the response is a JSON object. `valid` records that it contains the required
  fields, uses the permitted values and is internally consistent. `valid` should be used to decide whether a response
  can be scored.
- Reviewer A provides the reference classification and routing decision.
- No reference judgement exists for the discovery task, so its results are descriptive.
- The cases are a small challenge set and do not represent the repository as a whole.
- The results must not be compared with version 1, which was not completed.
