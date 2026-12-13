package uk.ac.ox.formrepo.mauro.spec;

/** A Mauro Rule with one representation (language and text). */
public record RuleSpec(String name, String description, String language, String representation) {
}
