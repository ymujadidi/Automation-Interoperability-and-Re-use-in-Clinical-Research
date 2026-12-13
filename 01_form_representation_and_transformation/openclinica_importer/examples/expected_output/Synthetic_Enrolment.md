# OpenClinica 3 CRF `Synthetic_Enrolment` version `1.0`

- Source file: `synthetic_enrolment.xls` (OpenClinica CRF Design Template v3.10)
- Source SHA-256: `57a596c7f15287f90c24c384e720d7d633fc346b7ab42e23399bb42288647897`
- Transformation version: `openclinica3-formlang/1`
- Form fingerprint: `859aae7e2ef15807ccd8c072dd2e2ae01859d4669d626757a383a48bd1539cb5`
- Source fingerprint: `a6cd59b4a219181361f50514692fb12f033724c59757cc24b59b08aa8b5fa528`
- Rows: 1 CRF, 2 sections, 2 groups, 6 items; 5 questions; valid: true; 0 errors, 2 unsupported, 0 warnings

## 1. Independent form-language representation

```
Synthetic_Enrolment : Form
  Demographics : Section  text = "Demographics"
    sex : Question [0..1]  Enumeration E.sex
        text = "Sex"
        constraint = not (sex = null)
    age : Question [0..1]  DataType integer  units = years
        text = "Age"
        constraint = not (age = null) and 18 <= age and age <= 55
    pregnant : Question [0..1]  Enumeration E.yesno
        text = "Currently pregnant?"
        constraint = (not (sex = 2) implies pregnant = null) and (sex = 2 implies not (pregnant = null))
  Medication : Section  text = "Medication history"
    taking_med : Question [0..1]  Enumeration E.yesno
        text = "Taking any medication?"
        constraint = not (taking_med = null)
    med_name : Question [0..*]  DataType string
        text = "Medication name"
  E.sex : Enumeration  1 = Male; 2 = Female
  E.yesno : Enumeration  1 = Yes; 0 = No
```

## 2. Validation report

Valid Chapter 3 form design; no findings.

## 3. Source-to-target mapping

