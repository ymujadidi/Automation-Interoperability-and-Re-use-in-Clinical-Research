# REDCap importer

## Purpose

Reconstructs the instruments of a REDCap data dictionary in the independent form language of
Chapter 3 (Form → Section → Question), and registers each one in Mauro Data Mapper as a draft,
governed form design, following the repository model of Chapter 4.

```
data dictionary (CSV) → source model   → form language        → validation → Mauro
                        redcap-source    redcap-to-formlang                  redcap-to-mauro, then the plugin
```

The reconstruction runs on its own from the command line. Mauro is needed only for registration.

| Directory | Contents |
|---|---|
| `redcap-source/` | Reads the data dictionary without interpreting it |
| `redcap-to-formlang/` | The REDCap mapping rules (`Rules.java`), branching-logic translation (`RedcapLogic.java`), reconstruction, reports and the command-line entry point. |
| `redcap-to-mauro/` | Design identity, provenance, the REDCap platform-profile model and repeat-import decisions. |
| `examples/` | One synthetic data dictionary and the output it produces. |

The form language, its validation and the Mauro plugin are shared with the OpenClinica importer
and are in [`importer_shared/`](../importer_shared/README.md).

## Supported input

A **REDCap data dictionary in CSV format**, UTF-8, as downloaded from *Project Setup → Data
Dictionary*. It holds the form design only, and no participant records.

- Both the column headings of the download (`Variable / Field Name`, `Form Name`, …) and the API key
  names (`field_name`, `form_name`, …) are recognised. If a mandatory column is absent the file is
  rejected; any other absent column is reported and treated as empty.
- Columns that are not recognised are kept and reported.
- No particular REDCap version is checked for or required. The importer was developed against the
  18-column data dictionary format. Other REDCap export formats, including project XML, are not read.

## Dependencies and installation

