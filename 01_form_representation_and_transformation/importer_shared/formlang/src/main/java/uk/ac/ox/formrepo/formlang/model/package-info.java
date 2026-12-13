/**
 * Classes of the independent form language (thesis Chapter 3, Figure 8).
 *
 * <p>The objects are immutable. They are deliberately <em>permissive</em>: a mandatory attribute
 * may be {@code null} so that a reconstruction which is incomplete can still be represented and
 * then reported by {@link uk.ac.ox.formrepo.formlang.validation.FormValidator}, rather than failing
 * with an exception that hides the other problems. A form is a valid Chapter 3 form design only if
 * the validator reports no errors.
 *
 * <p>Cardinalities from Chapter 3:
 * <pre>
 * Model      name : Name[1..1]   text : Text[0..1]   constraint : Constraint[0..1]
 * Form       sections {ordered, unique}   enumerations (composed by the form)
 * Section    subsections {ordered, unique}   questions {ordered, unique}
 * Question   multiplicity : Multiplicity[1..1]   units : Units[0..1]   valueSpace [1..1]
 * Enumeration text : Text[0..1]   items (EnumItem, text : Text[0..1])
 * </pre>
 */
package uk.ac.ox.formrepo.formlang.model;
