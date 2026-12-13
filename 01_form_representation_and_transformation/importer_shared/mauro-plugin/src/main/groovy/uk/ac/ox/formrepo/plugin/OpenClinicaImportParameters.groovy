package uk.ac.ox.formrepo.plugin

import groovy.transform.CompileStatic
import org.maurodata.plugin.importer.FileParameter
import org.maurodata.plugin.importer.ImportParameters
import org.maurodata.plugin.importer.config.ImportGroupConfig
import org.maurodata.plugin.importer.config.ImportParameterConfig

/**
 * Parameters of the OpenClinica 3 importer, shown on Mauro's import page. The destination folder
 * ({@code folderId}) is inherited and is the target collection. No credentials are taken or stored.
 */
@CompileStatic
class OpenClinicaImportParameters extends ImportParameters {

    @ImportParameterConfig(displayName = 'OpenClinica 3 CRF design template (.xls)',
        description = 'The CRF design template of one CRF version, as uploaded to OpenClinica 3 (Excel 97-2003 .xls, sheets CRF, Sections, Groups and Items). It contains the form design only, no participant data.',
        order = 0, group = @ImportGroupConfig(name = 'OpenClinica source', order = 0))
    FileParameter importFile

    @ImportParameterConfig(displayName = 'OpenClinica server',
        description = 'Host name of the OpenClinica server the CRF belongs to, e.g. openclinica.example.ac.uk (no https://, path or credentials). Together with the CRF name it identifies the design.',
        order = 1, group = @ImportGroupConfig(name = 'OpenClinica source', order = 0))
    String openclinicaServer

    @ImportParameterConfig(displayName = 'Register changed forms as new versions',
        description = 'If the CRF has changed since it was registered: switch this on to replace the draft copy in this collection with the changed form. It works only in a new version of a finalised collection, and only if the draft copy has not been edited; the previous form stays in the finalised version. If left off, the import lists the changes and writes nothing.',
        optional = true, order = 4, group = @ImportGroupConfig(name = 'Changed forms', order = 1))
    Boolean registerChangedForms = false
}
