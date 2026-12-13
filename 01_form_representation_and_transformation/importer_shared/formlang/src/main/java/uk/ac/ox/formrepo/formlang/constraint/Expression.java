package uk.ac.ox.formrepo.formlang.constraint;

import java.math.BigDecimal;
import java.util.List;
import java.util.Objects;

/** A Chapter 3 expression: arithmetic over paths and values. */
public sealed interface Expression
        permits Expression.Path, Expression.NumberLiteral, Expression.StringLiteral,
                Expression.NullLiteral, Expression.Arithmetic {

    /**
     * {@code path ::= path "." name | name}. "All but the last element should be names of
     * navigable associations; the last should be the name of [a] response within a value space"
     * (Chapter 3). Here the last element names a question and any preceding elements name its
     * enclosing sections.
     */
    record Path(List<String> names) implements Expression {
        public Path {
            names = List.copyOf(names);
            if (names.isEmpty()) {
                throw new IllegalArgumentException("a path needs at least one name");
            }
        }

        public static Path of(String... names) {
            return new Path(List.of(names));
        }

        /** The final name: the question the path refers to. */
        public String last() {
            return names.get(names.size() - 1);
        }
    }

    /**
     * A numeric value. The source spelling is kept (e.g. {@code 40.0} stays {@code 40.0}) so that
     * printing is faithful; {@link #numericValue()} gives the number.
     */
    record NumberLiteral(String text) implements Expression {
        public NumberLiteral {
            Objects.requireNonNull(text, "text");
            new BigDecimal(text); // rejects anything that is not a number
        }

        public static NumberLiteral of(String text) {
            return new NumberLiteral(text);
        }

        public BigDecimal numericValue() {
            return new BigDecimal(text);
        }
    }

    record StringLiteral(String value) implements Expression {
        public StringLiteral {
            Objects.requireNonNull(value, "value");
        }
    }

    /** {@code null}: the absence of a response. */
    enum NullLiteral implements Expression {
        INSTANCE
    }

    record Arithmetic(ArithOp op, Expression left, Expression right) implements Expression {
        public Arithmetic {
            Objects.requireNonNull(op, "op");
            Objects.requireNonNull(left, "left");
            Objects.requireNonNull(right, "right");
        }
    }
}
