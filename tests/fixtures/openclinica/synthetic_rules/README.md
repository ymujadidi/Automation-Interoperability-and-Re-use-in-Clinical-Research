# Synthetic OpenClinica rule files

These files were written for the tests. They are not exports from a study.

An OpenClinica 3 rules file has the root element `RuleImport`, which contains `RuleAssignment` and
`RuleDef` elements. The fixtures cover the cases in which a rules file is supplied with a CRF template.

| File | Case tested |
|---|---|
| `valid_rules.xml` | A valid file with two rules and three assignments. One assignment refers to a group |
| `second_ruleset.xml` | A second valid file, supplied together with the first |
| `malformed_rules.xml` | An XML file with an unclosed element |
| `not_rules.xml` | A valid XML file that contains no rules |

The assignments refer to item names in the CRF template used by the tests, so that the link between a
rule and its item can be checked. The fixtures test how a file is read. They do not represent the way
in which rules are written in practice, and are not used in any evaluation.
