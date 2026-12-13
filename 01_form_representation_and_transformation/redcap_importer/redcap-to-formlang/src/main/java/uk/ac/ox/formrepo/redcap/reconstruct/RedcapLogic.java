package uk.ac.ox.formrepo.redcap.reconstruct;

import java.util.ArrayList;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Set;
import java.util.regex.Pattern;
import uk.ac.ox.formrepo.formlang.constraint.ArithOp;
import uk.ac.ox.formrepo.formlang.constraint.Constraint;
import uk.ac.ox.formrepo.formlang.constraint.Expression;
import uk.ac.ox.formrepo.formlang.constraint.RelOp;

/**
 * The Chapter 3 helper {@code logicToConstraint}: translates a REDCap logic expression (branching
 * logic) into a Chapter 3 constraint, for the subset whose meaning is certain (rule U7).
 *
 * <p>Translated:
 * <ul>
 *   <li>a reference {@code [field]} to a question of the same form, becoming the path {@code field};</li>
 *   <li>quoted or unquoted numbers ({@code '2'} becomes {@code 2}, as in Chapter 3 Figure 11) and
 *       other quoted strings;</li>
 *   <li>{@code = <> != < <= > >=}, {@code + - * /}, {@code and}, {@code or} (any case) and
 *       parentheses;</li>
 *   <li>a comparison with the empty string, {@code [f] = ''}, becoming {@code f = null}, and
 *       {@code [f] <> ''} becoming {@code not (f = null)}: in REDCap an empty value means no
 *       response.</li>
 * </ul>
 * Everything else makes the whole expression untranslatable, with the reasons listed: checkbox
 * option references {@code [f(code)]} (no Chapter 3 convention yet), event-qualified references
 * {@code [event][f]}, instance references, smart variables {@code [event-name]}, piping modifiers
 * {@code [f:value]}, functions such as {@code datediff(...)}, references to fields that are not
 * questions of the same form, and anything the parser cannot read. Nothing is partially translated.
 */
public final class RedcapLogic {

    /**
     * @param constraint the translation, or {@code null} if untranslatable
     * @param reasons    why it could not be translated (empty if translated)
     * @param fields     the field names the expression refers to, in order of appearance
     */
    public record Result(Constraint constraint, List<String> reasons, List<String> fields) {
        public Result {
            reasons = List.copyOf(reasons);
            fields = List.copyOf(fields);
        }

        public boolean translated() {
            return constraint != null;
        }
    }

    private static final Pattern NAME = Pattern.compile("[a-z][a-z0-9_]*");
    private static final Pattern NUMBER = Pattern.compile("-?\\d+(\\.\\d+)?");

    private final List<Tok> toks;
    private final Set<String> questions;
    private final Set<String> reasons = new LinkedHashSet<>();
    private final Set<String> fields = new LinkedHashSet<>();
    private int pos;

    private RedcapLogic(List<Tok> toks, Set<String> questions) {
        this.toks = toks;
        this.questions = questions;
    }

    /**
     * @param logic            the REDCap expression
     * @param questionsInForm  names of the questions of the form the expression belongs to
     */
    public static Result translate(String logic, Set<String> questionsInForm) {
        List<Tok> toks = new ArrayList<>();
        Set<String> lexReasons = new LinkedHashSet<>();
        Set<String> referenced = new LinkedHashSet<>();
        lex(logic, toks, lexReasons, referenced);
        if (!lexReasons.isEmpty()) {
            return new Result(null, new ArrayList<>(lexReasons), new ArrayList<>(referenced));
        }
        RedcapLogic p = new RedcapLogic(toks, questionsInForm);
        Constraint c = null;
        try {
            c = p.disjunction();
            if (p.peek().kind != K.EOF) {
                p.reasons.add("the expression could not be read past '" + p.peek().text + "'");
            }
        } catch (IllegalStateException e) {
            p.reasons.add(e.getMessage());
        }
        p.fields.addAll(referenced);
        if (!p.reasons.isEmpty()) {
            return new Result(null, new ArrayList<>(p.reasons), new ArrayList<>(referenced));
        }
        return new Result(c, List.of(), new ArrayList<>(referenced));
    }

    // ---- Parser (REDCap: 'and' binds tighter than 'or') -------------------------------------

    private Constraint disjunction() {
        Constraint c = conjunction();
        while (peek().kind == K.OR) {
            next();
            c = new Constraint.Or(c, conjunction());
        }
        return c;
    }

