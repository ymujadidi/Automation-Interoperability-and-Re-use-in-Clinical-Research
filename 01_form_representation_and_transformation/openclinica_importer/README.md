# OpenClinica 3 importer

## Purpose

Reconstructs an OpenClinica 3 case report form in the independent form language of Chapter 3
(Form → Section → Question), and registers it in Mauro Data Mapper as a draft, governed form design,
following the repository model of Chapter 4.

```
CRF template (.xls) → source model       → form language             → validation → Mauro
                      openclinica-source   openclinica-to-formlang                 openclinica-to-mauro, then the plugin
```

The reconstruction runs on its own from the command line. Mauro is needed only for registration.

| Directory | Contents |
|---|---|
| `openclinica-source/` | Reads the template without interpreting it. Also contains the generator of synthetic templates |
| `openclinica-to-formlang/` | The OpenClinica mapping rules (`OcRules.java`), reconstruction, reports and the command-line entry point. |
| `openclinica-to-mauro/` | Design identity, provenance, the OpenClinica platform-profile model and repeat-import decisions. |
| `examples/expected_output/` | The output produced from the synthetic template. |

The form language, its validation and the Mauro plugin are shared with the REDCap importer and are
in [`importer_shared/`](../importer_shared/README.md).

## Supported input

An **OpenClinica 3 CRF design template**, version 3.10 layout, in Excel 97–2003 format (`.xls`): the
workbook uploaded to OpenClinica to define one version of one CRF. It holds the form design only, and
no participant data.

- The sheets `CRF`, `Sections`, `Groups` and `Items` are read. Columns are found by header, not by
  position, and columns that are not recognised are kept and reported.
- `.xlsx` files, OpenClinica 4, ODM exports and the separate Rules XML are not read.

## Dependencies and installation

