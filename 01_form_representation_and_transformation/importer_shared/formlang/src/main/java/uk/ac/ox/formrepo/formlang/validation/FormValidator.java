package uk.ac.ox.formrepo.formlang.validation;

import java.util.ArrayList;
import java.util.HashMap;
import java.util.HashSet;
import java.util.IdentityHashMap;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import uk.ac.ox.formrepo.formlang.constraint.Constraint;
import uk.ac.ox.formrepo.formlang.constraint.Expression;
import uk.ac.ox.formrepo.formlang.model.EnumItem;
import uk.ac.ox.formrepo.formlang.model.Enumeration;
import uk.ac.ox.formrepo.formlang.model.Form;
import uk.ac.ox.formrepo.formlang.model.Model;
import uk.ac.ox.formrepo.formlang.model.Name;
import uk.ac.ox.formrepo.formlang.model.Question;
import uk.ac.ox.formrepo.formlang.model.Section;

/**
 * Checks a form design against the invariants of the Chapter 3 language (see {@link Rule}).
 *
 * <p>Some Chapter 3 invariants hold by construction in this implementation and need no check:
 * <ul>
 *   <li>subsection cycles cannot be built from immutable objects;</li>
 *   <li>every enumeration item is held by exactly one enumeration object;</li>
 *   <li>composition order is list order, so it is always defined.</li>
 * </ul>
 * Sharing the <em>same object</em> in two places is still possible and is reported as
 * {@link Rule#V2_SINGLE_OWNER}.
 *
 * <p>The validator is deterministic: the same form always gives the same findings in the same
 * order.
 */
public final class FormValidator {

    private final List<Finding> findings = new ArrayList<>();
    private final Map<Object, String> seen = new IdentityHashMap<>();
    /** Every question with the names of its enclosing sections (outermost first). */
    private final List<QuestionAt> questions = new ArrayList<>();
    private final Form form;

    private record QuestionAt(Question question, List<String> sections, String location) {
    }

    private FormValidator(Form form) {
        this.form = form;
    }

    public static ValidationReport validate(Form form) {
        FormValidator v = new FormValidator(form);
        v.run();
        return new ValidationReport(v.findings);
    }

    private void run() {
        String formLocation = label(form.name());
        requireName(form, formLocation);

        checkEnumerations(formLocation);
        siblingNames(form.sections(), formLocation, "sections");
        for (Section s : form.sections()) {
            section(s, List.of(), formLocation);
        }
        duplicateQuestionNames(formLocation);

        // Constraints are checked last, once every question is known.
        constraintPaths(form, formLocation);
        for (Section s : form.sections()) {
            sectionConstraints(s, formLocation);
        }
        for (QuestionAt q : questions) {
            constraintPaths(q.question(), q.location());
        }
    }

    // ---- Structure -------------------------------------------------------------------------

    private void section(Section s, List<String> enclosing, String parentLocation) {
        String location = parentLocation + " / " + label(s.name());
        if (owned(s, location)) {
            return;
        }
        requireName(s, location);
        List<String> path = append(enclosing, s.name() == null ? "" : s.name().value());

        siblingNames(s.subsections(), location, "subsections");
        siblingNames(s.questions(), location, "questions");
        for (Section sub : s.subsections()) {
            section(sub, path, location);
        }
        for (Question q : s.questions()) {
            question(q, path, location);
        }
    }

    private void question(Question q, List<String> enclosing, String parentLocation) {
        String location = parentLocation + " / " + label(q.name());
        if (owned(q, location)) {
            return;
        }
        requireName(q, location);
        questions.add(new QuestionAt(q, enclosing, location));

        if (q.multiplicity() == null) {
            add(Rule.V8_MULTIPLICITY, location, "The question has no multiplicity (how many answers it allows).");
        } else if (!q.multiplicity().isWellFormed()) {
            add(Rule.V8_MULTIPLICITY, location,
                    "The multiplicity " + q.multiplicity() + " is not meaningful (lower bound must not exceed upper bound, and upper bound must be at least 1).");
        }

        if (q.valueSpace() == null) {
            add(Rule.V5_VALUE_SPACE_REQUIRED, location,
                    "The question has no value space: it does not say what kind of answer is collected.");
        } else if (q.valueSpace() instanceof Enumeration e && !form.enumerations().contains(e)) {
            add(Rule.V6_ENUMERATION_IN_FORM, location,
                    "The question uses the response list '" + e.name() + "', which is not one of this form's response lists.");
        }
    }

    /** Records that an object has been placed; reports it if it was already placed elsewhere. */
    private boolean owned(Object item, String location) {
        String previous = seen.putIfAbsent(item, location);
        if (previous != null) {
            add(Rule.V2_SINGLE_OWNER, location,
                    "The same " + ((Model) item).modelKind().toLowerCase() + " also appears at " + previous
                            + "; each section and question must appear exactly once.");
            return true;
        }
        return false;
    }

    private void requireName(Model m, String location) {
        if (m.name() == null || m.name().isBlank()) {
            add(Rule.V1_NAME_REQUIRED, location, "The " + m.modelKind().toLowerCase() + " has no name.");
        }
    }

    private void siblingNames(List<? extends Model> siblings, String location, String what) {
        Map<String, Integer> counts = new LinkedHashMap<>();
        for (Model m : siblings) {
            if (m.name() != null && !m.name().isBlank()) {
                counts.merge(m.name().value(), 1, Integer::sum);
            }
        }
        counts.forEach((name, n) -> {
            if (n > 1) {
                add(Rule.V11_SIBLING_NAMES, location,
                        n + " " + what + " are called '" + name + "'; they cannot be told apart by name.");
            }
        });
    }

