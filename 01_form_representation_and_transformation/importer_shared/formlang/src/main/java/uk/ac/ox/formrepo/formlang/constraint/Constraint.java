package uk.ac.ox.formrepo.formlang.constraint;

import java.util.List;
import java.util.Objects;

/** A Chapter 3 constraint: a relation on expressions, or a logical combination of constraints. */
public sealed interface Constraint
        permits Constraint.Relation, Constraint.And, Constraint.Or, Constraint.Implies, Constraint.Not {

    /** {@code left op right}. */
    record Relation(RelOp op, Expression left, Expression right) implements Constraint {
        public Relation {
            Objects.requireNonNull(op, "op");
            Objects.requireNonNull(left, "left");
            Objects.requireNonNull(right, "right");
        }
    }

    record And(Constraint left, Constraint right) implements Constraint {
        public And {
            Objects.requireNonNull(left, "left");
            Objects.requireNonNull(right, "right");
        }
    }

    record Or(Constraint left, Constraint right) implements Constraint {
        public Or {
            Objects.requireNonNull(left, "left");
            Objects.requireNonNull(right, "right");
        }
    }

    record Implies(Constraint left, Constraint right) implements Constraint {
        public Implies {
            Objects.requireNonNull(left, "left");
            Objects.requireNonNull(right, "right");
        }
    }

    record Not(Constraint operand) implements Constraint {
        public Not {
            Objects.requireNonNull(operand, "operand");
        }
    }

    // ---- Convenience constructors for the Chapter 3 patterns --------------------------------

    static Constraint and(Constraint first, Constraint... rest) {
        Constraint c = first;
        for (Constraint r : rest) {
            c = new And(c, r);
        }
        return c;
    }

    static Constraint and(List<Constraint> parts) {
        if (parts.isEmpty()) {
            throw new IllegalArgumentException("no constraints to combine");
        }
        Constraint c = parts.get(0);
        for (int i = 1; i < parts.size(); i++) {
            c = new And(c, parts.get(i));
        }
        return c;
    }

    static Constraint eq(Expression l, Expression r) {
        return new Relation(RelOp.EQ, l, r);
    }

    static Constraint le(Expression l, Expression r) {
        return new Relation(RelOp.LE, l, r);
    }

    /** {@code f = null}: no response is recorded for {@code f}. */
    static Constraint isNull(Expression.Path f) {
        return eq(f, Expression.NullLiteral.INSTANCE);
    }

    /** Requiredness (Chapter 3): {@code not (f = null)}. */
    static Constraint required(Expression.Path f) {
        return new Not(isNull(f));
    }

    /** "show f if c" (Chapter 3): {@code not c implies f = null}. */
    static Constraint showIf(Expression.Path f, Constraint c) {
        return new Implies(new Not(c), isNull(f));
    }

    /** "hide f if c" (Chapter 3): {@code c implies f = null}. */
    static Constraint hideIf(Expression.Path f, Constraint c) {
        return new Implies(c, isNull(f));
    }

    /**
     * A required question that is shown only when {@code c} holds (Chapter 3 Figure 11, pregnancy):
     * {@code (not c implies f = null) and (c implies not (f = null))}.
     */
    static Constraint requiredWhenShown(Expression.Path f, Constraint c) {
        return new And(showIf(f, c), new Implies(c, required(f)));
    }

    /** A range check (Chapter 3): {@code lo <= f and f <= hi}. */
    static Constraint range(Expression lo, Expression.Path f, Expression hi) {
        return new And(le(lo, f), le(f, hi));
    }
}
