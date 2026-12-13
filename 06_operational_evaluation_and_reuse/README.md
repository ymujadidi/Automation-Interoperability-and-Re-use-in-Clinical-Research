# 06: Operational evaluation and re-use

This directory contains the two scripts used in Chapter 6. The first examines how often forms and questions
recur across the study portfolio of the Oxford Vaccine Group. The second draws Figure 6.2, which shows the
reported effort of building and validating study databases.

| Path | Contents |
|---|---|
| [`code/analysis.py`](code/analysis.py) | Analysis of recurrence. This is the Python script that the examiners asked to be deposited |
| [`code/Figure_6_2_OVG_Reported_Effort.R`](code/Figure_6_2_OVG_Reported_Effort.R) | Figure 6.2 |
| [`methods.md`](methods.md) | Definitions and rules used in the analysis |

The results are reported in the thesis. The output files are not included here.

## Analysis of recurrence

### Requirements

Python 3.10 or later. The script uses the standard library only and has no configuration file.

### Inputs

The directory given with `--input-dir` must contain the following files. They are not distributed.

| File | Contents |
|---|---|
| `All_Studies_Metadata NOHTML.xlsx` | The combined data dictionary written by [`export_combined.py`](../00_data_acquisition/code/export_combined.py), with HTML removed. The first column is `Study Name`, followed by the 18 columns of a REDCap data dictionary |
| `Oxford Studies.xlsx` | The study register, with one study on each row. The first 13 columns are read, and must include `Study Name`, `Summary`, `Phase/Type`, `Pediatrics/Adult`, `Allocation`, `Study design`, `NCT Number`, `Other Study ID Numbers` and `URL` |
| Thirteen `.csv` files | Data dictionaries of the seven studies used in the experiments, as downloaded from REDCap. The file names are listed in the script in the variable `csvs`, and every file must be present |

### Running the script

```bash
python code/analysis.py --input-dir <input directory> --output-dir output
```

The script does not change its inputs. It writes CSV tables to the output directory, with a record of the
screening decisions and the checksums of the inputs. The principal tables are:

| Table | Contents |
|---|---|
| `scope_flow.csv`, `scope_sensitivity.csv` | Source blocks included and excluded, and the effect of the screening decisions |
| `project_inventory.csv`, `form_inventory.csv`, `family_inventory.csv` | Contents of the portfolio |
| `recurrence_summary.csv` | Recurrence of fields at each level of comparison |
| `same_prompt_different_definitions.csv` | Questions with the same wording and different response definitions |
| `identical_stored_forms.csv`, `identical_stored_project_blocks.csv` | Forms and projects stored more than once |
| `metadata_feature_coverage.csv`, `field_type_summary.csv` | Use of REDCap features and field types |
| `expression_integrity_summary.csv` | Differences between two exports of the same expression |
| `quality_assurance_checks.csv` | Checks that the counts in the tables agree |

### Limitations

The screening rules are written in the script. They refer to the titles and acronyms of studies in the
portfolio, and one final check expects the number of source blocks included in the original analysis. The
rules must be reviewed before the script is used with another portfolio.

The analysis counts the repetition of recorded metadata. It does not establish that two questions have the
same meaning, or that a form was re-used.

### Fixed text in the output

Two of the tables are not calculated. `chapter_reporting_map.csv` and `author_review_queries.csv` contain text
that I wrote for the original analysis, including a summary of its findings. The text does not change with the
input, and must not be read as a result for another portfolio. `expression_integrity_examples.csv` reports four
named variables from one study, if they are present.

### Version

This is the original script, without changes. Its SHA-256 value is
`c1097548077aa5e75a99ae2384afe09858f9d79362260035e4d17d9038278296`.

## Figure 6.2

### Requirements

R, with base packages only.

### Input

A CSV file with one row for each study database. The reported hours are not distributed.

| Column | Contents |
|---|---|
| `study` | Label shown on the figure |
| `database_type` | `Clinical` or `Diary` |
| `build_hours` | Reported build effort, in decimal hours |
| `validation_hours` | Reported validation effort, in decimal hours |

If a study has no diary database, the row is omitted. A value of zero should not be entered in its place.

### Running the script

```bash
Rscript code/Figure_6_2_OVG_Reported_Effort.R reported_effort.csv
```

The figure is written to `Figure_6_2_output/` in PDF, SVG and PNG format.

### Version

This is an adaptation of the original script for publication. The original contained the reported hours and
checked their totals. In this version the hours are read from the input file, the totals are not checked, and
the number of rows and the limits of the axes are calculated from the input. The adapted script has not been
executed, because R was not available when the change was made.