See [Dependencies](../importer_shared/README.md#dependencies) and
[Installing the plugin in Mauro](../importer_shared/README.md#installing-the-plugin-in-mauro). JDK 21
is sufficient for the command-line reconstruction: the Gradle wrapper obtains everything else.

## Execution

Run these from `01_form_representation_and_transformation/`, on Linux or macOS. The first writes a
small invented template, since no study template is distributed. The second reconstructs it.

```bash
sh gradlew :openclinica-source:writeSyntheticCrf -Poutput=build/synthetic_enrolment.xls
sh gradlew :openclinica-to-formlang:reconstruct -Pinput=build/synthetic_enrolment.xls -Poutput=build/openclinica_example
```

On Windows, replace `sh gradlew` with `.\gradlew.bat`. In PowerShell, quote each `-P` argument, for
example `"-Poutput=build/synthetic_enrolment.xls"`.

`-Pinput` is the template and `-Poutput` the directory to write to. There is no configuration file,
and no credential is requested.

The second command ends with `Synthetic_Enrolment: 5 questions; valid true`, and its output is
identical to [`examples/expected_output/`](examples/expected_output/). Both commands also print
`Log4j API could not find a logging provider`; this comes from the spreadsheet library and has no
effect on the result.

### Registration in Mauro

With the plugin installed and a study collection prepared
([instructions](../importer_shared/README.md#preparing-a-study-collection)), choose **OpenClinica 3
CRF designs (independent form language)** on Mauro's import page, or call the same importer directly:

```bash
curl -X POST "<mauro-url>/api/dataModels/import/uk.ac.ox.formrepo.plugin/OpenClinicaDataModelImporter/0.1.0" \
  -H "apiKey: $MAURO_API_KEY" \
  -F "folderId=<collection id>" -F "openclinicaServer=openclinica.example.ac.uk" \
  -F "importFile=@build/synthetic_enrolment.xls;type=application/vnd.ms-excel"
```

| Parameter | Meaning |
|---|---|
| `importFile` | The CRF template |
| `openclinicaServer` | Host name of the OpenClinica server, without `https://`, a path or credentials. It is recorded as part of the design's identity; the server is never contacted |
| `registerChangedForms` | Optional: see [Repeated imports](../importer_shared/README.md#repeated-imports) |

## Output

**Command line.** `<CRF>.json` (the form in canonical form-language JSON) and `<CRF>.md` (the form,
its validation report, the mapping of every row and property, and every warning or unsupported
construct). If the sheets of a workbook cannot be interpreted as a CRF template, `workbook.md`
explains why.

**Mauro.** Two draft Data Models: `<CRF>`, the form-language representation, and
`<CRF> [OpenClinica 3]`, which keeps every row and every non-empty cell of the four sheets verbatim.
[The shared documentation](../importer_shared/README.md#representation-in-mauro) describes both.

## Transformations

Every source property is placed in one of four classes: *exact*, *approximate*, *preserved* (kept as
source information, with no equivalent in the form language) or *unsupported* (it affects the meaning
of the form but cannot be expressed; kept and reported). The rule numbers are those cited in the
source code and in the reports.

| Rule | Template | Form language | Class |
|---|---|---|---|
| – | `CRF_NAME` | `Form` name | exact |
| O1 | `SECTION_LABEL`, `SECTION_TITLE` | `Section` name and text; see below | exact; approximate if markup is removed |
| – | `PARENT_SECTION` | Subsection. A parent that cannot be resolved leaves the section at the top level, and is reported | exact |
| – | Non-repeating group | – | preserved |
| O3 | Repeating group (`GRID`) | Its items become questions with multiplicity `0..*` | approximate; the row structure is unsupported |
| O2 | `LEFT_ITEM_TEXT`, or `RIGHT_ITEM_TEXT` if there is no left text | Question text; see below | exact; approximate if markup is removed |
| – | `UNITS` | Question units | exact |
| O4 | Calculated items | Not questions | preserved |
| O5 | `RESPONSE_TYPE`, `DATA_TYPE` | `string`, `text`, `integer`, `decimal`, `date` or `file`, or an enumeration; `0..*` for checkbox and multi-select | exact; `PDATE` as `date` is approximate |
| O6 | `func:` validation (`range`, `gt`, `lt`, `gte`, `lte`, `eq`, `ne`) on a numeric item | The same comparison as a constraint | exact |
| O6 | `regexp:` and any other validation | – | unsupported |
| O7 | `REQUIRED` | `not (q = null)` | exact |
| O7 | Simple conditional display depending on a single-choice item of the same section | `not (item = value) implies q = null` | exact |
| O7 | Items hidden until an OpenClinica Rule shows them | – | unsupported |
| O8 | `RESPONSE_LABEL` with its options and values | `Enumeration` `E.<label>`, shared by every item using the label. Reusing a label with different options is an error | exact |
| O9 | `VERSION` | Provenance, not identity: a new version of a CRF is a new version of the same design | preserved |
| O10 | `DEFAULT_VALUE` | Kept. If it is one of the options a warning is given, because OpenClinica stores it even when nobody chose it | preserved |
| – | Remaining layout and display columns, `PHI`, error messages | – | preserved |

Rules O1 and O2 depart from the formal schema in Chapter 3, which names a section by its title and
joins the left and right item text. Here the section label is used, because items refer to it and
titles need not be unique; and right-hand text, which normally follows the input, is kept as source
information.

## Limitations

- **The reconstruction is not complete for every CRF.** Constructs classed as unsupported are kept
  and reported, but the reconstructed form does not express them. Calculations, regular-expression
  checks, and the relationship between answers in one row of a repeating table are not reproduced as
  form behaviour.
- **OpenClinica Rules are outside the template.** An item whose display depends on a Rule is reported,
  and its condition is absent from the reconstructed form.
- The precision of a partial date is lost.
- A numeric range is written literally, as in Chapter 3, so it does not hold for an unanswered
  optional question.
- Option lists are split at commas, and `\,` is read as a literal comma. OpenClinica's own
  documentation is inconsistent on this point, and the behaviour has not been checked against a
  running OpenClinica server.
- The importer reads the template only. It has not been used with a running OpenClinica server.
- Renaming a CRF gives a new design, not a new version.
