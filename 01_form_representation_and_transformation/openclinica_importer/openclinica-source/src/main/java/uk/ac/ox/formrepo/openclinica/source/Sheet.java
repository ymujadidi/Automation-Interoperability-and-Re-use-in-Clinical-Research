package uk.ac.ox.formrepo.openclinica.source;

/**
 * The four worksheets of an OpenClinica 3 CRF design template that hold the design (thesis Chapter 3:
 * "the first sheet declares the form name and related metadata; the second holds information about
 * form sections; the third describes item groups; and the fourth describes the items themselves").
 * The template's fifth sheet, {@code Instructions}, is guidance and holds no design content.
 */
public enum Sheet {
    CRF("CRF"),
    SECTIONS("Sections"),
    GROUPS("Groups"),
    ITEMS("Items");

    private final String sheetName;

    Sheet(String sheetName) {
        this.sheetName = sheetName;
    }

    /** The worksheet name in the template. */
    public String sheetName() {
        return sheetName;
    }
}
