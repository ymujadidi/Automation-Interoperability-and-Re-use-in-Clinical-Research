/**
 * The constraint sub-language of thesis Chapter 3 ("Checks and Actions").
 *
 * <pre>
 * constraint ::= expression "=" expression | expression "&lt;" expression | ...
 *              | constraint "and" constraint | constraint "or" constraint
 *              | constraint "implies" constraint | "not" constraint
 * expression ::= expression "+" expression | expression "-" expression | ...
 *              | path | value
 * path       ::= path "." name | name
 * </pre>
 *
 * <p>Chapter 3 elides part of each production with "...". This implementation completes them with
 * the relations {@code = <> < <= > >=} (Chapter 3 Figure 11 itself uses {@code <=}) and the
 * arithmetic operators {@code + - * /}. Values are numbers, double-quoted strings and
 * {@code null}. A name that is not a plain identifier (e.g. a section called
 * {@code Eligibility Criteria}) is written between back-quotes. These completions are recorded in
 * importer_shared/README.md.
 *
 * <p>Precedence, loosest first: {@code implies} (right associative), {@code or}, {@code and},
 * {@code not}, relations, {@code + -}, {@code * /}.
 */
package uk.ac.ox.formrepo.formlang.constraint;
