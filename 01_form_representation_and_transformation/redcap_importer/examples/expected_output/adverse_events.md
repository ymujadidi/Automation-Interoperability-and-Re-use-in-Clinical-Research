# Instrument `adverse_events`

- Form fingerprint: `4e58a0d8e15f69f6d0edc7440ccd52225a3ab28a8bbf87d1e701a7566d5e5fc1`
- Source fingerprint: `764b1c0e98226645b60d0ae428c463f61bee1aec3bb9d1e92b5a7a18731ce346`
- Events: not known
- Repeating: not known

## 1. Independent form-language representation

```
adverse_events : Form
  ae_any : Section  text = "Adverse events"
    ae_any : Question [0..1]  Enumeration E.ae_any
        text = "Any adverse event?"
        constraint = not (ae_any = null)
    ae_severity : Question [0..1]  Enumeration E.ae_severity
        text = "Severity"
        constraint = not (ae_any = 1 and not (ae_serious = null)) implies ae_severity = null
    ae_serious : Question [0..1]  Enumeration E.ae_severity
        text = "Serious?"
  mx_pain : Section  text = "Pain scores"
    mx_pain : Question [0..1]  Enumeration E.mx_pain
        text = "Pain at injection site"
    mx_swelling : Question [0..1]  Enumeration E.mx_pain
        text = "Swelling"
    ae_notes : Question [0..1]  DataType text
        text = "Notes (multi-line label)"
    ae_confirm : Question [0..*]  Enumeration E.ae_confirm
        text = "I confirm the AE log is complete"
  E.ae_any : Enumeration  1 = Yes; 0 = No
  E.ae_severity : Enumeration  1 = Mild; 2 = Moderate; 3 = Severe
  E.mx_pain : Enumeration  0 = None; 1 = Some; 2 = Severe
  E.ae_confirm : Enumeration  1 = 
```

## 2. Validation report

Valid Chapter 3 form design; no findings.

## 3. Source-to-target mapping

| Row | Field | Type | Became | Section | Properties |
|---|---|---|---|---|---|
| 11 | `ae_any` | yesno | Question; starts Section | ae_any | Variable / Field Name: **EXACT** → Question.name; Section.name (U3)<br>Form Name: **EXACT** → Form.name<br>Section Header: **EXACT** → Section ae_any.text<br>Field Type: **EXACT** → Question.valueSpace, Question.multiplicity (REDCap yes/no: codes 1 = Yes, 0 = No (fixed by REDCap))<br>Field Label: **EXACT** → Question.text<br>Required Field?: **EXACT** → Question.constraint (required) |
| 12 | `ae_severity` | dropdown | Question | ae_any | Variable / Field Name: **EXACT** → Question.name<br>Form Name: **EXACT** → Form.name<br>Field Type: **EXACT** → Question.valueSpace, Question.multiplicity (single choice)<br>Field Label: **EXACT** → Question.text<br>Choices, Calculations, OR Slider Labels: **EXACT** → Enumeration E.ae_severity (3 items)<br>Branching Logic (Show field only if...): **EXACT** → Question.constraint (show-if) |
| 13 | `ae_serious` | radio | Question | ae_any | Variable / Field Name: **EXACT** → Question.name<br>Form Name: **EXACT** → Form.name<br>Field Type: **EXACT** → Question.valueSpace, Question.multiplicity (single choice)<br>Field Label: **EXACT** → Question.text<br>Choices, Calculations, OR Slider Labels: **EXACT** → Enumeration E.ae_severity (3 items) |
| 14 | `mx_pain` | radio | Question; starts Section | mx_pain | Variable / Field Name: **EXACT** → Question.name; Section.name (U3)<br>Form Name: **EXACT** → Form.name<br>Section Header: **EXACT** → Section mx_pain.text<br>Field Type: **EXACT** → Question.valueSpace, Question.multiplicity (single choice)<br>Field Label: **EXACT** → Question.text<br>Choices, Calculations, OR Slider Labels: **EXACT** → Enumeration E.mx_pain (3 items)<br>Matrix Group Name: **PRESERVED** (matrix grouping is presentation; each row is a separate question (U21)) |
| 15 | `mx_swelling` | radio | Question | mx_pain | Variable / Field Name: **EXACT** → Question.name<br>Form Name: **EXACT** → Form.name<br>Field Type: **EXACT** → Question.valueSpace, Question.multiplicity (single choice)<br>Field Label: **EXACT** → Question.text<br>Choices, Calculations, OR Slider Labels: **EXACT** → Enumeration E.mx_pain (3 items)<br>Matrix Group Name: **PRESERVED** (matrix grouping is presentation; each row is a separate question (U21)) |
| 16 | `ae_notes` | notes | Question | mx_pain | Variable / Field Name: **EXACT** → Question.name<br>Form Name: **EXACT** → Form.name<br>Field Type: **EXACT** → Question.valueSpace, Question.multiplicity (long free text)<br>Field Label: **EXACT** → Question.text<br>Branching Logic (Show field only if...): **UNSUPPORTED** (not translated: it uses the REDCap function 'datediff(...)'; it contains the character ',', which cannot be translated) |
| 17 | `ae_confirm` | checkbox | Question | mx_pain | Variable / Field Name: **EXACT** → Question.name<br>Form Name: **EXACT** → Form.name<br>Field Type: **EXACT** → Question.valueSpace, Question.multiplicity (multiple choice: any number of options may be selected (U4))<br>Field Label: **EXACT** → Question.text<br>Choices, Calculations, OR Slider Labels: **EXACT** → Enumeration E.ae_confirm (1 items) |

## 4. Warnings and unsupported constructs

- **UNSUPPORTED** `RC-LOGIC-UNSUPPORTED` `ae_notes` (row 16): The branching logic (when this question is shown) could not be translated because it uses the REDCap function 'datediff(...)'; it contains the character ',', which cannot be translated. It is kept unchanged.