    private Constraint conjunction() {
        Constraint c = atom();
        while (peek().kind == K.AND) {
            next();
            c = new Constraint.And(c, atom());
        }
        return c;
    }

    private Constraint atom() {
        if (peek().kind == K.LPAREN) {
            int mark = pos;
            next();
            try {
                Constraint c = disjunction();
                if (peek().kind == K.RPAREN) {
                    next();
                    if (peek().kind != K.RELOP && peek().kind != K.ARITH) {
                        return c;
                    }
                }
            } catch (IllegalStateException e) {
                // not a parenthesised condition; re-read as an arithmetic expression
            }
            pos = mark;
        }
        return comparison();
    }

    private Constraint comparison() {
        Expression left = sum();
        Tok op = peek();
        if (op.kind != K.RELOP) {
            throw new IllegalStateException(op.kind == K.EOF
                    ? "the expression ends where a comparison was expected"
                    : "expected a comparison operator but found '" + op.text + "'");
        }
        next();
        Expression right = sum();
        String sym = op.text.equals("!=") ? "<>" : op.text;
        RelOp rel = RelOp.fromSymbol(sym);

        // REDCap's empty string means "no response".
        boolean leftEmpty = isEmptyString(left);
        boolean rightEmpty = isEmptyString(right);
        if (leftEmpty || rightEmpty) {
            Expression other = leftEmpty ? right : left;
            if (leftEmpty && rightEmpty) {
                throw new IllegalStateException("a comparison of two empty strings has no meaning for the data");
            }
            Constraint isNull = new Constraint.Relation(RelOp.EQ, other, Expression.NullLiteral.INSTANCE);
            if (rel == RelOp.EQ) {
                return isNull;
            }
            if (rel == RelOp.NE) {
                return new Constraint.Not(isNull);
            }
            throw new IllegalStateException("an ordering comparison ('" + op.text + "') with an empty value has no defined meaning");
        }
        return new Constraint.Relation(rel, left, right);
    }

    private static boolean isEmptyString(Expression e) {
        return e instanceof Expression.StringLiteral s && s.value().isEmpty();
    }

    private Expression sum() {
        Expression e = term();
        while (peek().kind == K.ARITH && (peek().text.equals("+") || peek().text.equals("-"))) {
            ArithOp op = ArithOp.fromSymbol(next().text);
            e = new Expression.Arithmetic(op, e, term());
        }
        return e;
    }

    private Expression term() {
        Expression e = primary();
        while (peek().kind == K.ARITH && (peek().text.equals("*") || peek().text.equals("/"))) {
            ArithOp op = ArithOp.fromSymbol(next().text);
            e = new Expression.Arithmetic(op, e, primary());
        }
        return e;
    }

    private Expression primary() {
        Tok t = next();
        switch (t.kind) {
            case FIELD:
                if (!questions.contains(t.text)) {
                    reasons.add("it refers to '" + t.text + "', which is not a question of this form"
                            + " (it may be a calculated or descriptive field, or belong to another form)");
                }
                return Expression.Path.of(t.text);
            case NUMBER:
                return new Expression.NumberLiteral(t.text);
            case STRING:
                return NUMBER.matcher(t.text.strip()).matches()
                        ? new Expression.NumberLiteral(t.text.strip())
                        : new Expression.StringLiteral(t.text);
            case LPAREN: {
                Expression e = sum();
                if (next().kind != K.RPAREN) {
                    throw new IllegalStateException("a parenthesis is not closed");
                }
                return e;
            }
            case EOF:
                throw new IllegalStateException("the expression ends where a value was expected");
            default:
                throw new IllegalStateException("expected a value but found '" + t.text + "'");
        }
    }

    private Tok peek() {
        return toks.get(pos);
    }

    private Tok next() {
        return toks.get(pos++);
    }

    // ---- Lexer -------------------------------------------------------------------------------

    private enum K { FIELD, NUMBER, STRING, RELOP, ARITH, AND, OR, LPAREN, RPAREN, EOF }

    private record Tok(K kind, String text) {
    }