See [Dependencies](../importer_shared/README.md#dependencies) and
[Installing the plugin in Mauro](../importer_shared/README.md#installing-the-plugin-in-mauro). JDK 21
is sufficient for the command-line reconstruction: the Gradle wrapper obtains everything else.

## Execution

From `01_form_representation_and_transformation/`, on Linux or macOS:

```bash
sh gradlew :redcap-to-formlang:reconstruct -Pinput=redcap_importer/examples/synthetic/edge_cases.csv -Poutput=build/redcap_example
```

On Windows, replace `sh gradlew` with `.\gradlew.bat`. In PowerShell, quote each `-P` argument, for
example `"-Pinput=redcap_importer/examples/synthetic/edge_cases.csv"`.

`-Pinput` is the data dictionary and `-Poutput` the directory to write to. The optional
`-PprojectId` is the REDCap project identifier, which a CSV file does not contain. There is no
configuration file, and no credential is requested.

The command ends with `Instruments: 2; rows: 17; unaccounted rows: 0`, and its output is identical to
[`examples/expected_output/`](examples/expected_output/).

### Registration in Mauro

With the plugin installed and a study collection prepared
([instructions](../importer_shared/README.md#preparing-a-study-collection)), choose **REDCap form
designs (independent form language)** on Mauro's import page, or call the same importer directly:

```bash
curl -X POST "<mauro-url>/api/dataModels/import/uk.ac.ox.formrepo.plugin/RedcapDataModelImporter/0.1.0" \
  -H "apiKey: $MAURO_API_KEY" \
  -F "folderId=<collection id>" -F "redcapServer=redcap.example.ac.uk" -F "projectId=123" \
  -F "importFile=@redcap_importer/examples/synthetic/edge_cases.csv;type=text/csv"
```

| Parameter | Meaning |
|---|---|
| `importFile` | The data dictionary |
| `redcapServer` | Host name of the source REDCap server, without `https://`, a path or a token. It is recorded as part of the design's identity; the server is never contacted |
| `projectId` | The numeric REDCap project identifier |
| `instruments` | Optional: instrument names separated by commas. Empty means all |
| `registerChangedForms` | Optional: see [Repeated imports](../importer_shared/README.md#repeated-imports) |

## Output

**Command line.** `summary.md`; and, for each instrument, `<instrument>.json` (the form in canonical
form-language JSON) and `<instrument>.md` (the form, its validation report, the mapping of every
source property, and every warning or unsupported construct).

**Mauro.** Two draft Data Models for each instrument: `<instrument>`, the form-language
representation, and `<instrument> [REDCap]`, which keeps every source field and every non-empty
column verbatim. [The shared documentation](../importer_shared/README.md#representation-in-mauro)
describes both.

## Transformations

Every source property is placed in one of four classes: *exact*, *approximate*, *preserved* (kept as
source information, with no equivalent in the form language) or *unsupported* (it affects the meaning
of the form but cannot be expressed; kept and reported). The rule numbers are those cited in the
source code and in the reports.

| Rule | REDCap | Form language | Class |
|---|---|---|---|
| – | Instrument | `Form`, named by the instrument | exact |
| U1 | `text`, `notes`, `radio`, `dropdown`, `checkbox`, `yesno`, `truefalse`, `file` | `Question`, named by the field | exact |
| U1 | `calc`, `descriptive`, `slider`, `sql` | Not questions | preserved |
| U2 | Descriptive fields used as visual headings | Sections are never inferred from them | preserved |
| U3 | Section header | `Section` named by **the field carrying the header**, with the header as its text. Fields before the first header form `<form>_section0` | exact; approximate if markup is removed |
| U4 | Checkbox; any other question | Multiplicity `0..*`; `0..1` | exact |
| U5 | Units written in a label or note | Never inferred | preserved |
| U6 | Field label | Question text, with HTML removed and piping references such as `[field]` kept as written | exact; approximate if markup is removed |
| U7 | Branching logic | `not c implies q = null`, with requiredness applying when `c` holds | exact for the subset below; otherwise unsupported |
| – | Required field | `not (q = null)` | exact |
| – | Numeric minimum and maximum on integer or number fields | `lo <= q and q <= hi` | exact |
| – | Any other minimum or maximum (dates, `today`, piping) | – | unsupported |
| U8 | Validation type | Data type: `integer`, `decimal`, `date`, `datetime`, `time`, `email` or `string` | exact; approximate for format checks such as telephone numbers; unsupported for types the importer does not know |
| U13 | Choices | `Enumeration` of codes and labels in source order. Identical lists within a form share one, named after the first field using it | exact |
| U17 | Project identifier | Supplied by the user, because the CSV has none | provenance |
| U20 | Events and repeating instruments | Not in a CSV; reported as not recorded | – |
| U21 | Matrix group | Each row is its own question | preserved |
| – | Matrix ranking | – | unsupported |
| U22 | Action tags | All kept. A tag known to restrict or set an answer is reported as a warning | preserved |
| – | Field note, identifier flag, alignment, question number, annotation | – | preserved |

**Branching logic.** Comparisons, arithmetic, `and`, `or`, parentheses, and tests for an empty value
are translated when every field referred to is a question of the same instrument. An expression
containing anything else is not translated at all, and the reason is reported: a checkbox option
(`[f(2)]`), another event or instance, a smart variable, a function such as `datediff`, or a field
of another instrument.

Rule U3 is an interpretation. The formal schema and the worked example in Chapter 3 name sections
differently; here a section's identity is kept separate from its displayed wording, so that rewording
a header is recognised as a change to the same section.

## Limitations

- **The reconstruction is not complete for every form.** Constructs classed as unsupported are kept
  and reported, but the reconstructed form does not express them. Calculations, descriptive content,
  untranslated branching logic, date limits, matrix ranking and the effect of action tags are not
  reproduced as form behaviour.
- Where branching logic cannot be translated, a required field's requirement is not represented
  either, because it depends on that condition.
- A numeric range is written literally, as in Chapter 3, so it does not hold for an unanswered
  optional question. REDCap checks limits only on a value that has been entered.
- **There is no REDCap API client.** A data dictionary must first be exported as a CSV file. Events,
  repeating instruments and instrument display names are therefore not available.
- There is no preview within Mauro. The form can be inspected beforehand in the command-line report.
- Renaming an instrument in REDCap gives a new design, not a new version.
