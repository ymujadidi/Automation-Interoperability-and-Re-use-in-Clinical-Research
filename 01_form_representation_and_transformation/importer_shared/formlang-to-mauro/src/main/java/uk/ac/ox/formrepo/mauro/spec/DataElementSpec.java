package uk.ac.ox.formrepo.mauro.spec;

/**
 * A Mauro DataElement.
 *
 * @param dataType        label of a {@link DataTypeSpec} of the same model
 * @param maxMultiplicity {@code -1} for unbounded (Mauro convention)
 */
public record DataElementSpec(String label, String description, String dataType, int minMultiplicity,
        int maxMultiplicity, Facets facets) {
}
