package uk.ac.ox.formrepo.formlang.constraint;

/** A constraint text that does not conform to the Chapter 3 constraint grammar. */
public class ConstraintSyntaxException extends RuntimeException {

    private static final long serialVersionUID = 1L;

    private final int offset;

    public ConstraintSyntaxException(String message, int offset) {
        super(message + " (at character " + (offset + 1) + ")");
        this.offset = offset;
    }

    /** Zero-based character offset of the problem in the constraint text. */
    public int offset() {
        return offset;
    }
}
