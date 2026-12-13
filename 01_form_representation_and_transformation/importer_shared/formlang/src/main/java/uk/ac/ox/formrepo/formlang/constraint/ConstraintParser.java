package uk.ac.ox.formrepo.formlang.constraint;

import java.util.ArrayList;
import java.util.List;

/**
 * Parses the Chapter 3 constraint syntax produced by {@link ConstraintPrinter} (and written by
 * hand in the thesis, e.g. Chapter 3 Figure 11).
 *
 * <pre>
 * constraint := implication
 * implication:= disjunction [ "implies" implication ]          (right associative)
 * disjunction:= conjunction { "or" conjunction }
 * conjunction:= unary { "and" unary }
 * unary      := "not" unary | "(" constraint ")" | relation
 * relation   := sum relop sum
 * sum        := term { ("+" | "-") term }
 * term       := primary { ("*" | "/") primary }
 * primary    := path | number | string | "null" | "(" sum ")"
 * path       := name { "." name }        name := identifier | `quoted name`
 * </pre>
 *
 * <p>A parenthesis after {@code not}, {@code and}, {@code or} or {@code implies} may enclose either
 * a constraint or an arithmetic expression (as in {@code (a + b) = c}); the parser tries the
 * constraint reading first and falls back to the expression reading.
 */
public final class ConstraintParser {

    private final List<Token> tokens;
    private int pos;

    private ConstraintParser(List<Token> tokens) {
        this.tokens = tokens;
    }

    /** Parses a complete constraint. */
    public static Constraint parse(String text) {
        ConstraintParser p = new ConstraintParser(tokenize(text));
        Constraint c = p.implication();
        p.expect(Kind.EOF, "end of constraint");
        return c;
    }

    // ---- Grammar ----------------------------------------------------------------------------

    private Constraint implication() {
        Constraint left = disjunction();
        if (acceptKeyword("implies")) {
            return new Constraint.Implies(left, implication());
        }
        return left;
    }

    private Constraint disjunction() {
        Constraint c = conjunction();
        while (acceptKeyword("or")) {
            c = new Constraint.Or(c, conjunction());
        }
        return c;
    }

    private Constraint conjunction() {
        Constraint c = unary();
        while (acceptKeyword("and")) {
            c = new Constraint.And(c, unary());
        }
        return c;
    }

    private Constraint unary() {
        if (acceptKeyword("not")) {
            return new Constraint.Not(unary());
        }
        if (peek().kind == Kind.LPAREN) {
            int mark = pos;
            try {
                next();
                Constraint c = implication();
                expect(Kind.RPAREN, "')'");
                // "(c)" followed by a relational operator means the parenthesis was an
                // arithmetic expression, e.g. "(a + b) = c": re-read it as one.
                if (peek().kind != Kind.RELOP && peek().kind != Kind.ARITHOP) {
                    return c;
                }
            } catch (ConstraintSyntaxException e) {
                // fall through to the expression reading
            }
            pos = mark;
        }
        return relation();
    }

    private Constraint relation() {
        Expression left = sum();
        Token op = expect(Kind.RELOP, "a relational operator (= <> < <= > >=)");
        Expression right = sum();
        return new Constraint.Relation(RelOp.fromSymbol(op.text), left, right);
    }

    private Expression sum() {
        Expression e = term();
        while (peek().kind == Kind.ARITHOP && (peek().text.equals("+") || peek().text.equals("-"))) {
            ArithOp op = ArithOp.fromSymbol(next().text);
            e = new Expression.Arithmetic(op, e, term());
        }
        return e;
    }

    private Expression term() {
        Expression e = primary();
        while (peek().kind == Kind.ARITHOP && (peek().text.equals("*") || peek().text.equals("/"))) {
            ArithOp op = ArithOp.fromSymbol(next().text);
            e = new Expression.Arithmetic(op, e, primary());
        }
        return e;
    }

    private Expression primary() {
        Token t = peek();
        switch (t.kind) {
            case NUMBER:
                next();
                return new Expression.NumberLiteral(t.text);
            case STRING:
                next();
                return new Expression.StringLiteral(t.text);
            case LPAREN: {
                next();
                Expression e = sum();
                expect(Kind.RPAREN, "')'");
                return e;
            }
            case KEYWORD:
                if (t.text.equals("null")) {
                    next();
                    return Expression.NullLiteral.INSTANCE;
                }
                throw error(t, "a value or a path");
            case NAME: {
                List<String> names = new ArrayList<>();
                names.add(next().text);
                while (peek().kind == Kind.DOT) {
                    next();
                    names.add(expect(Kind.NAME, "a name after '.'").text);
                }
                return new Expression.Path(names);
            }
            default:
                throw error(t, "a value or a path");
        }
    }

    // ---- Token helpers ----------------------------------------------------------------------

    private Token peek() {
        return tokens.get(pos);
    }

