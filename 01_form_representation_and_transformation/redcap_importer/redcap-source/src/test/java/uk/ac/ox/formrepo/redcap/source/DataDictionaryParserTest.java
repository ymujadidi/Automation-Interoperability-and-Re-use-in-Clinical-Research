package uk.ac.ox.formrepo.redcap.source;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;

import java.nio.charset.StandardCharsets;
import java.time.Instant;
import java.util.List;
import org.junit.jupiter.api.Test;

class DataDictionaryParserTest {

    private static final String UI_HEADER = "\"Variable / Field Name\",\"Form Name\",\"Section Header\",\"Field Type\",\"Field Label\","
            + "\"Choices, Calculations, OR Slider Labels\",\"Field Note\",\"Text Validation Type OR Show Slider Number\","
            + "\"Text Validation Min\",\"Text Validation Max\",\"Identifier?\",\"Branching Logic (Show field only if...)\","
            + "\"Required Field?\",\"Custom Alignment\",\"Question Number (surveys only)\",\"Matrix Group Name\",\"Matrix Ranking?\",\"Field Annotation\"\r\n";

    private static DataDictionary parse(String csv) {
        return DataDictionaryParser.parse(csv.getBytes(StandardCharsets.UTF_8), SourceDescriptor.csv("t.csv", null, Instant.EPOCH));
    }

    @Test
    void readsUiExportWithQuotedCommasLineBreaksAndDoubledQuotes() {
        DataDictionary dd = parse("﻿" + UI_HEADER
                + "record_id,f1,,text,\"ID\",,,,,,,,,,,,,\r\n"
                + "q1,f1,\"Head, er\",radio,\"Say \"\"hi\"\"\nplease\",\"1, Yes | 0, No\",,,,,,,y,,,,,\r\n");
        assertTrue(dd.isUsable(), dd.issues().toString());
        assertEquals(2, dd.fields().size());
        Field q1 = dd.fields().get(1);
        assertEquals("Head, er", q1.sectionHeader());
        assertEquals("Say \"hi\"\nplease", q1.label());
        assertEquals("1, Yes | 0, No", q1.choices());
        assertTrue(q1.isRequired());
        assertEquals(3, q1.line());
        assertEquals(2, q1.row());
        assertEquals(64, dd.sha256().length());
    }

    @Test
    void acceptsApiKeysAsHeaders() {
        DataDictionary dd = parse("field_name,form_name,field_type,field_label\nrecord_id,f1,text,ID\n");
        assertTrue(dd.isUsable());
        assertEquals("f1", dd.fields().get(0).formName());
        // the missing optional columns are reported, not fatal
        assertTrue(dd.issues().stream().anyMatch(i -> !i.fatal() && i.message().contains("Section Header")));
    }

    @Test
    void missingMandatoryColumnIsFatal() {
        DataDictionary dd = parse("field_name,form_name,field_label\nrecord_id,f1,ID\n");
        assertFalse(dd.isUsable());
        assertTrue(dd.fields().isEmpty());
    }

    @Test
    void unknownColumnsAreKeptAndReported() {
        DataDictionary dd = parse("field_name,form_name,field_type,field_label,site_comment\nrecord_id,f1,text,ID,keep me\n");
        assertEquals("keep me", dd.fields().get(0).extraColumns().get("site_comment"));
        assertTrue(dd.issues().stream().anyMatch(i -> i.message().contains("site_comment")));
    }

    @Test
    void reportsDuplicateNamesUnknownTypesAndBadCsv() {
        DataDictionary dd = parse("field_name,form_name,field_type,field_label\na,f1,text,A\na,f1,wibble,B\n");
        assertTrue(dd.issues().stream().anyMatch(i -> i.message().contains("more than once")));
        assertTrue(dd.issues().stream().anyMatch(i -> i.message().contains("'wibble'")));

        DataDictionary bad = parse("field_name,form_name,field_type,field_label\na,f1,text,\"unclosed\n");
        assertFalse(bad.isUsable());
    }

    @Test
    void rejectsInvalidUtf8() {
        byte[] latin1 = "field_name,form_name,field_type,field_label\na,f1,text,café\n".getBytes(StandardCharsets.ISO_8859_1);
        assertFalse(DataDictionaryParser.parse(latin1, SourceDescriptor.csv("t.csv", null, Instant.EPOCH)).isUsable());
    }

    @Test
    void parsesChoicesKeepingCommasInLabels() {
        ChoiceParser.Result r = ChoiceParser.parse("1, Fever | 2, Headache, severe |3,Rash");
        assertEquals(List.of(new Choice("1", "Fever"), new Choice("2", "Headache, severe"), new Choice("3", "Rash")), r.choices());
        assertTrue(r.problems().isEmpty());
        ChoiceParser.Result bad = ChoiceParser.parse("1, A | nocomma | ");
        assertEquals(1, bad.choices().size());
        assertEquals(2, bad.problems().size());
    }

    @Test
    void findsActionTagsButNotEmailAddresses() {
        assertEquals(List.of("@HIDDEN", "@IF", "@READONLY"),
                ActionTags.names("@HIDDEN @IF([sex]='1', @READONLY, '') contact a.b@ox.ac.uk"));
    }
}
