package uk.ac.ox.formrepo.mauro;

/** Mauro metadata namespaces used by the importer (rule U23). */
public final class Namespaces {
    private static final String PREFIX = "uk.ac.ox.formrepo.";

    /** Chapter 3 form-language attributes. */
    public static final String FORMLANG = PREFIX + "formlang";
    /** Chapter 4 repository attributes (identity, collection, authority). */
    public static final String REPOSITORY = PREFIX + "repository";
    /** Import provenance. */
    public static final String PROVENANCE = PREFIX + "provenance";
    /** The REDCap platform profile (source properties, verbatim). */
    public static final String REDCAP = PREFIX + "redcap";
    /** The OpenClinica 3 platform profile (CRF template properties, verbatim). */
    public static final String OPENCLINICA = PREFIX + "openclinica";
    /** The source-to-target trace of each source property (REDCap or OpenClinica). */
    public static final String TRACE = PREFIX + "trace";
    /** Chapter 5 Role / Domain / Intent (left empty by the importer). */
    public static final String CLASSIFICATION = PREFIX + "classification";

    private Namespaces() {
    }
}
