package uk.ac.ox.formrepo.formlang.model;

import java.util.ArrayList;
import java.util.List;
import uk.ac.ox.formrepo.formlang.constraint.Constraint;

/**
 * A Chapter 3 {@code Form}: a model composing an ordered list of sections and the enumerations
 * used by its questions.
 */
public record Form(
        Name name,
        Text text,
        Constraint constraint,
        List<Section> sections,
        List<Enumeration> enumerations) implements Model {

    public Form {
        sections = sections == null ? List.of() : List.copyOf(sections);
        enumerations = enumerations == null ? List.of() : List.copyOf(enumerations);
    }

    /** Every question of the form, in document order (depth first, subsections before questions). */
    public List<Question> allQuestions() {
        List<Question> out = new ArrayList<>();
        for (Section s : sections) {
            collect(s, out);
        }
        return out;
    }

    private static void collect(Section section, List<Question> out) {
        for (Section sub : section.subsections()) {
            collect(sub, out);
        }
        out.addAll(section.questions());
    }
}