    private static void lex(String s, List<Tok> out, Set<String> reasons, Set<String> referenced) {
        int i = 0;
        int n = s.length();
        while (i < n) {
            char c = s.charAt(i);
            if (Character.isWhitespace(c)) {
                i++;
            } else if (c == '[') {
                int end = s.indexOf(']', i);
                if (end < 0) {
                    reasons.add("a '[' is not closed");
                    return;
                }
                String inner = s.substring(i + 1, end).strip();
                boolean followedByBracket = end + 1 < n && s.charAt(end + 1) == '[';
                boolean precededByBracket = i > 0 && s.charAt(i - 1) == ']';
                if (followedByBracket || precededByBracket) {
                    reasons.add("it uses an event- or instance-qualified reference ('[" + inner + "]' next to another '[...]'), which depends on the study schedule");
                    if (NAME.matcher(inner).matches()) {
                        referenced.add(inner);
                    }
                } else if (inner.contains("(")) {
                    String base = inner.substring(0, inner.indexOf('('));
                    referenced.add(base);
                    reasons.add("it tests an individual checkbox option ('[" + inner + "]'); the form language has no agreed notation for this yet");
                } else if (inner.contains(":")) {
                    referenced.add(inner.substring(0, inner.indexOf(':')));
                    reasons.add("it uses a REDCap piping modifier ('[" + inner + "]')");
                } else if (!NAME.matcher(inner).matches()) {
                    reasons.add("it uses the REDCap smart variable or special reference '[" + inner + "]'");
                } else {
                    referenced.add(inner);
                    out.add(new Tok(K.FIELD, inner));
                }
                i = end + 1;
            } else if (c == '\'' || c == '"') {
                int end = s.indexOf(c, i + 1);
                if (end < 0) {
                    reasons.add("a quoted value is not closed");
                    return;
                }
                out.add(new Tok(K.STRING, s.substring(i + 1, end)));
                i = end + 1;
            } else if (Character.isDigit(c) || (c == '-' && i + 1 < n && Character.isDigit(s.charAt(i + 1)) && signAllowed(out))) {
                int start = i++;
                while (i < n && (Character.isDigit(s.charAt(i)) || s.charAt(i) == '.')) {
                    i++;
                }
                String num = s.substring(start, i);
                if (!NUMBER.matcher(num).matches()) {
                    reasons.add("'" + num + "' is not a number");
                    return;
                }
                out.add(new Tok(K.NUMBER, num));
            } else if (c == '<' || c == '>' || c == '=' || c == '!') {
                String two = i + 1 < n ? s.substring(i, i + 2) : "";
                if (two.equals("<=") || two.equals(">=") || two.equals("<>") || two.equals("!=")) {
                    out.add(new Tok(K.RELOP, two));
                    i += 2;
                } else if (two.equals("==")) {
                    reasons.add("'==' is not REDCap logic syntax");
                    return;
                } else if (c == '!') {
                    reasons.add("'!' is not supported");
                    return;
                } else {
                    if (!out.isEmpty() && out.get(out.size() - 1).kind == K.RELOP) {
                        reasons.add("two comparison operators follow each other ('" + out.get(out.size() - 1).text + "' then '" + c
                                + "'); a spaced operator such as '> =' is not assumed to mean '>='");
                        return;
                    }
                    out.add(new Tok(K.RELOP, String.valueOf(c)));
                    i++;
                }
            } else if (c == '+' || c == '-' || c == '*' || c == '/') {
                out.add(new Tok(K.ARITH, String.valueOf(c)));
                i++;
            } else if (c == '(') {
                out.add(new Tok(K.LPAREN, "("));
                i++;
            } else if (c == ')') {
                out.add(new Tok(K.RPAREN, ")"));
                i++;
            } else if (Character.isLetter(c) || c == '_') {
                int start = i;
                while (i < n && (Character.isLetterOrDigit(s.charAt(i)) || s.charAt(i) == '_')) {
                    i++;
                }
                String word = s.substring(start, i);
                String lower = word.toLowerCase(Locale.ROOT);
                int j = i;
                while (j < n && Character.isWhitespace(s.charAt(j))) {
                    j++;
                }
                if (lower.equals("and")) {
                    out.add(new Tok(K.AND, word));
                } else if (lower.equals("or")) {
                    out.add(new Tok(K.OR, word));
                } else if (j < n && s.charAt(j) == '(') {
                    reasons.add("it uses the REDCap function '" + word + "(...)'");
                } else {
                    reasons.add("it contains the word '" + word + "', which is not REDCap logic syntax that can be translated");
                }
            } else {
                reasons.add("it contains the character '" + c + "', which cannot be translated");
                i++;
            }
        }
        out.add(new Tok(K.EOF, ""));
    }

    private static boolean signAllowed(List<Tok> before) {
        if (before.isEmpty()) {
            return true;
        }
        K k = before.get(before.size() - 1).kind;
        return k == K.RELOP || k == K.ARITH || k == K.LPAREN || k == K.AND || k == K.OR;
    }
}