| Sheet | Row | Key | Became | Properties |
|---|---|---|---|---|
| CRF | 2 | `Synthetic_Enrolment` | Form Synthetic_Enrolment | CRF_NAME: **EXACT** → Form.name<br>VERSION: **PRESERVED** (the CRF version; recorded as the design's source version (provenance, O9))<br>VERSION_DESCRIPTION: **PRESERVED** (version documentation; not part of the form language)<br>REVISION_NOTES: **PRESERVED** (version documentation; not part of the form language) |
| Sections | 2 | `Demographics` | Section Demographics | SECTION_LABEL: **EXACT** → Section.name (O1)<br>SECTION_TITLE: **EXACT** → Section.text (O1) |
| Sections | 3 | `Medication` | Section Medication | SECTION_LABEL: **EXACT** → Section.name (O1)<br>SECTION_TITLE: **EXACT** → Section.text (O1) |
| Groups | 2 | `Demo` | kept as source information | GROUP_LABEL: **PRESERVED** (non-repeating (logical) group: no contribution to the semantics of the data (Chapter 3))<br>GROUP_LAYOUT: **PRESERVED** (non-repeating (logical) group: no contribution to the semantics of the data (Chapter 3)) |
| Groups | 3 | `Meds` | repeating group (O3) | GROUP_LABEL: **APPROXIMATE** → Question.multiplicity 0..* of its items (O3) (repeating table: its items may have several answers; which answers form one row is not represented)<br>GROUP_LAYOUT: **APPROXIMATE** → Question.multiplicity 0..* of its items (O3) (repeating table: its items may have several answers; which answers form one row is not represented)<br>GROUP_HEADER: **PRESERVED** (presentation only)<br>GROUP_REPEAT_MAX: **PRESERVED** (maximum number of rows, enforced by OpenClinica's data-entry screens only; not represented (O3)) |
| Items | 2 | `sex` | Question sex (in Demographics) | ITEM_NAME: **EXACT** → Question.name<br>DESCRIPTION_LABEL: **PRESERVED** (data-dictionary description, not shown on the form)<br>LEFT_ITEM_TEXT: **EXACT** → Question.text (O2)<br>SECTION_LABEL: **EXACT** → the Section the question belongs to<br>GROUP_LABEL: **PRESERVED** (non-repeating (logical) group: not represented (Chapter 3))<br>RESPONSE_TYPE: **EXACT** → Question.valueSpace, Question.multiplicity (single choice)<br>RESPONSE_LABEL: **EXACT** → Enumeration E.sex (O8)<br>RESPONSE_OPTIONS_TEXT: **EXACT** → Enumeration E.sex item texts<br>RESPONSE_VALUES_OR_CALCULATIONS: **EXACT** → Enumeration E.sex item codes<br>DATA_TYPE: **PRESERVED** (data type of the response values (codes))<br>REQUIRED: **EXACT** → Question.constraint (required) |
| Items | 3 | `age` | Question age (in Demographics) | ITEM_NAME: **EXACT** → Question.name<br>DESCRIPTION_LABEL: **PRESERVED** (data-dictionary description, not shown on the form)<br>LEFT_ITEM_TEXT: **EXACT** → Question.text (O2)<br>UNITS: **EXACT** → Question.units<br>SECTION_LABEL: **EXACT** → the Section the question belongs to<br>GROUP_LABEL: **PRESERVED** (non-repeating (logical) group: not represented (Chapter 3))<br>RESPONSE_TYPE: **EXACT** → Question.valueSpace, Question.multiplicity (single-line entry; data type from DATA_TYPE)<br>DATA_TYPE: **EXACT** → DataType integer<br>VALIDATION: **EXACT** → Question.constraint (O6)<br>VALIDATION_ERROR_MESSAGE: **PRESERVED** (message shown when the validation fails)<br>REQUIRED: **EXACT** → Question.constraint (required) |
| Items | 4 | `pregnant` | Question pregnant (in Demographics) | ITEM_NAME: **EXACT** → Question.name<br>DESCRIPTION_LABEL: **PRESERVED** (data-dictionary description, not shown on the form)<br>LEFT_ITEM_TEXT: **EXACT** → Question.text (O2)<br>SECTION_LABEL: **EXACT** → the Section the question belongs to<br>RESPONSE_TYPE: **EXACT** → Question.valueSpace, Question.multiplicity (single choice)<br>RESPONSE_LABEL: **EXACT** → Enumeration E.yesno (O8)<br>RESPONSE_OPTIONS_TEXT: **EXACT** → Enumeration E.yesno item texts<br>RESPONSE_VALUES_OR_CALCULATIONS: **EXACT** → Enumeration E.yesno item codes<br>DATA_TYPE: **PRESERVED** (data type of the response values (codes))<br>REQUIRED: **EXACT** → Question.constraint (required)<br>ITEM_DISPLAY_STATUS: **EXACT** → Question.constraint (show-if, O7)<br>SIMPLE_CONDITIONAL_DISPLAY: **EXACT** → Question.constraint (show-if, O7) |
| Items | 5 | `bmi` | kept as source information (in Demographics) | ITEM_NAME: **PRESERVED** (item not represented)<br>DESCRIPTION_LABEL: **PRESERVED** (data-dictionary description, not shown on the form)<br>LEFT_ITEM_TEXT: **PRESERVED** (item not represented)<br>SECTION_LABEL: **PRESERVED** (item not represented)<br>RESPONSE_TYPE: **PRESERVED** (calculated item: a value derived by OpenClinica from other items, not a question (O4, as REDCap U1))<br>RESPONSE_LABEL: **PRESERVED** (no response options)<br>RESPONSE_VALUES_OR_CALCULATIONS: **PRESERVED** (calculation; derived value not represented (O4))<br>DATA_TYPE: **PRESERVED** (item not represented) |
| Items | 6 | `taking_med` | Question taking_med (in Medication) | ITEM_NAME: **EXACT** → Question.name<br>DESCRIPTION_LABEL: **PRESERVED** (data-dictionary description, not shown on the form)<br>LEFT_ITEM_TEXT: **EXACT** → Question.text (O2)<br>SECTION_LABEL: **EXACT** → the Section the question belongs to<br>RESPONSE_TYPE: **EXACT** → Question.valueSpace, Question.multiplicity (single choice)<br>RESPONSE_LABEL: **EXACT** → Enumeration E.yesno (O8)<br>DATA_TYPE: **PRESERVED** (data type of the response values (codes))<br>REQUIRED: **EXACT** → Question.constraint (required) |
| Items | 7 | `med_name` | Question med_name (in Medication) | ITEM_NAME: **EXACT** → Question.name<br>DESCRIPTION_LABEL: **PRESERVED** (data-dictionary description, not shown on the form)<br>LEFT_ITEM_TEXT: **EXACT** → Question.text (O2)<br>SECTION_LABEL: **EXACT** → the Section the question belongs to<br>GROUP_LABEL: **APPROXIMATE** → Question.multiplicity 0..* (O3) (member of a repeating table; the row structure is not represented)<br>RESPONSE_TYPE: **EXACT** → Question.valueSpace, Question.multiplicity (single-line entry; data type from DATA_TYPE)<br>DATA_TYPE: **EXACT** → DataType string<br>VALIDATION: **UNSUPPORTED** (not expressible in the constraint language; kept unchanged)<br>VALIDATION_ERROR_MESSAGE: **PRESERVED** (message shown when the validation fails) |

## 4. Warnings and unsupported constructs

- **UNSUPPORTED** `OC-VALIDATION-REGEXP` `med_name` (row 7): The validation is a regular expression (regexp: /[A-Za-z ]+/), which the constraint language cannot express. It is kept unchanged with its error message.
- **UNSUPPORTED** `OC-GRID-ROWS`: Group 'Meds' is a repeating table (GRID): each row records one entry across the items med_name. The form language has no structured value space, so each of these items is a question that may have several answers (0..*), and which answers belong to the same row is not represented (O3). The group is kept unchanged.
- **INFO** `OC-NOT-QUESTIONS`: Items that are not questions in the independent form language (1 calculation) are kept unchanged as OpenClinica source information.
