package uk.ac.ox.formrepo.formlang.constraint;

/** Arithmetic operators of the expression language. */
public enum ArithOp {
    ADD("+", 1), SUB("-", 1), MUL("*", 2), DIV("/", 2);

    private final String symbol;
    private final int precedence;

    ArithOp(String symbol, int precedence) {
        this.symbol = symbol;
        this.precedence = precedence;
    }

    public String symbol() {
        return symbol;
    }

    /** Higher binds tighter. */
    public int precedence() {
        return precedence;
    }

    public static ArithOp fromSymbol(String s) {
        for (ArithOp op : values()) {
            if (op.symbol.equals(s)) {
                return op;
            }
        }
        throw new IllegalArgumentException("not an arithmetic operator: " + s);
    }
}
