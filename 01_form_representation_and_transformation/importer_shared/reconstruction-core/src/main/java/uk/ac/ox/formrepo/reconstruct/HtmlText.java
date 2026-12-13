package uk.ac.ox.formrepo.reconstruct;

import java.util.Map;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * Deterministic conversion of rich-text labels (REDCap, OpenClinica) to plain text (rule U6):
 * <ol>
 *   <li>remove {@code <style>} and {@code <script>} elements with their content;</li>
 *   <li>replace block-level tags and {@code <br>} by a space; remove all other tags;</li>
 *   <li>decode character references ({@code &amp;}, {@code &#176;}, {@code &#xB0;} and a fixed set
 *       of named entities); an unknown named entity is left as written;</li>
 *   <li>collapse runs of white space (including non-breaking spaces) to one space and trim.</li>
 * </ol>
 * Piping tokens such as {@code [field_name]} are kept literally. The raw label is always preserved
 * in the source model, so nothing is lost.
 */
public final class HtmlText {

    private static final Pattern STYLE_SCRIPT = Pattern.compile("(?is)<(style|script)\\b[^>]*>.*?</\\1\\s*>");
    private static final Pattern BLOCK_TAG = Pattern.compile(
            "(?i)</?(br|p|div|li|ul|ol|h[1-6]|tr|td|th|table|thead|tbody|hr|blockquote|center|pre)\\b[^>]*>");
    private static final Pattern ANY_TAG = Pattern.compile("</?[A-Za-z][^>]*>");
    private static final Pattern COMMENT = Pattern.compile("(?s)<!--.*?-->");
    private static final Pattern ENTITY = Pattern.compile("&(#[0-9]{1,7}|#[xX][0-9A-Fa-f]{1,6}|[A-Za-z][A-Za-z0-9]{1,31});");
    private static final Pattern SPACE = Pattern.compile("[\\s\\u00A0\\u2007\\u202F]+");

    private static final Map<String, String> NAMED = Map.ofEntries(
            Map.entry("amp", "&"), Map.entry("lt", "<"), Map.entry("gt", ">"), Map.entry("quot", "\""),
            Map.entry("apos", "'"), Map.entry("nbsp", " "), Map.entry("deg", "°"), Map.entry("plusmn", "±"),
            Map.entry("le", "≤"), Map.entry("ge", "≥"), Map.entry("ne", "≠"), Map.entry("micro", "µ"),
            Map.entry("times", "×"), Map.entry("divide", "÷"), Map.entry("ndash", "–"), Map.entry("mdash", "—"),
            Map.entry("lsquo", "‘"), Map.entry("rsquo", "’"), Map.entry("ldquo", "“"), Map.entry("rdquo", "”"),
            Map.entry("hellip", "…"), Map.entry("bull", "•"), Map.entry("middot", "·"), Map.entry("sup2", "²"),
            Map.entry("sup3", "³"), Map.entry("frac12", "½"), Map.entry("frac14", "¼"), Map.entry("frac34", "¾"),
            Map.entry("eacute", "é"), Map.entry("egrave", "è"), Map.entry("aacute", "á"), Map.entry("agrave", "à"),
            Map.entry("iacute", "í"), Map.entry("oacute", "ó"), Map.entry("uacute", "ú"), Map.entry("ntilde", "ñ"),
            Map.entry("ccedil", "ç"), Map.entry("uuml", "ü"), Map.entry("ouml", "ö"), Map.entry("auml", "ä"),
            Map.entry("szlig", "ß"), Map.entry("copy", "©"), Map.entry("reg", "®"), Map.entry("trade", "™"),
            Map.entry("alpha", "α"), Map.entry("beta", "β"), Map.entry("gamma", "γ"), Map.entry("delta", "δ"),
            Map.entry("mu", "μ"), Map.entry("larr", "←"), Map.entry("rarr", "→"), Map.entry("uarr", "↑"),
            Map.entry("darr", "↓"), Map.entry("check", "✓"), Map.entry("pound", "£"), Map.entry("euro", "€"));

    private HtmlText() {
    }

    /** True if the text contains markup or character references that {@link #toPlainText} changes. */
    public static boolean hasMarkup(String s) {
        return s != null && (ANY_TAG.matcher(s).find() || ENTITY.matcher(s).find() || COMMENT.matcher(s).find());
    }

    public static String toPlainText(String s) {
        if (s == null) {
            return null;
        }
        String t = COMMENT.matcher(s).replaceAll(" ");
        t = STYLE_SCRIPT.matcher(t).replaceAll(" ");
        t = BLOCK_TAG.matcher(t).replaceAll(" ");
        t = ANY_TAG.matcher(t).replaceAll("");
        t = decode(t);
        return SPACE.matcher(t).replaceAll(" ").strip();
    }

    private static String decode(String s) {
        Matcher m = ENTITY.matcher(s);
        StringBuilder sb = new StringBuilder();
        while (m.find()) {
            String e = m.group(1);
            String rep;
            if (e.startsWith("#x") || e.startsWith("#X")) {
                rep = codePoint(Integer.parseInt(e.substring(2), 16), m.group());
            } else if (e.startsWith("#")) {
                rep = codePoint(Integer.parseInt(e.substring(1)), m.group());
            } else {
                rep = NAMED.getOrDefault(e, m.group());
            }
            m.appendReplacement(sb, Matcher.quoteReplacement(rep));
        }
        m.appendTail(sb);
        return sb.toString();
    }

    private static String codePoint(int cp, String original) {
        return Character.isValidCodePoint(cp) && cp != 0 ? new String(Character.toChars(cp)) : original;
    }
}
