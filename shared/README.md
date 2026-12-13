# Shared modules

The following modules of [`src/ovg_crf_mapper/`](../src/ovg_crf_mapper/) are used by every stage of the principal
implementation.

| Module | Contents |
|---|---|
| `contracts/` | Typed definitions of the objects passed between stages |
| `config/` | Loading and validation of settings |
| `pipeline/` | Order of the stages |
| `cli/` | The `ovg-crf` command |
| `persistence/` | Storage of objects, and a client for the Mauro interface |
| `provenance/` | Record of the inputs, versions and settings of a run |
| `review/` | Export of cases for review and import of decisions |
| `graph/` | Graph representation of links |
| `infrastructure/` | Providers for embeddings and language models |

A reference model must be supplied explicitly to each operation. There is no default, so a result cannot be
produced without recording the version of the reference model that was used.

[`DESIGN_RULES.md`](DESIGN_RULES.md) lists the rules cited in the source code.
