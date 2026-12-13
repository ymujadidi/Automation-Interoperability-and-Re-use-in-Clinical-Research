package uk.ac.ox.formrepo.repository;

/**
 * A registered design together with the collection version it was copied from.
 *
 * @param current         the design as it is in the target collection
 * @param previous        the same design in the finalised version the target collection was created
 *                        from, or {@code null} if there is none
 * @param previousVersion version of that finalised collection, e.g. {@code 1.0.0}, or {@code null}
 * @param previousModelId Mauro id of the previous independent model, or {@code null}
 */
public record DesignHistory(RegisteredContent current, RegisteredContent previous, String previousVersion,
        String previousModelId) {
}
