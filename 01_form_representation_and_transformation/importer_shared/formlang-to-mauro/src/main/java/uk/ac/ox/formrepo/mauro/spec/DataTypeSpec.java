package uk.ac.ox.formrepo.mauro.spec;

import java.util.List;

/** A Mauro DataType owned by a DataModel. */
public record DataTypeSpec(String label, String description, Kind kind, List<EnumerationValueSpec> values, Facets facets) {

    public enum Kind { PRIMITIVE_TYPE, ENUMERATION_TYPE }

    public DataTypeSpec {
        values = List.copyOf(values);
    }
}
