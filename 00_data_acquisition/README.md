# 00: Data acquisition

The research described in the thesis uses the data dictionaries of the studies held in a REDCap instance.
The REDCap interface exports the dictionary of one project at a time. These scripts read the metadata
tables of the REDCap database and write the dictionaries of all projects in the same format.

They read form designs only and do not query the tables that hold participant records.

## Scripts

| Script | Output |
|---|---|
| `code/export_per_project.py` | One `Variable_Dictionary.csv` and one `project_info.txt` for each project |
| `code/export_combined.py` | One spreadsheet with the fields of every project and a `Study Name` column |
| `code/convert_xml_crfs.py` | CSV files converted from REDCap XML form definitions. No database is needed |

The columns and their order are those of a data dictionary downloaded from REDCap. The correspondence
between database columns and dictionary columns is defined in
[`dictionary_schema.py`](code/redcap_export/dictionary_schema.py). Two conventions apply:

- The field `<form>_complete`, which REDCap adds to every form, is excluded, because it is not part of the
  form as designed. `--include-status` retains it.
- Line breaks in labels and branching logic are replaced by spaces.

## Installation

The scripts require Python 3.12. From the repository root:

```bash
pip install -e ".[acquisition]"
```

## Configuration

Connection details are read from environment variables. They are listed in
[`redcap_export.env.example`](configuration/redcap_export.env.example). From this directory:

```bash
cp configuration/redcap_export.env.example .env
# Enter the connection details in .env
set -a; source .env; set +a
```

The database account should have permission to read only. The scripts open a read-only transaction and
issue `SELECT` statements only. An SSH key is preferable to a password. The file `.env` is ignored by Git
and must not be committed.

## Running the scripts

```bash
python code/export_per_project.py --output redcap_metadata_exports
python code/export_combined.py --output All_Studies_Metadata.xlsx
python code/convert_xml_crfs.py --input xml --output csv --combined DataDictionary.csv
```

`--only-projects` restricts the first script to the project identifiers given.

The exported dictionaries are not included in this repository. They contain the questions of each study
as written. See [`DATA_AVAILABILITY.md`](../DATA_AVAILABILITY.md).
