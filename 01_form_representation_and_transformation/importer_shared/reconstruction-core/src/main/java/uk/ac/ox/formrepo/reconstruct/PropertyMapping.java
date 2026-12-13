package uk.ac.ox.formrepo.reconstruct;

/**
 * How one non-empty source property of a field was carried into the form language.
 *
 * @param property the source column (e.g. a REDCap data-dictionary header or an OpenClinica template column)
 * @param mapping  exact, approximate, preserved or unsupported
 * @param target   the form-language attribute it became, or {@code null} if preserved only
 * @param note     explanation, or {@code null}
 */
public record PropertyMapping(String property, MappingClass mapping, String target, String note) {
}
