package uk.ac.ox.formrepo.plugin

import com.fasterxml.jackson.databind.ObjectMapper
import groovy.transform.CompileStatic
import jakarta.inject.Singleton
import org.maurodata.profile.JsonBasedProfile
import uk.ac.ox.formrepo.mauro.Namespaces

/** Chapter 4 collection: type (study / standard) and authority, on a (versioned) folder. */
@CompileStatic
@Singleton
class FormRepositoryCollectionProfile extends JsonBasedProfile {
    FormRepositoryCollectionProfile(ObjectMapper objectMapper) { super(objectMapper) }
    @Override String getJsonFileName() { 'FormRepositoryCollectionProfile.json' }
    String version = '0.1.0'
    String displayName = 'Form repository collection'
    String metadataNamespace = Namespaces.REPOSITORY
    @Override List<String> getProfileApplicableForDomains() { ['Folder', 'VersionedFolder'] }
}

/** Provenance of an imported form design, written by the importer. */
@CompileStatic
@Singleton
class FormDesignProvenanceProfile extends JsonBasedProfile {
    FormDesignProvenanceProfile(ObjectMapper objectMapper) { super(objectMapper) }
    @Override String getJsonFileName() { 'FormDesignProvenanceProfile.json' }
    String version = '0.1.0'
    String displayName = 'Form design provenance'
    String metadataNamespace = Namespaces.PROVENANCE
    @Override List<String> getProfileApplicableForDomains() { ['DataModel'] }
}

/** Chapter 5 Role / Domain / Intent of a question occurrence; left empty at import. */
@CompileStatic
@Singleton
class QuestionOccurrenceProfile extends JsonBasedProfile {
    QuestionOccurrenceProfile(ObjectMapper objectMapper) { super(objectMapper) }
    @Override String getJsonFileName() { 'QuestionOccurrenceProfile.json' }
    String version = '0.1.0'
    String displayName = 'Question occurrence classification'
    String metadataNamespace = Namespaces.CLASSIFICATION
    @Override List<String> getProfileApplicableForDomains() { ['DataElement'] }
}
