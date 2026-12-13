# Supplementary comparison, version 1

This was the first version of the supplementary comparison. I stopped the run before it was completed, and it
provides no results. It was replaced by [version 2](../ch5_supplementary_repository_wfs_v2/).

The code is retained because it selects the cases and prepares the candidates, and because version 2 uses its
modules.

## Files

| Path | Contents |
|---|---|
| `ch5_supp_wfs/pipeline.py` | Selection of cases, construction of evidence and candidates |
| `ch5_supp_wfs/llm.py` | Instructions, response schemas and requests |
| `ch5_supp_wfs/execute.py` | Order of the run |
| `ch5_supp_wfs/analyse.py` | Scoring and tables |
| `Run-SupplementaryWFS.ps1` | Command for Windows PowerShell |

This version used `qwen3:8b`, with digest `500a1f067a9f782620b40bee6f7b0c89e17ae61f686b92c24933e4ca4b2b8b41`, and a
separate request for each task.

## Preparing the cases

The reference model, the imported source forms and the prepared reviews are required. They are described in
[`docs/INPUT_FORMATS.md`](../../docs/INPUT_FORMATS.md#supplementary-comparison). From this directory:

```bash
python -m ch5_supp_wfs --prepare-only
```

On Windows:

```powershell
.\Run-SupplementaryWFS.ps1 --prepare-only
```

The command writes `cohort.csv`, `candidate_pools.jsonl`, the check that F and S contain the same facts, and the audit
of the reference information. It does not call a model. Version 2 reads these files.

The selection excludes pairs used in an earlier run that did not complete. They are listed in `paths.py` by
identifier.
