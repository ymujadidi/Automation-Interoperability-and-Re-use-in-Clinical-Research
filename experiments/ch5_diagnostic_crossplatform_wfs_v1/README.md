# Selection of the diagnostic forms

This script selected the material for a diagnostic comparison across platforms. It identifies one OpenClinica
form and one REDCap form with comparable clinical content, and prepares their questions. No language model is
used.

The forms were selected by rule before any model was run. Two forms that ask about different subjects would
measure the difference between the forms, and not the effect of the evidence shown to the model.

## Selection rules

- Only components that are eligible for semantic linking and have question wording are considered.
- Similarity is calculated for each question by TF-IDF. Only specific clinical labels are compared. Generic
  labels such as *Date* and *If other* are excluded, because they occur in most forms.
- A pair of forms qualifies if at least three questions have a similarity of 0.50 or above, and one of them has
  a similarity of 0.75 or above.
- Forms with a Jaccard similarity of 0.8 or above in their question wording are treated as copies, and one is
  retained. Preference is given to a form of approximately 10 to 25 questions, then to a form reviewed by both
  reviewers, and then to the order of the form names.
- Two forms with a Jaccard similarity of 0.8 or above in their names are treated as a likely copy and excluded.
- The type of form is used only to separate pairs that are otherwise equal.
- The similarity of complete forms is not used, because it favours forms that share administrative text.

The random seed is `ch5-diag-wfs-20260911`. Reference classifications are used only where both reviewers agreed.

## Inputs

The script reads the reference model, the imported source forms in
`experiments/ch5_llm_semantics/work/retrospective/` and the prepared reviews in
`experiments/ch5_llm_semantics/restricted/`. They are not distributed. Their format is described in
[`docs/INPUT_FORMATS.md`](../../docs/INPUT_FORMATS.md#supplementary-comparison).

## Running the script

```bash
python experiments/ch5_diagnostic_crossplatform_wfs_v1/_prepare.py
```

The selected questions, their facts, the evidence for W, F and S and the check that F and S are equivalent are
written to this directory. The material of the [final diagnostic](../final_diagnostic_wfs_cross_model/) was
developed from this selection.
