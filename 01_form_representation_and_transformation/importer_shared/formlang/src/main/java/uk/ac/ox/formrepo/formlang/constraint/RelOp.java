package uk.ac.ox.formrepo.formlang.constraint;

/** Relational operators of the constraint language. */
public enum RelOp {
    EQ("="), NE("<>"), LT("<"), LE("<="), GT(">"), GE(">=");

    private final String symbol;

    RelOp(String symbol) {
        this.symbol = symbol;
    }

    public String symbol() {
        return symbol;
    }

    public static RelOp fromSymbol(String s) {
        for (RelOp op : values()) {
            if (op.symbol.equals(s)) {
                return op;
            }
        }
        throw new IllegalArgumentException("not a relational operator: " + s);
    }
}
