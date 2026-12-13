package uk.ac.ox.formrepo.redcap.source;

import java.io.IOException;
import java.nio.ByteBuffer;
import java.nio.charset.CharacterCodingException;
import java.nio.charset.CodingErrorAction;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.util.ArrayList;
import java.util.EnumMap;
import java.util.HashSet;
import java.util.HexFormat;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Optional;
import java.util.Set;

/**
 * Reads a REDCap data dictionary CSV (as downloaded from the REDCap user interface, or as returned
 * by the API "Export Metadata" method in CSV format) into a {@link DataDictionary}.
 *
 * <p>The parser does not interpret the design. It checks only what is needed to read the file
 * reliably and reports, rather than discards, anything unexpected:
 * <ul>
 *   <li>the file must be UTF-8 (a byte-order mark is allowed and removed);</li>
 *   <li>the header row must contain the mandatory columns (field name, form name, field type,
 *       field label); other recognised columns may be absent;</li>
 *   <li>unrecognised columns are kept, by header, on every row, and reported once;</li>
 *   <li>a row with more values than headers is reported and its extra values kept;</li>
 *   <li>a duplicated field name, an empty field name or form name, and an unknown field type are
 *       reported (they are handled by the reconstruction, not here).</li>
 * </ul>
 */
public final class DataDictionaryParser {

    private DataDictionaryParser() {
    }

    public static DataDictionary parse(Path file, SourceDescriptor source) throws IOException {
        return parse(Files.readAllBytes(file), source);
    }

    public static DataDictionary parse(byte[] bytes, SourceDescriptor source) {
        String sha = sha256(bytes);
        List<ParseIssue> issues = new ArrayList<>();

        String text;
        try {
            text = StandardCharsets.UTF_8.newDecoder()
                    .onMalformedInput(CodingErrorAction.REPORT)
                    .onUnmappableCharacter(CodingErrorAction.REPORT)
                    .decode(ByteBuffer.wrap(bytes)).toString();
        } catch (CharacterCodingException e) {
            issues.add(new ParseIssue(true, 0,
                    "The file is not valid UTF-8 text. Export the data dictionary from REDCap again without converting it."));
            return new DataDictionary(source, List.of(), List.of(), sha, issues);
        }
        if (text.startsWith("﻿")) {
            text = text.substring(1);
        }

        List<CsvReader.Record> records;
        try {
            records = CsvReader.read(text);
        } catch (CsvReader.CsvException e) {
            issues.add(new ParseIssue(true, e.line, "The file is not well-formed CSV: " + e.getMessage() + "."));
            return new DataDictionary(source, List.of(), List.of(), sha, issues);
        }
        if (records.isEmpty()) {
            issues.add(new ParseIssue(true, 0, "The file is empty."));
            return new DataDictionary(source, List.of(), List.of(), sha, issues);
        }

        List<String> headers = records.get(0).values();
        Map<Integer, Column> known = new LinkedHashMap<>();
        Map<Integer, String> extra = new LinkedHashMap<>();
        Set<Column> seen = new HashSet<>();
        for (int i = 0; i < headers.size(); i++) {
            Optional<Column> c = Column.fromHeader(headers.get(i));
            if (c.isPresent() && seen.add(c.get())) {
                known.put(i, c.get());
            } else {
                String h = headers.get(i);
                extra.put(i, h);
                issues.add(new ParseIssue(false, 1, c.isPresent()
                        ? "Column '" + h + "' appears more than once; the later copy is kept as an extra column."
                        : "Column '" + h + "' is not a standard REDCap data dictionary column; its values are kept unchanged."));
            }
        }
        for (Column c : Column.values()) {
            if (!seen.contains(c)) {
                issues.add(new ParseIssue(c.isMandatory(), 1, c.isMandatory()
                        ? "The mandatory column '" + c.csvHeader() + "' is missing. This does not look like a REDCap data dictionary."
                        : "The column '" + c.csvHeader() + "' is missing; it is treated as empty for every field."));
            }
        }
        if (issues.stream().anyMatch(ParseIssue::fatal)) {
            return new DataDictionary(source, headers, List.of(), sha, issues);
        }

        List<Field> fields = new ArrayList<>();
        Set<String> names = new HashSet<>();
        for (int r = 1; r < records.size(); r++) {
            CsvReader.Record rec = records.get(r);
            List<String> vals = rec.values();
            if (vals.stream().allMatch(String::isBlank)) {
                issues.add(new ParseIssue(false, rec.line(), "A blank row was ignored."));
                continue;
            }
            Map<Column, String> values = new EnumMap<>(Column.class);
            Map<String, String> extras = new LinkedHashMap<>();
            for (int i = 0; i < vals.size(); i++) {
                if (known.containsKey(i)) {
                    values.put(known.get(i), vals.get(i));
                } else if (extra.containsKey(i)) {
                    extras.put(extra.get(i), vals.get(i));
                } else {
                    extras.put("(unlabelled column " + (i + 1) + ")", vals.get(i));
                }
            }
            if (vals.size() > headers.size()) {
                issues.add(new ParseIssue(false, rec.line(),
                        "The row has " + vals.size() + " values but the header has " + headers.size()
                                + " columns; the extra values are kept as unlabelled columns."));
            }
            Field f = new Field(fields.size() + 1, rec.line(), values, extras);
            fields.add(f);

            if (f.fieldName().isBlank()) {
                issues.add(new ParseIssue(false, rec.line(), "A field has no variable / field name."));
            } else if (!names.add(f.fieldName())) {
                issues.add(new ParseIssue(false, rec.line(),
                        "The field name '" + f.fieldName() + "' is used more than once."));
            }
            if (f.formName().isBlank()) {
                issues.add(new ParseIssue(false, rec.line(),
                        "Field '" + f.fieldName() + "' has no form (instrument) name."));
            }
            if (f.fieldType().isEmpty()) {
                issues.add(new ParseIssue(false, rec.line(),
                        "Field '" + f.fieldName() + "' has the unrecognised field type '" + f.fieldTypeCode() + "'."));
            }
        }
        return new DataDictionary(source, headers, fields, sha, issues);
    }

    private static String sha256(byte[] bytes) {
        try {
            return HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(bytes));
        } catch (NoSuchAlgorithmException e) {
            throw new IllegalStateException(e);
        }
    }
}
