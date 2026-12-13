# Re-analysis of existing reviews

This experiment was designed to examine whether context and structure improve the semantic assessment of a source
question and a named reference item. It uses existing reviews as the reference. The design was not executed, and it
provides no results.

The directory is included because other experiments use the code in
[`src/ch5_llm_semantics/`](../../src/ch5_llm_semantics/), and because the design may be useful to others.

## Files

| File | Contents |
|---|---|
| [`PROTOCOL.md`](PROTOCOL.md) | Question, conditions, dimensions and measures |
| [`pack_docs/PROTOCOL_AMENDMENT.md`](pack_docs/PROTOCOL_AMENDMENT.md) | Design of the re-analysis of existing reviews |
| [`DATA_DICTIONARY.md`](DATA_DICTIONARY.md) | Fields of the prepared inputs and outputs |
| [`PROVIDERS.md`](PROVIDERS.md) | Models and interfaces |
| `experiment.yaml` | Settings for a new set of reviews |
| `retrospective_reanalysis.yaml` | Settings for the re-analysis of existing reviews |
| `pack_docs/rapid_reanalysis.amendment.yaml` | The amended design in machine-readable form |
| `pack_docs/reviewer_workbook_schema.json` | Columns of the review workbooks |
| `pack_docs/verify_reference_pack.py` | Check of the prepared reviews |

## Demonstration

The demonstration uses synthetic cases and a mock provider. It makes no network call. From the repository root:

```bash
python scripts/make_synthetic_workbook.py
ch5-llm-semantics demo --workbook synthetic_reference_model.xlsx
```

The output is written to `work/demo/`. It demonstrates the procedure and is not a research result.

## Procedure

The following commands describe the order of a complete run. They require the reference model, the source forms and
the completed reviews. In each command, `<config>` is
`experiments/ch5_llm_semantics/retrospective_reanalysis.yaml`.

```bash
ch5-llm-semantics prepare-authorised-sources --config <config>
ch5-llm-semantics prepare-reviewer-outcomes --config <config> --restricted-dir <directory>
ch5-llm-semantics validate --config <config>
ch5-llm-semantics plan --config <config>
ch5-llm-semantics verify-provider --config <config> --provider ollama --synthetic-only
ch5-llm-semantics freeze --config <config> --approval <approval file>
ch5-llm-semantics run --config <config> --manifest <manifest> --execute --authorisation <approval file>
ch5-llm-semantics lock-predictions --config <config> --run <run id>
ch5-llm-semantics analyse --config <config> --run <run id> --reviewer-outcomes-dir <directory>
ch5-llm-semantics report --run <run id>
```

`ch5-llm-semantics <command> --help` describes the options. A live run requires an approval file and the option
`--execute`, and is refused in the terminal of a code editor. A run that was interrupted is continued with `resume`.

The reviews and the source forms contain study information. They should be stored where only authorised persons can
read them, and the commands that use them should be run in that environment.
