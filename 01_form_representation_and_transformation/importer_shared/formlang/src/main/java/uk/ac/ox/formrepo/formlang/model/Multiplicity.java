package uk.ac.ox.formrepo.formlang.model;

/**
 * The Chapter 3 basic type {@code Multiplicity}: how many responses a question admits.
 *
 * @param lower the minimum number of responses (0 or more)
 * @param upper the maximum number of responses, or {@code null} for unbounded ({@code *})
 */
public record Multiplicity(int lower, Integer upper) {

    /** {@code [0..1]}: at most one response. Requiredness is a constraint, not a multiplicity. */
    public static final Multiplicity ZERO_OR_ONE = new Multiplicity(0, 1);

    /** {@code [1..1]}: exactly one response. */
    public static final Multiplicity EXACTLY_ONE = new Multiplicity(1, 1);

    /** {@code [0..*]}: any number of responses, e.g. a multiple-selection question. */
    public static final Multiplicity ZERO_OR_MORE = new Multiplicity(0, null);

    public boolean isUnbounded() {
        return upper == null;
    }

    /** Whether the bounds are meaningful: {@code 0 <= lower}, {@code upper >= 1} and {@code lower <= upper}. */
    public boolean isWellFormed() {
        return lower >= 0 && (upper == null || (upper >= 1 && lower <= upper));
    }

    /** The UML notation, e.g. {@code 0..1} or {@code 0..*}. */
    @Override
    public String toString() {
        return lower + ".." + (upper == null ? "*" : upper.toString());
    }
}
