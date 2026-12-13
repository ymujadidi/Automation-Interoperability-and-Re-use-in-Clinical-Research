/**
 * The REDCap source model: a REDCap data dictionary exactly as exported, and the parsers that read
 * it. Nothing here interprets the design; that is done by the reconstruction module. Every column of
 * every row, including columns this code does not recognise, is kept verbatim so that the source
 * design can be preserved in full (the "platform profile" of thesis Chapter 3).
 *
 * <p>This package must not depend on the form language or on Mauro.
 */
package uk.ac.ox.formrepo.redcap.source;
