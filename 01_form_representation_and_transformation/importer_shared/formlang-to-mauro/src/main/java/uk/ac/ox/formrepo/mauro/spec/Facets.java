package uk.ac.ox.formrepo.mauro.spec;

import java.util.ArrayList;
import java.util.List;
import java.util.Objects;
import java.util.Optional;

/** Metadata, rules and annotations attached to a Mauro item. Mutable while a model is being built. */
public final class Facets {
    private final List<MetadataSpec> metadata = new ArrayList<>();
    private final List<RuleSpec> rules = new ArrayList<>();
    private final List<AnnotationSpec> annotations = new ArrayList<>();

    public List<MetadataSpec> metadata() {
        return metadata;
    }

    public List<RuleSpec> rules() {
        return rules;
    }

    public List<AnnotationSpec> annotations() {
        return annotations;
    }

    /** Adds a metadata entry; a {@code null} or blank value is not stored (Mauro needs a value). */
    public Facets put(String namespace, String key, String value) {
        if (value != null && !value.isBlank()) {
            metadata.add(new MetadataSpec(namespace, key, value));
        }
        return this;
    }

    @Override
    public boolean equals(Object o) {
        return o instanceof Facets f && metadata.equals(f.metadata) && rules.equals(f.rules) && annotations.equals(f.annotations);
    }

    @Override
    public int hashCode() {
        return Objects.hash(metadata, rules, annotations);
    }

    @Override
    public String toString() {
        return "Facets[metadata=" + metadata + ", rules=" + rules + ", annotations=" + annotations + "]";
    }

    public Optional<String> get(String namespace, String key) {
        return metadata.stream().filter(m -> m.namespace().equals(namespace) && m.key().equals(key))
                .map(MetadataSpec::value).findFirst();
    }
}
