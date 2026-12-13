package uk.ac.ox.formrepo.formlang.model;

import java.util.List;
import uk.ac.ox.formrepo.formlang.constraint.Constraint;

/**
 * A Chapter 3 {@code Section}. A section is part of exactly one form or exactly one parent section
 * (as a subsection), and composes its subsections and its questions.
 *
 * <p>Chapter 3 defines two <em>separate</em> ordered compositions, one of subsections and one of
 * questions. The relative order of a subsection and a question within the same section is
 * therefore not part of the language and is not represented here.
 */
public record Section(
        Name name,
        Text text,
        Constraint constraint,
        List<Section> subsections,
        List<Question> questions) implements Model {

    public Section {
        subsections = subsections == null ? List.of() : List.copyOf(subsections);
        questions = questions == null ? List.of() : List.copyOf(questions);
    }
}
