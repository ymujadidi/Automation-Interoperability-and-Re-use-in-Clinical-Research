package uk.ac.ox.formrepo.reconstruct;

/** Severity of a reconstruction issue. */
public enum Severity {
    /** For information: nothing was lost or changed in meaning. */
    INFO,
    /** Needs attention; the reconstruction is still usable. */
    WARNING,
    /** A construct with a bearing on data meaning could not be represented (it is preserved). */
    UNSUPPORTED,
    /** The source is inconsistent or the result is not a valid form design. */
    ERROR
}
