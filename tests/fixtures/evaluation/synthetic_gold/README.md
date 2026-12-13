# Synthetic reference labels

These labels were written to test the calculation of precision, recall, F1, agreement, kappa and the
retrieval measures. They are not real adjudications and do not describe study questions. They are
excluded from empirical evaluation denominators and from every evaluation reported in the thesis.

The values are taken from the vocabularies of the reference model, because the code validates them. The
assignment of a value to a case is arbitrary.

| File | Contents |
|---|---|
| `labels.json` | A small set covering each classification, both partitions and both strengths of label |
| `leaky_labels.json` | A set in which one form lineage appears in two partitions. It is used to test that this is detected |
