package uk.ac.ox.formrepo.repository;

import java.util.List;
import java.util.Optional;
import java.util.function.Function;

/**
 * What an import may do about designs that have changed since they were registered.
 *
 * @param registerChanged   the person importing has approved registering changed designs as new
 *                          versions (never assumed)
 * @param history           reads a registered design's content by design id; called only for designs
 *                          that have changed
 * @param registeredSources names of the designs already registered from the same source, to report
 *                          those the source no longer has
 */
public record VersionContext(boolean registerChanged, Function<String, Optional<DesignHistory>> history,
        List<String> registeredSources) {

    /** No approval and no content to compare with. */
    public static final VersionContext NONE = new VersionContext(false, id -> Optional.empty(), List.of());

    public VersionContext {
        registeredSources = List.copyOf(registeredSources);
    }
}