    private void duplicateQuestionNames(String formLocation) {
        Map<String, Integer> counts = new LinkedHashMap<>();
        for (QuestionAt q : questions) {
            if (q.question().name() != null && !q.question().name().isBlank()) {
                counts.merge(q.question().name().value(), 1, Integer::sum);
            }
        }
        counts.forEach((name, n) -> {
            if (n > 1) {
                add(Rule.V13_DUPLICATE_QUESTION_NAME, formLocation,
                        n + " questions in this form are called '" + name
                                + "'; a rule that refers to '" + name + "' must also name its section.");
            }
        });
    }

    // ---- Value spaces ----------------------------------------------------------------------

    private void checkEnumerations(String formLocation) {
        Map<Name, Enumeration> byName = new HashMap<>();
        for (Enumeration e : form.enumerations()) {
            String location = formLocation + " / response list " + label(e.name());
            if (e.name().isBlank()) {
                add(Rule.V1_NAME_REQUIRED, location, "The response list has no identifier.");
            }
            Enumeration other = byName.putIfAbsent(e.name(), e);
            if (other != null && !other.equals(e)) {
                add(Rule.V6B_ENUMERATION_ID_UNIQUE, location,
                        "Two different response lists have the identifier '" + e.name() + "'.");
            }
            if (e.items().isEmpty()) {
                add(Rule.V12_EMPTY_ENUMERATION, location, "The response list has no options.");
            }
            Map<String, Integer> codes = new LinkedHashMap<>();
            for (EnumItem item : e.items()) {
                if (item.code().isBlank()) {
                    add(Rule.V7_ENUM_ITEM_CODE, location, "An option has no coded value.");
                } else {
                    codes.merge(item.code(), 1, Integer::sum);
                }
            }
            codes.forEach((code, n) -> {
                if (n > 1) {
                    add(Rule.V7_ENUM_ITEM_CODE, location,
                            n + " options share the coded value '" + code + "'; recorded answers would be ambiguous.");
                }
            });
        }
    }

    // ---- Constraints -----------------------------------------------------------------------

    private void sectionConstraints(Section s, String parentLocation) {
        String location = parentLocation + " / " + label(s.name());
        constraintPaths(s, location);
        for (Section sub : s.subsections()) {
            sectionConstraints(sub, location);
        }
    }

    private void constraintPaths(Model m, String location) {
        if (m.constraint() == null) {
            return;
        }
        List<Expression.Path> paths = new ArrayList<>();
        collectPaths(m.constraint(), paths);
        Set<List<String>> reported = new HashSet<>();
        for (Expression.Path p : paths) {
            if (!reported.add(p.names())) {
                continue;
            }
            int matches = resolve(p).size();
            String shown = String.join(".", p.names());
            if (matches == 0) {
                add(Rule.V10_CONSTRAINT_PATH, location,
                        "The rule refers to '" + shown + "', which is not a question in this form.");
            } else if (matches > 1) {
                add(Rule.V10_CONSTRAINT_PATH, location,
                        "The rule refers to '" + shown + "', which matches " + matches
                                + " questions; it must name the section as well.");
            }
        }
    }

    /**
     * The questions a path can denote: the last name is the question; any preceding names must be
     * the names of its innermost enclosing sections, in order.
     */
    private List<Question> resolve(Expression.Path p) {
        String questionName = p.last();
        List<String> prefix = p.names().subList(0, p.names().size() - 1);
        List<Question> out = new ArrayList<>();
        for (QuestionAt q : questions) {
            if (q.question().name() != null && q.question().name().value().equals(questionName)
                    && endsWith(q.sections(), prefix)) {
                out.add(q.question());
            }
        }
        return out;
    }

    private static boolean endsWith(List<String> list, List<String> suffix) {
        return suffix.size() <= list.size()
                && list.subList(list.size() - suffix.size(), list.size()).equals(suffix);
    }

    private static void collectPaths(Constraint c, List<Expression.Path> out) {
        if (c instanceof Constraint.Relation r) {
            collectPaths(r.left(), out);
            collectPaths(r.right(), out);
        } else if (c instanceof Constraint.And a) {
            collectPaths(a.left(), out);
            collectPaths(a.right(), out);
        } else if (c instanceof Constraint.Or o) {
            collectPaths(o.left(), out);
            collectPaths(o.right(), out);
        } else if (c instanceof Constraint.Implies i) {
            collectPaths(i.left(), out);
            collectPaths(i.right(), out);
        } else if (c instanceof Constraint.Not n) {
            collectPaths(n.operand(), out);
        }
    }

    private static void collectPaths(Expression e, List<Expression.Path> out) {
        if (e instanceof Expression.Path p) {
            out.add(p);
        } else if (e instanceof Expression.Arithmetic a) {
            collectPaths(a.left(), out);
            collectPaths(a.right(), out);
        }
    }

    // ---- Helpers ---------------------------------------------------------------------------

    private void add(Rule rule, String location, String message) {
        findings.add(new Finding(rule, location, message));
    }

    private static String label(Name name) {
        return name == null || name.isBlank() ? "(unnamed)" : name.value();
    }

    private static List<String> append(List<String> list, String value) {
        List<String> out = new ArrayList<>(list);
        out.add(value);
        return List.copyOf(out);
    }
}
