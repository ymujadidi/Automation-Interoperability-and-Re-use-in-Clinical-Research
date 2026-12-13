# Components shared by the two importers

The [REDCap](../redcap_importer/README.md) and [OpenClinica 3](../openclinica_importer/README.md)
importers differ in how they read and interpret their source. The modules that follow are the same for
both and are described here.

| Directory | Contents | Thesis |
|---|---|---|
| `formlang/` | The independent form language: model, constraint grammar, validation, canonical JSON and comparison of two forms. Depends on neither source platform nor Mauro | Ch. 3 |
| `reconstruction-core/` | The vocabulary for reporting a reconstruction: mapping classes, issues, and conversion of labels to plain text | Ch. 3 |
| `formlang-to-mauro/` | The representation of a form in Mauro, and its inverse | Ch. 4 |
| `repository/` | Design identity and the decision taken on a repeated import | Ch. 4 |
| `mauro-plugin/` | The Mauro plugin: both importers, three metadata profiles and the checks on the destination | Ch. 4 |

The source-specific directories hold the platform mappings. There is one Gradle build for all eleven
modules, defined by `settings.gradle` and `build.gradle` in the directory above.

## Dependencies

| | Version | Needed for |
|---|---|---|
| JDK | 21 | Everything. The code is compiled for Java 17 |
| Gradle | 9.1.0 | Obtained by the included wrapper |
| Apache POI | 5.4.1 | Reading `.xls` templates |
| JUnit | 5.11.4 | Tests |
| Micronaut; Shadow plugin | 4.7.3; 9.2.2 | Building the plugin |
| Mauro Data Mapper | **0.0.3-beta** (the Micronaut implementation) | Registration only. Not included |

Gradle downloads the libraries from Maven Central and the Gradle plugin portal, so the first build
needs network access. They remain under their own licences. The Gradle wrapper (`gradlew`,
`gradlew.bat`, `gradle/wrapper/`) is third-party software under the Apache License 2.0, and keeps
its own notices.

## Building and testing

From `01_form_representation_and_transformation/`, on Linux or macOS (on Windows, `.\gradlew.bat`, which I have not tested):

```bash
sh gradlew test
sh gradlew :mauro-plugin:shadowJar
```

The second command writes the plugin to
`importer_shared/mauro-plugin/build/libs/form-design-importers-mauro-plugin-0.1.0-SNAPSHOT.jar`.

Without a local JDK, the same build runs in a container:

```bash
docker run --rm -v "$PWD:/work" -w /work gradle:9.1.0-jdk21 gradle test
```

Eight tests check an actual REDCap data dictionary and are skipped unless one is supplied with
`-Predcap.dictionary=<absolute path>`. None is distributed.

## Installing the plugin in Mauro

Copy the jar into the directory the Mauro container reads at start, `/opt/init/micronaut`, and
restart Mauro. Remove any copy with a different file name from `/home/app/plugins`, because Mauro
does not. Mauro itself is installed as described in its own documentation,
<https://maurodatamapper.github.io/>.

## Preparing a study collection

Designs are registered in a *collection*, which in Mauro is a versioned folder:

1. Create a versioned folder for the study, and leave it as a draft.
2. Add the profile **Form repository collection** to it. Set *Collection type* to `study` and
   *Authority* to the organisation responsible.

Any other destination is refused with an explanation, and nothing is imported. The person importing
needs permission to edit the folder.

## Representation in Mauro

| Form language | Mauro |
|---|---|
| Form | Data Model |
| Section, subsection | Data Class, nested Data Class |
| Question | Data Element, with its multiplicity |
| Enumeration, data type | Enumeration type, primitive type |
| Constraint | Rule, containing the Chapter 3 constraint text |
| Position, units and other properties without a native equivalent | Metadata under `uk.ac.ox.formrepo.formlang` |

A second Data Model for each form keeps the source verbatim, with the mapping class of every property.
Both models carry the design identifier and a provenance record: source platform, server, project or
CRF version, file name, SHA-256 fingerprints of the source and of the reconstructed form, importer and
transformation versions, and time of import. Warnings and unsupported constructs are attached as
annotations to the question they concern. The importers neither request nor record credentials.

Profile fields for role, domain and intent are provided and left empty. Classification requires a separate
judgement, which the importers do not make.

## Repeated imports

A design is identified by its platform, authority, server and name, with the project identifier for
REDCap (rule U14). On a later import into the same collection (rule U15):

- an unchanged design is skipped;
- a changed design is refused and its changes are listed. The existing design is not overwritten or
  duplicated;
- a changed design can be registered as a new version by creating a new version of the *finalised*
  collection in Mauro, and importing into it with `registerChangedForms` set to `true`. An unedited
  draft copy is then replaced, a change report is attached, and the previous design remains in the
  finalised version.

The importers never finalise a model or a collection.

## Choices made where Chapter 3 is open

- The constraint grammar is completed with the relations `=`, `<>`, `<`, `<=`, `>`, `>=` and the
  operators `+`, `-`, `*`, `/`. A name that is not a plain identifier is written between back-quotes.
- Enumerations have a name, so that questions can share them, and their items carry a code as well as
  text.
- Subsections and questions are ordered separately, so their order relative to each other within a
  section is not recorded.

## Limitations

- This is research code. It has been run only against a local Mauro 0.0.3-beta, a beta release; other
  Mauro versions, including the earlier Grails implementation, are not supported.
- The importers were exercised through Mauro's REST interface. Use through its web pages, and by users
  who are not administrators, has not been tested. The plugin's own Groovy classes have no unit tests.
- Mauro links versions of a collection, not of a form. The link from a form to the one it supersedes
  is recorded as metadata.
- Mauro allowed an administrator to delete a model from a finalised collection. Protection of a
  published collection therefore depends partly on how Mauro is administered.
