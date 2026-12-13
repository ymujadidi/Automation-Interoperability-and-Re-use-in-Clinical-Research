package uk.ac.ox.formrepo.plugin

import groovy.transform.CompileStatic
import org.maurodata.plugin.importer.FileParameter
import org.maurodata.plugin.importer.ImportParameters
import org.maurodata.plugin.importer.config.ImportGroupConfig
import org.maurodata.plugin.importer.config.ImportParameterConfig

/**
 * Parameters of the REDCap importer, shown on Mauro's import page. The destination folder
 * ({@code folderId}) is inherited and is the target collection. No credentials are taken from a CSV
 * import, and none are ever stored.
 */
@CompileStatic
class RedcapImportParameters extends ImportParameters {

    @ImportParameterConfig(displayName = 'REDCap data dictionary (CSV)',
        description = 'The data dictionary exported from REDCap (Project Setup → Data Dictionary → Download). It contains the form design only, no participant data.',
        order = 0, group = @ImportGroupConfig(name = 'REDCap source', order = 0))
    FileParameter importFile

    @ImportParameterConfig(displayName = 'REDCap server',
        description = 'Host name of the REDCap server the dictionary came from, e.g. redcap.example.ac.uk (no https://, path or token). Together with the project id it identifies the source project.',
        order = 1, group = @ImportGroupConfig(name = 'REDCap source', order = 0))
    String redcapServer

    @ImportParameterConfig(displayName = 'REDCap project id',
        description = 'The numeric project id (PID) shown in REDCap. A data dictionary file does not contain it.',
        order = 2, group = @ImportGroupConfig(name = 'REDCap source', order = 0))
    String projectId

    @ImportParameterConfig(displayName = 'Instruments to import',
        description = 'Instrument (form) names separated by commas. Leave empty to import every instrument.',
        optional = true, order = 3, group = @ImportGroupConfig(name = 'Selection', order = 1))
    String instruments

    @ImportParameterConfig(displayName = 'Register changed forms as new versions',
        description = 'If an instrument has changed since it was registered: switch this on to replace the draft copy in this collection with the changed form. It works only in a new version of a finalised collection, and only if the draft copy has not been edited; the previous form stays in the finalised version. If left off, the import lists the changes and writes nothing.',
        optional = true, order = 4, group = @ImportGroupConfig(name = 'Changed forms', order = 1))
    Boolean registerChangedForms = false
}
