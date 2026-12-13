# Rules of the recurrence analysis

## Units

**Source block.** A continuous sequence of rows with the same study name. Blocks are numbered in the order in
which they occur in the source.

**Provisional family.** Projects that share an explicit acronym or a distinctive title. The grouping was made
by the analyst and is not a verified count of studies or protocols.

**Form occurrence.** One form name within a source block. Forms in different blocks are separate occurrences,
even if their content is identical.

**Field occurrence.** One row of the source metadata. Descriptive, calculated and file fields are reported
separately from fields that accept an answer.

## Eligibility

Source blocks related to a study are included. Blocks used for administration or training, blocks marked as
inactive or in development, repeated copies of a block, and blocks whose purpose could not be resolved are
excluded from the primary analysis. The decision and its reason are recorded for each block.

## Levels of comparison

| Level | Properties compared |
|---|---|
| Prompt | The field label, with Unicode and white space normalised. Case and numbers are retained. No stemming, paraphrase or clinical interpretation is applied |
| Prompt and response | The prompt, field type, choices or calculation, field note, validation type, minimum and maximum |
| Recorded context | The previous level, with the form name, section header, branching logic, required flag, annotation, identifier flag, matrix group and matrix ranking |
| Complete record | All 18 columns of the data dictionary, without normalisation |

Two forms are identical if the sequence of their field records is identical at the level of the complete
record.

## Classes of recurrence

Each field occurrence belongs to one class:

1. it occurs once;
2. it is repeated within one source block only;
3. it occurs in more than one block of the same provisional family;
4. it occurs in two or more provisional families.

The denominator is the number of `text`, `radio`, `dropdown`, `textarea`, `checkbox` and `yesno` fields with a
label. It does not represent a number of clinical concepts or unique questions.

## Comparison of exports

Branching logic, calculations and annotations are compared for variables that occur in both the portfolio
export and the individual export of a study. The script tests whether a difference could be explained by the
removal of text between angle brackets. Such a match is consistent with damage during processing, but does not
prove how the difference arose, and does not show a fault in the study database.

## Limits of interpretation

- Study phase and type are taken from the study register. Conflicting and missing values are reported.
- The order of rows and the properties of the workbook do not establish when a form was written, changed or
  copied.
- No classification or semantic relation from Chapter 5 is used.
- The analysis does not estimate hours saved, transfer of validation or errors prevented.
