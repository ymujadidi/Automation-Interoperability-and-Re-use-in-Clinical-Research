/**
 * The independent form language of thesis Chapter 3.
 *
 * <p>This package and its sub-packages are the platform-independent intermediate representation
 * between a source platform (REDCap) and the destination repository (Mauro Data Mapper). They must
 * not depend on either.
 *
 * <ul>
 *   <li>{@code model}: the classes of Chapter 3 Figure 8 ({@code Form}, {@code Section},
 *       {@code Question}, the value spaces and their attributes).</li>
 *   <li>{@code constraint}: the constraint sub-language of Chapter 3 ("Checks and Actions").</li>
 *   <li>{@code validation}: the invariants of the Chapter 3 Z schemas.</li>
 *   <li>{@code canonical}: a deterministic serialisation used for fingerprints.</li>
 *   <li>{@code diff}: comparison of two versions of a form design.</li>
 * </ul>
 */
package uk.ac.ox.formrepo.formlang;
