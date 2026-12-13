package uk.ac.ox.formrepo.formlang.constraint;

import java.util.Set;
import java.util.regex.Pattern;

/**
 * Prints a constraint in the Chapter 3 concrete syntax, in the style of Chapter 3 Figure 11:
 * {@code not} is always followed by a parenthesised operand, and parentheses are otherwise added
 * only where precedence requires them. The output is canonical: equal constraints print equally,
 * and {@link ConstraintParser} reads it back to an equal constraint.
 */
public final class ConstraintPrinter {

    private static final Pattern IDENTIFIER = Pattern.compile("[A-Za-z_][A-Za-z0-9_]*");
    static final Set<String> KEYWORDS = Set.of("and", "or", "implies", "not", "null");

    // Constraint precedence levels: higher binds tighter.
    private static final int IMPLIES = 1;
    private static final int OR = 2;
    private static final int AND = 3;
    private static final int ATOM = 4;

    private ConstraintPrinter() {
    }

    public static String print(Constraint c) {
        StringBuilder sb = new StringBuilder();
        constraint(c, sb);
        return sb.toString();
    }

    public static String print(Expression e) {
        StringBuilder sb = new StringBuilder();
        expression(e, sb);
        return sb.toString();
    }

    private static int level(Constraint c) {
        if (c instanceof Constraint.Implies) {
            return IMPLIES;
        }
        if (c instanceof Constraint.Or) {
            return OR;
        }
        if (c instanceof Constraint.And) {
            return AND;
        }
        return ATOM; // Not, Relation
    }

    private static void constraint(Constraint c, StringBuilder sb) {
        if (c instanceof Constraint.Relation r) {
            expression(r.left(), sb);
            sb.append(' ').append(r.op().symbol()).append(' ');
            expression(r.right(), sb);
        } else if (c instanceof Constraint.Not n) {
            sb.append("not (");
            constraint(n.operand(), sb);
            sb.append(')');
        } else if (c instanceof Constraint.And a) {
            // and / or are associative: a left operand of the same kind needs no parentheses;
            // a right operand of the same kind does, so that the tree shape is preserved.
            binary(a.left(), "and", a.right(), AND, true, sb);
        } else if (c instanceof Constraint.Or o) {
            binary(o.left(), "or", o.right(), OR, true, sb);
        } else if (c instanceof Constraint.Implies i) {
            // implies is right associative.
            binary(i.left(), "implies", i.right(), IMPLIES, false, sb);
        } else {
            throw new IllegalStateException("unknown constraint " + c);
        }
    }

    private static void binary(Constraint left, String op, Constraint right, int level,
            boolean leftAssociative, StringBuilder sb) {
        operand(left, leftAssociative ? level(left) < level : level(left) <= level, sb);
        sb.append(' ').append(op).append(' ');
        operand(right, leftAssociative ? level(right) <= level : level(right) < level, sb);
    }

    private static void operand(Constraint c, boolean parenthesise, StringBuilder sb) {
        if (parenthesise) {
            sb.append('(');
            constraint(c, sb);
            sb.append(')');
        } else {
            constraint(c, sb);
        }
    }

    private static void expression(Expression e, StringBuilder sb) {
        if (e instanceof Expression.Path p) {
            for (int i = 0; i < p.names().size(); i++) {
                if (i > 0) {
                    sb.append('.');
                }
                name(p.names().get(i), sb);
            }
        } else if (e instanceof Expression.NumberLiteral n) {
            sb.append(n.text());
        } else if (e instanceof Expression.StringLiteral s) {
            sb.append('"');
            sb.append(s.value().replace("\\", "\\\\").replace("\"", "\\\""));
            sb.append('"');
        } else if (e instanceof Expression.NullLiteral) {
            sb.append("null");
        } else if (e instanceof Expression.Arithmetic a) {
            arithmeticOperand(a.left(), a.op().precedence(), false, sb);
            sb.append(' ').append(a.op().symbol()).append(' ');
            arithmeticOperand(a.right(), a.op().precedence(), true, sb);
        } else {
            throw new IllegalStateException("unknown expression " + e);
        }
    }

    private static void arithmeticOperand(Expression e, int parentPrecedence, boolean right,
            StringBuilder sb) {
        boolean parenthesise = e instanceof Expression.Arithmetic a
                && (right ? a.op().precedence() <= parentPrecedence
                          : a.op().precedence() < parentPrecedence);
        if (parenthesise) {
            sb.append('(');
            expression(e, sb);
            sb.append(')');
        } else {
            expression(e, sb);
        }
    }

    private static void name(String name, StringBuilder sb) {
        if (IDENTIFIER.matcher(name).matches() && !KEYWORDS.contains(name)) {
            sb.append(name);
        } else {
            sb.append('`').append(name.replace("\\", "\\\\").replace("`", "\\`")).append('`');
        }
    }
}
