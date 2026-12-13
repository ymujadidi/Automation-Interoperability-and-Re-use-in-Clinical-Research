# Instrument `enrolment`

- Form fingerprint: `ed44e6bc112c1e4dc7ab5f03c85171eb7f2f923ebfe81db84c14289a89103943`
- Source fingerprint: `ad78df5d588e545ffa5a933c6acdc6da377a9ccb294da023a128fa999446b408`
- Events: not known
- Repeating: not known

## 1. Independent form-language representation

```
enrolment : Form
  enrolment_section0 : Section
    record_id : Question [0..1]  DataType string
        text = "Participant ID"
    consent_date : Question [0..1]  DataType date
        text = "Date of consent"
        constraint = not (consent_date = null)
  sex : Section  text = "Demographics"
    sex : Question [0..1]  Enumeration E.sex
        text = "Sex"
        constraint = not (sex = null)
    age : Question [0..1]  DataType integer
        text = "Age (years)"
        constraint = not (age = null) and 18 <= age and age <= 65
    pregnant : Question [0..1]  Enumeration E.pregnant
        text = "Is the participant pregnant?"
        constraint = (not (sex = 2) implies pregnant = null) and (sex = 2 implies not (pregnant = null))
  symptoms : Section  text = "Clinical history"
    symptoms : Question [0..*]  Enumeration E.symptoms
        text = "Symptoms (tick all that apply)"
    symptom_other : Question [0..1]  DataType string
        text = "Other symptom"
    site_code : Question [0..1]  DataType string
        text = "Site code"
  E.sex : Enumeration  1 = Male; 2 = Female
  E.pregnant : Enumeration  1 = Yes; 0 = No
  E.symptoms : Enumeration  1 = Fever; 2 = Headache, severe; 3 = Rash
```

## 2. Validation report

Valid Chapter 3 form design; no findings.

## 3. Source-to-target mapping