    private Token next() {
        return tokens.get(pos++);
    }

    private boolean acceptKeyword(String keyword) {
        if (peek().kind == Kind.KEYWORD && peek().text.equals(keyword)) {
            pos++;
            return true;
        }
        return false;
    }

    private Token expect(Kind kind, String what) {
        Token t = peek();
        if (t.kind != kind) {
            throw error(t, what);
        }
        pos++;
        return t;
    }

    private static ConstraintSyntaxException error(Token t, String expected) {
        String found = t.kind == Kind.EOF ? "end of constraint" : "'" + t.text + "'";
        return new ConstraintSyntaxException("expected " + expected + " but found " + found, t.offset);
    }

    // ---- Lexer ------------------------------------------------------------------------------

    private enum Kind { NAME, KEYWORD, NUMBER, STRING, RELOP, ARITHOP, LPAREN, RPAREN, DOT, EOF }

    private record Token(Kind kind, String text, int offset) {
    }

    static List<Token> tokenize(String s) {
        List<Token> out = new ArrayList<>();
        int i = 0;
        while (i < s.length()) {
            char c = s.charAt(i);
            if (Character.isWhitespace(c)) {
                i++;
            } else if (Character.isLetter(c) || c == '_') {
                int start = i;
                while (i < s.length() && (Character.isLetterOrDigit(s.charAt(i)) || s.charAt(i) == '_')) {
                    i++;
                }
                String word = s.substring(start, i);
                out.add(new Token(ConstraintPrinter.KEYWORDS.contains(word) ? Kind.KEYWORD : Kind.NAME,
                        word, start));
            } else if (Character.isDigit(c)) {
                int start = i;
                while (i < s.length() && Character.isDigit(s.charAt(i))) {
                    i++;
                }
                if (i + 1 < s.length() && s.charAt(i) == '.' && Character.isDigit(s.charAt(i + 1))) {
                    i++;
                    while (i < s.length() && Character.isDigit(s.charAt(i))) {
                        i++;
                    }
                }
                out.add(new Token(Kind.NUMBER, s.substring(start, i), start));
            } else if (c == '"' || c == '`') {
                int start = i;
                StringBuilder sb = new StringBuilder();
                i++;
                boolean closed = false;
                while (i < s.length()) {
                    char d = s.charAt(i++);
                    if (d == '\\' && i < s.length()) {
                        sb.append(s.charAt(i++));
                    } else if (d == c) {
                        closed = true;
                        break;
                    } else {
                        sb.append(d);
                    }
                }
                if (!closed) {
                    throw new ConstraintSyntaxException("unterminated " + (c == '"' ? "string" : "quoted name"), start);
                }
                out.add(new Token(c == '"' ? Kind.STRING : Kind.NAME, sb.toString(), start));
            } else if (c == '<' || c == '>' || c == '=') {
                int start = i;
                String two = i + 1 < s.length() ? s.substring(i, i + 2) : "";
                if (two.equals("<=") || two.equals(">=") || two.equals("<>")) {
                    i += 2;
                    out.add(new Token(Kind.RELOP, two, start));
                } else {
                    i++;
                    out.add(new Token(Kind.RELOP, String.valueOf(c), start));
                }
            } else if (c == '-' && negativeNumberAllowed(out) && i + 1 < s.length()
                    && Character.isDigit(s.charAt(i + 1))) {
                // A minus sign that starts an operand is part of a negative number literal.
                int start = i++;
                while (i < s.length() && Character.isDigit(s.charAt(i))) {
                    i++;
                }
                if (i + 1 < s.length() && s.charAt(i) == '.' && Character.isDigit(s.charAt(i + 1))) {
                    i++;
                    while (i < s.length() && Character.isDigit(s.charAt(i))) {
                        i++;
                    }
                }
                out.add(new Token(Kind.NUMBER, s.substring(start, i), start));
            } else if (c == '+' || c == '-' || c == '*' || c == '/') {
                out.add(new Token(Kind.ARITHOP, String.valueOf(c), i++));
            } else if (c == '(') {
                out.add(new Token(Kind.LPAREN, "(", i++));
            } else if (c == ')') {
                out.add(new Token(Kind.RPAREN, ")", i++));
            } else if (c == '.') {
                out.add(new Token(Kind.DOT, ".", i++));
            } else {
                throw new ConstraintSyntaxException("unexpected character '" + c + "'", i);
            }
        }
        out.add(new Token(Kind.EOF, "", s.length()));
        return out;
    }

    /** A '-' is a sign (not subtraction) at the start or after an operator or '('. */
    private static boolean negativeNumberAllowed(List<Token> before) {
        if (before.isEmpty()) {
            return true;
        }
        Kind k = before.get(before.size() - 1).kind;
        return k == Kind.RELOP || k == Kind.ARITHOP || k == Kind.LPAREN || k == Kind.KEYWORD;
    }
}
