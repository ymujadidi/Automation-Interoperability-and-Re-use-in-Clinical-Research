# Amendment: re-analysis of existing reviews

Experiment identifier: `ch5_llm_retrospective_reviewed_v1`

This amendment replaces the requirement for new reviews in the [protocol](../PROTOCOL.md). It was written before any
model was run. The experiment was not executed.

## Scope

The analysis uses the completed assessments of Reviewer A and Reviewer B. No new review or adjudication is planned. It
examines whether W, F and S change the agreement of a model with each reviewer. It does not estimate clinical truth or
performance on new forms.

The reviewers assessed the complete evidence and not the wording alone. The analysis therefore cannot show whether an
abstention under W was justified.

The distribution of the reviewers' labels had been inspected when the design was written. The design is retrospective.

## Reference

1. The model is scored against Reviewer A and Reviewer B separately, on the same cases.
2. Cases on which the reviewers agree are reported as a secondary analysis.
3. The relation is derived from the assessment of each reviewer separately, by the same rules.
4. A joint reference exists only where the two derived relations are the same. Other cases are recorded as a
   disagreement.
5. Assessments of different dimensions are not combined across reviewers.
6. A reviewer is not preferred because the model agrees with that reviewer.

Labels proposed by a language model are not used as a reference.

## Selection of cases

| Task | Cases | Selection |
|---|---|---|
| Semantic assessment | 50 pairs: 25 from REDCap and 25 from OpenClinica 3 | Ascending SHA-256 of `seed\|task\|analysis_id` within each platform |
| Classification, secondary | 50 occurrences: 25 from each platform | The same procedure, with a different task |

The seed is `ch5-retrospective-20260909-v1`. Labels and model responses are not used in the selection. The two samples
are separate.

A case is excluded if its source form is missing, or if the source differs materially from the evidence that the
reviewers saw. Exclusions are made before the run, apply to every condition and model, and are recorded with the reason.
Excluded cases are not replaced.

## Evidence

The evidence is prepared from the source forms. It is not reconstructed from the review workbooks, which are used only to
confirm that the evidence corresponds. Classifications, reference judgements, reviewer comments and semantic relations
are not included in a prompt.

## Tasks

The primary task is the assessment of D1 to D6, and D4q where it applies. The relation is derived from the result. The
secondary task is the classification of role, domain and intent from the source question. It is a separate request and
does not mention a reference item.

## Requests

Each case is run once for each model and condition: 300 requests for the primary task with two models, and 300 for the
secondary task. Requests are independent and contain no earlier conversation. Their order is balanced and fixed by the
seed. The interface is tested with synthetic cases only. If one model is not available, the other is reported alone.

## Measures

For each dimension and reviewer, the analysis reports:

- the proportion of cases for which a determinate state was returned;
- exact agreement over all cases, including unknown;
- exact agreement among cases with a determinate state;
- recovery of the determinate states given by the reviewer;
- incorrect, unknown, invalid and failed responses, separately.

For the derived relation, it reports recovery of the determinate relations, exact agreement including `abstain`, the
precision and recall of `doesNotMatch`, and the sensitivity and precision of abstention. A measure is not calculated for a
relation that does not occur in the reference.

For D4q, the request by the model is compared with the D4 state given by each reviewer. The state is scored only where the
reviewer's D4 state requires it. An omitted assessment is unsuccessful and is not changed to unknown.

In the classification task, `vocabulary_gap`, `insufficient_evidence` and `ambiguous_between` describe why no value was
assigned. They are not additional classes.

Differences between conditions are calculated on the same cases and reported as improved, unchanged or worsened. The
analysis is descriptive.

## Limits

A reference in a response to a fact in the input shows that the fact exists. It does not show that the fact supports the
response. The analysis does not provide an independent validation of the reference model, and does not show a reduction in
the work of reviewers.