| Row | Field | Type | Became | Section | Properties |
|---|---|---|---|---|---|
| 1 | `record_id` | text | Question | enrolment_section0 | Variable / Field Name: **EXACT** → Question.name<br>Form Name: **EXACT** → Form.name<br>Field Type: **EXACT** → Question.valueSpace, Question.multiplicity (free-text entry; data type from the validation type)<br>Field Label: **EXACT** → Question.text |
| 2 | `consent_date` | text | Question | enrolment_section0 | Variable / Field Name: **EXACT** → Question.name<br>Form Name: **EXACT** → Form.name<br>Field Type: **EXACT** → Question.valueSpace, Question.multiplicity (free-text entry; data type from the validation type)<br>Field Label: **EXACT** → Question.text<br>Text Validation Type OR Show Slider Number: **EXACT** → DataType date (display order DMY is presentation only)<br>Text Validation Max: **UNSUPPORTED** (bound not expressible in the constraint language; kept unchanged)<br>Required Field?: **EXACT** → Question.constraint (required) |
| 3 | `sex` | radio | Question; starts Section | sex | Variable / Field Name: **EXACT** → Question.name; Section.name (U3)<br>Form Name: **EXACT** → Form.name<br>Section Header: **APPROXIMATE** → Section sex.text (formatting removed; original kept)<br>Field Type: **EXACT** → Question.valueSpace, Question.multiplicity (single choice)<br>Field Label: **EXACT** → Question.text<br>Choices, Calculations, OR Slider Labels: **EXACT** → Enumeration E.sex (2 items)<br>Required Field?: **EXACT** → Question.constraint (required) |
| 4 | `age` | text | Question | sex | Variable / Field Name: **EXACT** → Question.name<br>Form Name: **EXACT** → Form.name<br>Field Type: **EXACT** → Question.valueSpace, Question.multiplicity (free-text entry; data type from the validation type)<br>Field Label: **EXACT** → Question.text<br>Text Validation Type OR Show Slider Number: **EXACT** → DataType integer<br>Text Validation Min: **EXACT** → Question.constraint (range)<br>Text Validation Max: **EXACT** → Question.constraint (range)<br>Required Field?: **EXACT** → Question.constraint (required) |
| 5 | `pregnant` | yesno | Question | sex | Variable / Field Name: **EXACT** → Question.name<br>Form Name: **EXACT** → Form.name<br>Field Type: **EXACT** → Question.valueSpace, Question.multiplicity (REDCap yes/no: codes 1 = Yes, 0 = No (fixed by REDCap))<br>Field Label: **EXACT** → Question.text<br>Branching Logic (Show field only if...): **EXACT** → Question.constraint (show-if)<br>Required Field?: **EXACT** → Question.constraint (required) |
| 6 | `symptoms` | checkbox | Question; starts Section | symptoms | Variable / Field Name: **EXACT** → Question.name; Section.name (U3)<br>Form Name: **EXACT** → Form.name<br>Section Header: **EXACT** → Section symptoms.text<br>Field Type: **EXACT** → Question.valueSpace, Question.multiplicity (multiple choice: any number of options may be selected (U4))<br>Field Label: **EXACT** → Question.text<br>Choices, Calculations, OR Slider Labels: **EXACT** → Enumeration E.symptoms (3 items) |
| 7 | `symptom_other` | text | Question | symptoms | Variable / Field Name: **EXACT** → Question.name<br>Form Name: **EXACT** → Form.name<br>Field Type: **EXACT** → Question.valueSpace, Question.multiplicity (free-text entry; data type from the validation type)<br>Field Label: **EXACT** → Question.text<br>Branching Logic (Show field only if...): **UNSUPPORTED** (not translated: it tests an individual checkbox option ('[symptoms(3)]'); the form language has no agreed notation for this yet)<br>Required Field?: **UNSUPPORTED** (required only when shown, and the showing condition was not translated)<br>Field Annotation: **PRESERVED** (action tags @CHARLIMIT @QA-CHECK) |
| 8 | `bmi` | calc | not represented | symptoms | Variable / Field Name: **PRESERVED** (field not represented)<br>Form Name: **EXACT** → Form.name<br>Field Type: **PRESERVED** (calculated field: a value derived by REDCap, not a question (Chapter 3 questionFieldTypes; U1))<br>Field Label: **PRESERVED** (text of a field that is not a question)<br>Choices, Calculations, OR Slider Labels: **PRESERVED** (calculation; derived value not represented (U1)) |
| 9 | `info_text` | descriptive | not represented | symptoms | Variable / Field Name: **PRESERVED** (field not represented)<br>Form Name: **EXACT** → Form.name<br>Field Type: **PRESERVED** (descriptive text displayed on the form: not a question (U1))<br>Field Label: **PRESERVED** (text of a field that is not a question) |
| 10 | `site_code` | text | Question | symptoms | Variable / Field Name: **EXACT** → Question.name<br>Form Name: **EXACT** → Form.name<br>Field Type: **EXACT** → Question.valueSpace, Question.multiplicity (free-text entry; data type from the validation type)<br>Field Label: **EXACT** → Question.text<br>Text Validation Type OR Show Slider Number: **UNSUPPORTED** → DataType string (validation type 'site_format' is not a standard REDCap type; the check it performs is unknown)<br>Field Annotation: **PRESERVED** (action tags @HIDDEN @IF @READONLY) |

## 4. Warnings and unsupported constructs

- **INFO** `RC-RECORD-ID` `record_id` (row 1): This is the project's record identifier (the first field of the data dictionary). It is represented as a question, as in thesis Chapter 3 Figure 11.
- **UNSUPPORTED** `RC-BOUND-NOT-REPRESENTED` `consent_date` (row 2): The minimum/maximum (max 'today') could not be expressed: bounds are only represented for numeric answers. The values are kept unchanged.
- **UNSUPPORTED** `RC-LOGIC-UNSUPPORTED` `symptom_other` (row 7): The branching logic (when this question is shown) could not be translated because it tests an individual checkbox option ('[symptoms(3)]'); the form language has no agreed notation for this yet. It is kept unchanged.
- **UNSUPPORTED** `RC-REQUIRED-CONDITIONAL` `symptom_other` (row 7): The question is required only when it is shown, and the showing condition could not be translated, so the requirement is not represented. It is kept unchanged.
- **WARNING** `RC-ACTION-TAG-ANSWERS` `symptom_other` (row 7): The annotation uses @CHARLIMIT, which restricts the answers REDCap accepts. This is kept unchanged but is not part of the question's response list or constraint.
- **INFO** `RC-ACTION-TAG-OTHER` `symptom_other` (row 7): The annotation uses @QA-CHECK, which this importer does not recognise (often a tag from a REDCap external module). It is kept unchanged.
- **UNSUPPORTED** `RC-VALIDATION-UNKNOWN` `site_code` (row 10): The validation type 'site_format' is not a standard REDCap type, so the check it applies is unknown. The answer is treated as text; the validation type is kept unchanged.
- **INFO** `RC-NOT-QUESTIONS`: Fields that are not questions in the independent form language (1 calc, 1 descriptive) are kept unchanged as REDCap source information.
